"""Schema definitions for the world DB.

All CREATE TABLE / CREATE INDEX statements are managed centrally.
Migrations are idempotent: IF NOT EXISTS throughout, applied at every
init_schema() call.

Conventions:
- Explicit primary keys, no ROWID dependencies
- ISO timestamps (TEXT) for sorting
- Complex/variable structures as JSON blobs (TEXT + json_valid checks)
- World item IDs use `w_`, shared IDs use `s_` (shared data stays JSON)
- Foreign keys enabled, ON DELETE CASCADE where appropriate
"""

SCHEMA_VERSION = 20  # 20: variant_characters (which characters of the base an admin released)
#                     18: variant_base, variant_syncs, variant_undo, variant_files (the sync of a world variant)
#                     17: world_props.origin (made in play, app/core/play_origin.py)
#                     16: quest_stories, quest_story_chapters, quest_runs.story_id/chapter_index (quest stage 4)
#                     15: quest_judgements (quest stage 3)
#                     14: quest_templates.giver_role, quest_run_objects, quest_run_payouts (quest stage 2)
#                     13: quest system tables (quest_templates, quest_runs, quest_facts)
#                     12: world_dev_runs.max_tokens (per-reply cap kept across restarts)
#                     (ALTER only, no bump): world_dev_runs.bounds (a free-mode run's build box)
#                     (ALTER only, no bump): world_dev_runs.variant_decisions (what a run in a variant decided)
#                     (ALTER only, no bump): world_dev_runs.media_enabled / media_state / building_models
#                     (+ CREATE IF NOT EXISTS world_dev_media, world_dev_media_baseline)
#                     (ALTER only, no bump): world_dev_media_baseline.prior_json
#                     (CREATE IF NOT EXISTS only, no bump): world_dev_turns (role/model per turn)

POSE_CANDIDATES_TABLE_SQL = """CREATE TABLE IF NOT EXISTS pose_candidates (
        axis TEXT NOT NULL CHECK(axis IN ('pose','expression')),
        set_id TEXT NOT NULL DEFAULT '',
        raw_text TEXT NOT NULL,
        nearest_key TEXT NOT NULL DEFAULT '',
        distance REAL,
        count INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','dismissed')),
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        PRIMARY KEY (axis, set_id, raw_text)
    )"""


# Room ids are unique PER LOCATION, not globally — that is the documented
# model (plan-grundflaeche.md § 3) and what makes ONE reserved ground-room id
# work in every location. The table said something else for a long time
# (`id TEXT PRIMARY KEY`), which let a save of location A steal the physical
# row of location B. Defined as its own constant because db.py needs the very
# same statement to rebuild existing worlds — one definition, no drift.
ROOMS_TABLE_SQL = """CREATE TABLE IF NOT EXISTS rooms (
        id            TEXT NOT NULL,
        location_id   TEXT NOT NULL,
        name          TEXT NOT NULL,
        outfit_type   TEXT DEFAULT '',
        decency       TEXT DEFAULT '',
        style_hint    TEXT DEFAULT '',
        swim_allowed  INTEGER NOT NULL DEFAULT 0,
        activity_hint TEXT DEFAULT '',
        meta          TEXT DEFAULT '{}',
        PRIMARY KEY (location_id, id),
        FOREIGN KEY(location_id) REFERENCES locations(id) ON DELETE CASCADE
    )"""

# The columns the rebuild copies over, in one place: the CREATE above and the
# INSERT ... SELECT in db.py have to agree.
ROOMS_COLUMNS = ("id", "location_id", "name", "outfit_type", "decency",
                 "style_hint", "swim_allowed", "activity_hint", "meta")


def rooms_rebuild_needed(table_info) -> bool:
    """Whether the ``rooms`` table still carries the OLD single-column key.

    ``table_info`` are the rows of ``PRAGMA table_info(rooms)``:
    ``(cid, name, type, notnull, dflt_value, pk)``, where ``pk`` is the
    1-based position of the column in the PRIMARY KEY and 0 means "not part
    of it". The key has to be exactly (location_id, id); anything else is the
    old shape. No columns at all means there is no such table yet — nothing
    to rebuild.

    Pure, so ``scripts/smoke_ground_room.py`` can check it by hand.
    """
    pk_cols = {str(row[1]) for row in table_info if int(row[5] or 0) > 0}
    if not pk_cols:
        return False
    return pk_cols != {"location_id", "id"}


SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS chat_upload_owners (
        image_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS prop_action_runs (
        execution_id TEXT PRIMARY KEY,
        actor TEXT NOT NULL,
        members TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(members)),
        request_id TEXT,
        request_fingerprint TEXT NOT NULL,
        action_id TEXT NOT NULL,
        definition_revision TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN
            ('awaiting_consent','approaching','active','sleeping','completed','cancelled','failed')),
        phase TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        target TEXT NOT NULL CHECK(json_valid(target)),
        definition TEXT NOT NULL CHECK(json_valid(definition)),
        data TEXT NOT NULL CHECK(json_valid(data)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(actor, request_id)
    )""",
    """CREATE TABLE IF NOT EXISTS prop_action_claims (
        claim_key TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES prop_action_runs(execution_id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('person','slot')),
        subject TEXT NOT NULL CHECK(json_valid(subject))
    )""",
    """CREATE INDEX IF NOT EXISTS idx_prop_action_claims_run
        ON prop_action_claims(execution_id)""",
    """CREATE TABLE IF NOT EXISTS prop_action_effect_receipts (
        execution_id TEXT NOT NULL REFERENCES prop_action_runs(execution_id) ON DELETE CASCADE,
        effect_id TEXT NOT NULL,
        phase TEXT NOT NULL,
        result TEXT NOT NULL CHECK(json_valid(result)),
        applied_at TEXT NOT NULL,
        PRIMARY KEY(execution_id, effect_id, phase)
    )""",
    """CREATE TABLE IF NOT EXISTS stat_overrides (
        scope TEXT NOT NULL,
        key TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT,
        PRIMARY KEY(scope, key)
    )""",
    # Hub operations (docs/hub-job-resume.md): one row per long AI-hub job
    # chain in flight — frozen inputs, stage state, owner. Deleted once the
    # result is published; a row that survives a restart is what gets
    # resumed. The PARTIAL unique index is the atomic claim of a target: two
    # running operations on the same subject can never coexist.
    """CREATE TABLE IF NOT EXISTS hub_ops (
        op_id       TEXT PRIMARY KEY,
        kind        TEXT NOT NULL,
        subject     TEXT NOT NULL,
        status      TEXT NOT NULL DEFAULT 'running',
        inputs      TEXT NOT NULL DEFAULT '{}',
        state       TEXT NOT NULL DEFAULT '{}',
        owner_kind  TEXT NOT NULL DEFAULT 'thread',
        owner       TEXT NOT NULL DEFAULT '',
        track_id    TEXT NOT NULL DEFAULT '',
        label       TEXT NOT NULL DEFAULT '',
        error       TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_hub_ops_subject_running
       ON hub_ops (subject) WHERE status = 'running'""",
    # ── Core / World ────────────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS world_kv (
        key   TEXT PRIMARY KEY,
        value TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS locations (
        id               TEXT PRIMARY KEY,
        name             TEXT NOT NULL,
        description      TEXT DEFAULT '',
        pos_x            REAL,
        pos_z            REAL,
        yaw_deg          REAL NOT NULL DEFAULT 0,
        outfit_type      TEXT DEFAULT '',
        decency          TEXT DEFAULT '',
        style_hint       TEXT DEFAULT '',
        swim_allowed     INTEGER NOT NULL DEFAULT 0,
        activity_hint    TEXT DEFAULT '',
        image_prompt_day TEXT DEFAULT '',
        image_prompt_night TEXT DEFAULT '',
        visible_when     TEXT DEFAULT '[]',
        accessible_when  TEXT DEFAULT '[]',
        background_images TEXT DEFAULT '[]',
        meta             TEXT DEFAULT '{}',
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL
    )""",
    ROOMS_TABLE_SQL,
    """CREATE TABLE IF NOT EXISTS rules (
        id       TEXT PRIMARY KEY,
        text     TEXT NOT NULL,
        category TEXT DEFAULT '',
        meta     TEXT DEFAULT '{}'
    )""",
    # Legacy table: no reader and no writer any more. Kept so existing worlds
    # keep their schema unchanged.
    """CREATE TABLE IF NOT EXISTS status_modifiers (
        id     TEXT PRIMARY KEY,
        name   TEXT NOT NULL,
        effect TEXT DEFAULT '{}'
    )""",
    # Prompt filters define which thought-prompt blocks to remove for each
    # state (drunk, exhausted, ...) and which modifier text to show instead.
    # Overrides the same id in shared/prompt_filters/filters.json.
    """CREATE TABLE IF NOT EXISTS prompt_filters (
        id              TEXT PRIMARY KEY,
        condition       TEXT NOT NULL,
        label           TEXT DEFAULT '',
        drop_blocks     TEXT DEFAULT '[]',
        prompt_modifier TEXT DEFAULT '',
        enabled         INTEGER NOT NULL DEFAULT 1,
        meta            TEXT DEFAULT '{}',
        icon            TEXT DEFAULT '',
        image_modifier  TEXT DEFAULT '',
        bone_pose       TEXT DEFAULT '{}'
    )""",
    # Per-world LLM template overrides (plan-instanz-config I6): the override
    # replaces the whole template of that Jinja name; base_hash is the sha256
    # of the shipped file when the override was saved (editor warning when
    # the shipped template changed since).
    """CREATE TABLE IF NOT EXISTS llm_template_overrides (
        path        TEXT PRIMARY KEY,
        content     TEXT NOT NULL,
        base_hash   TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )""",

    # ── Characters ─────────────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS characters (
        name         TEXT PRIMARY KEY,
        template     TEXT DEFAULT '',
        profile_json TEXT DEFAULT '{}',   -- base data + config as a blob (on purpose)
        config_json  TEXT DEFAULT '{}',   -- base data + config as a blob (on purpose)
        created_at   TEXT NOT NULL,
        updated_at   TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS character_state (
        character_name    TEXT PRIMARY KEY,
        current_location  TEXT DEFAULT '',
        current_room      TEXT DEFAULT '',
        current_activity  TEXT DEFAULT '',
        current_feeling   TEXT DEFAULT '',
        pose_key          TEXT DEFAULT '',
        pose_flavor       TEXT DEFAULT '',
        pose_variant_id   INTEGER,         -- RETIRED (Aug 2026), never written
        location_changed_at TEXT DEFAULT '',
        activity_changed_at TEXT DEFAULT '',
        last_thought_at   TEXT DEFAULT '',
        pos_x             REAL,            -- free metre position (seamless world)
        pos_z             REAL,            -- NULL = no position yet / unplaced location
        pos_session       TEXT,            -- origin report session; NULL for other writers
        pos_seq           INTEGER,         -- origin report number; NULL for other writers
        meta              TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",

    # ── Chat history ──────────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS chat_stat_evaluations (
        event_id     TEXT NOT NULL,
        recipient    TEXT NOT NULL,
        evaluated_at TEXT NOT NULL,
        PRIMARY KEY(event_id, recipient)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_chat_stat_evaluations_recipient ON chat_stat_evaluations (recipient)",
    """CREATE TABLE IF NOT EXISTS chat_messages (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        partner        TEXT NOT NULL,
        ts             TEXT NOT NULL,
        role           TEXT NOT NULL,          -- user | assistant | system
        content        TEXT NOT NULL,
        channel        TEXT DEFAULT 'web',
        channel_message_id TEXT DEFAULT NULL,
        metadata       TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_chat_char_partner_ts ON chat_messages (character_name, partner, ts)",
    # The partner-less reads — the whole 1:1 history of ONE character
    # (``UnifiedChatManager.get_chat_history`` without a partner) and the day
    # rollups (``history_manager._get_day_messages``: character_name + ts
    # range) — cannot use the index above beyond its first column and scan
    # every row of that character afterwards (DATA-12).
    "CREATE INDEX IF NOT EXISTS idx_chat_char_ts ON chat_messages (character_name, ts)",
    "CREATE INDEX IF NOT EXISTS idx_chat_ts ON chat_messages (ts)",

    # ── Room conversation: perception stream ─────────────────────────
    # plan-room-conversation phase 1: `utterances` are canonical truth
    # (one row per speech act); `perceptions` fan out to each perceiver,
    # filtered at write time. Secret content lives ONLY in `utterances`;
    # whisper_meta and inattentive_meta perceptions carry no content.
    """CREATE TABLE IF NOT EXISTS utterances (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        ts           TEXT NOT NULL,
        speaker      TEXT NOT NULL,
        location_id  TEXT DEFAULT '',
        room_id      TEXT DEFAULT '',
        volume       TEXT NOT NULL,            -- whisper | normal | shout
        addressees   TEXT DEFAULT '[]',        -- json-Liste ([] = an den Raum)
        content      TEXT NOT NULL,
        meta         TEXT DEFAULT '{}',        -- meta.source = shadow | inject | ...
        pos_x        REAL,                     -- speaker's metre point, wilderness only
        pos_z        REAL                      -- NULL for every utterance inside a location
    )""",
    "CREATE INDEX IF NOT EXISTS idx_utterances_room_ts ON utterances (location_id, room_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_utterances_ts ON utterances (ts)",
    """CREATE TABLE IF NOT EXISTS perceptions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        perceiver    TEXT NOT NULL,
        utterance_id INTEGER NOT NULL,
        ts           TEXT NOT NULL,
        kind         TEXT NOT NULL,            -- spoken_self | in_room | whisper_meta | inattentive_meta | distant_shout | nearby
        content      TEXT NOT NULL DEFAULT '', -- filtered for this perceiver; contentless kinds use ''
        meta         TEXT DEFAULT '{}',
        FOREIGN KEY(utterance_id) REFERENCES utterances(id) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_perceptions_perceiver_ts ON perceptions (perceiver, ts)",
    "CREATE INDEX IF NOT EXISTS idx_perceptions_utterance ON perceptions (utterance_id)",

    # Scenes (plan-room-conversation §7): one open scene per room, touched
    # on every utterance. On idle, the loop closes it, consolidates raw
    # perceptions into a scene summary (participant memory), then prunes
    # perceptions. status: open | consolidated.
    """CREATE TABLE IF NOT EXISTS scenes (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        location_id    TEXT NOT NULL,
        room_id        TEXT NOT NULL DEFAULT '',
        started_ts     TEXT NOT NULL,
        last_activity_ts TEXT NOT NULL,
        participants   TEXT NOT NULL DEFAULT '[]',  -- JSON-Liste Charakternamen
        status         TEXT NOT NULL DEFAULT 'open', -- open | consolidated
        summary        TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_scenes_open ON scenes (status, location_id, room_id)",
    "CREATE INDEX IF NOT EXISTS idx_scenes_activity ON scenes (status, last_activity_ts)",

    # ── Thought journal (plan-thought-journal.md) ─────────────────────
    # The narrative of a thought turn is PRIVATE. Exactly three consumers:
    # the owner's next thought prompt, daily consolidation, and admin panel.
    # It NEVER enters perceptions, other characters' prompts, chat history,
    # or notifications. Storage is not delivery (the verbs-only contract
    # remains). Raw entries are transient, pruned after daily consolidation.
    """CREATE TABLE IF NOT EXISTS thoughts (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        ts             TEXT NOT NULL,           -- SYSTEM time (utc_now_iso)
        location_id    TEXT DEFAULT '',
        room_id        TEXT DEFAULT '',
        content        TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_thoughts_char_ts ON thoughts (character_name, ts)",

    # ── Memories / Summaries ───────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS memories (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        tier           TEXT NOT NULL,          -- episodic | daily | weekly | monthly | relationship | ...
        ts             TEXT NOT NULL,
        content        TEXT NOT NULL,
        source_ids     TEXT DEFAULT '[]',
        tags           TEXT DEFAULT '[]',
        meta           TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_memories_char_tier_ts ON memories (character_name, tier, ts)",
    # One embedding vector per memory row, for the situational memory block at
    # the user turn (app/core/memory_situational.py). memory_id is the PRIMARY
    # KEY, so a model change simply overwrites the row instead of piling up
    # dead vectors; ``model_id`` records which model produced it, and a
    # mismatch means "re-embed on touch". The vector is a raw float32 blob —
    # small, and never read by anything but the cosine comparison.
    """CREATE TABLE IF NOT EXISTS memory_embeddings (
        memory_id INTEGER PRIMARY KEY,
        model_id  TEXT NOT NULL,
        vector    BLOB NOT NULL,
        ts        TEXT NOT NULL,
        FOREIGN KEY(memory_id) REFERENCES memories(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS summaries (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        kind           TEXT NOT NULL,          -- daily | weekly | monthly | history
        date_key       TEXT NOT NULL,          -- game calendar key: Y0002-D109 (daily) | Y0002-W016 (weekly) | Y0002-S01 (monthly/season); literal 'current' for kind='history'
        partner        TEXT NOT NULL DEFAULT '', -- conversation partner name; empty for kind='history' (sliding window)
        content        TEXT NOT NULL,
        meta           TEXT DEFAULT '{}',
        UNIQUE(character_name, kind, date_key, partner),
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",

    # ── Histories (time series) ────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS mood_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        ts             TEXT NOT NULL,
        mood           TEXT NOT NULL,
        source         TEXT DEFAULT '',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_mood_char_ts ON mood_history (character_name, ts)",
    """CREATE TABLE IF NOT EXISTS state_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        ts             TEXT NOT NULL,
        state_json     TEXT NOT NULL,
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_state_char_ts ON state_history (character_name, ts)",
    """CREATE TABLE IF NOT EXISTS evolution_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        ts             TEXT NOT NULL,
        field          TEXT NOT NULL,
        old_value      TEXT,
        new_value      TEXT,
        reason         TEXT DEFAULT '',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    # social_dialog_history was removed: social dialogue runs as forced_thought
    # through normal chat history (plan-thoughts-and-conversation).
    """CREATE TABLE IF NOT EXISTS diary_entries (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        ts             TEXT NOT NULL,
        content        TEXT NOT NULL,
        tags           TEXT DEFAULT '[]',
        meta           TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",

    # ── Content (world level) ───────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS items (
        id            TEXT PRIMARY KEY,         -- w_... (Welt) / s_... (nur referenziert, liegt in shared)
        name          TEXT NOT NULL,
        category      TEXT DEFAULT '',
        prompt_fragment TEXT DEFAULT '',
        pieces        TEXT DEFAULT '{}',
        slots         TEXT DEFAULT '[]',
        meta          TEXT DEFAULT '{}',
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS activities (
        id           TEXT PRIMARY KEY,
        name         TEXT NOT NULL,
        category     TEXT DEFAULT '',
        meta         TEXT DEFAULT '{}'
    )""",
    """CREATE TABLE IF NOT EXISTS knowledge (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        topic          TEXT DEFAULT '',
        content        TEXT NOT NULL,
        tier           TEXT DEFAULT '',
        ts             TEXT NOT NULL,
        meta           TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_knowledge_char ON knowledge (character_name)",
    """CREATE TABLE IF NOT EXISTS secrets (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name TEXT NOT NULL,
        content        TEXT NOT NULL,
        visibility     TEXT DEFAULT '{}',
        meta           TEXT DEFAULT '{}',
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    # Legacy table: no reader and no writer any more (the feature lives on as
    # `intents`). Kept so existing worlds keep their schema unchanged.
    """CREATE TABLE IF NOT EXISTS assignments (
        id             TEXT PRIMARY KEY,
        character_name TEXT,
        task           TEXT NOT NULL,
        status         TEXT DEFAULT 'open',
        due            TEXT DEFAULT '',
        meta           TEXT DEFAULT '{}',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    )""",
    # Unified intents (plan-intents-unified.md): ONE entry for everything a
    # character should/wants to do, set by a human (source=human, formerly
    # assignments) OR a character (source=character: promises, retrospect
    # goals). trigger/action/participants/meta are JSON.
    """CREATE TABLE IF NOT EXISTS intents (
        id             TEXT PRIMARY KEY,
        source         TEXT NOT NULL DEFAULT 'character',
        owner          TEXT NOT NULL DEFAULT '',
        participants   TEXT NOT NULL DEFAULT '{}',
        title          TEXT NOT NULL DEFAULT '',
        description    TEXT NOT NULL DEFAULT '',
        trigger        TEXT NOT NULL DEFAULT '{}',
        action         TEXT NOT NULL DEFAULT '{}',
        priority       INTEGER NOT NULL DEFAULT 3,
        status         TEXT NOT NULL DEFAULT 'active',
        location_id    TEXT NOT NULL DEFAULT '',
        target_count   INTEGER NOT NULL DEFAULT 0,
        outfit_hint    TEXT NOT NULL DEFAULT '',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL,
        expires_at     TEXT NOT NULL DEFAULT '',
        meta           TEXT NOT NULL DEFAULT '{}'
    )""",
    """CREATE TABLE IF NOT EXISTS stories (
        id             TEXT PRIMARY KEY,
        title          TEXT NOT NULL,
        content        TEXT DEFAULT '',
        character_name TEXT,
        meta           TEXT DEFAULT '{}',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS outfits_sets (
        id             TEXT PRIMARY KEY,
        character_name TEXT NOT NULL,
        name           TEXT NOT NULL,
        pieces         TEXT DEFAULT '{}',
        image          TEXT DEFAULT '',
        meta           TEXT DEFAULT '{}',
        created_at     TEXT NOT NULL,
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",

    # ── Events / Notifications / Relations ─────────────────────────────
    """CREATE TABLE IF NOT EXISTS events (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        ts             TEXT NOT NULL,
        kind           TEXT NOT NULL,
        character_name TEXT,
        payload        TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts)",
    "CREATE INDEX IF NOT EXISTS idx_events_kind ON events (kind, ts)",
    """CREATE TABLE IF NOT EXISTS character_action_log (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name       TEXT NOT NULL,
        scope                TEXT NOT NULL,
        location_id          TEXT DEFAULT '',
        room_id              TEXT DEFAULT '',
        user_input           TEXT NOT NULL,
        storyteller_response TEXT DEFAULT '',
        event_resolved       INTEGER NOT NULL DEFAULT 0,
        event_id             TEXT DEFAULT '',
        created_at           TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_action_log_char ON character_action_log (character_name, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS notifications (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,
        ts     TEXT NOT NULL,
        kind   TEXT NOT NULL,
        title  TEXT DEFAULT '',
        body   TEXT DEFAULT '',
        read   INTEGER NOT NULL DEFAULT 0,
        meta   TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_notifications_ts ON notifications (ts)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications (read, ts)",
    """CREATE TABLE IF NOT EXISTS relationships (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        from_char    TEXT NOT NULL,
        to_char      TEXT NOT NULL,
        content      TEXT NOT NULL,
        ts           TEXT NOT NULL,
        meta         TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_relationships_pair ON relationships (from_char, to_char, ts)",
    """CREATE TABLE IF NOT EXISTS group_chats (
        id           TEXT PRIMARY KEY,
        participants TEXT DEFAULT '[]',
        messages     TEXT DEFAULT '[]',
        created_at   TEXT NOT NULL,
        updated_at   TEXT NOT NULL
    )""",

    # ── Inventory ──────────────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS item_caught_today (
        reader TEXT,
        item_id TEXT,
        game_day TEXT,
        PRIMARY KEY(reader, item_id, game_day)
    )""",
    """CREATE TABLE IF NOT EXISTS item_reading_sessions (
        reader TEXT PRIMARY KEY,
        session_id TEXT NOT NULL DEFAULT '',
        item_id TEXT,
        location_id TEXT,
        room_id TEXT,
        started_game_ts TEXT,
        until_game_ts TEXT,
        caught INTEGER DEFAULT 0,
        noticed_by TEXT DEFAULT '[]'
    )""",
    """CREATE TABLE IF NOT EXISTS item_reads (
        reader TEXT,
        item_id TEXT,
        game_day TEXT,
        memories INTEGER DEFAULT 0,
        npc_read INTEGER DEFAULT 0,
        PRIMARY KEY(reader, item_id, game_day)
    )""",
    """CREATE TABLE IF NOT EXISTS item_discoveries (
        location_id TEXT,
        room_id TEXT,
        item_id TEXT,
        character_name TEXT,
        game_ts TEXT,
        PRIMARY KEY(location_id, room_id, item_id, character_name)
    )""",
    """CREATE TABLE IF NOT EXISTS inventory_items (
        character_name TEXT NOT NULL,
        item_id        TEXT NOT NULL,
        quantity       INTEGER NOT NULL DEFAULT 1,
        acquired_at    TEXT NOT NULL,
        meta           TEXT DEFAULT '{}',
        PRIMARY KEY (character_name, item_id),
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS equipped_pieces (
        character_name TEXT NOT NULL,
        slot           TEXT NOT NULL,
        item_id        TEXT NOT NULL,
        color_meta     TEXT DEFAULT '{}',
        PRIMARY KEY (character_name, slot),
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS equipped_items (
        character_name TEXT NOT NULL,
        item_id        TEXT NOT NULL,
        PRIMARY KEY (character_name, item_id),
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",

    # ── Scheduler ──────────────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS scheduler_jobs (
        id             TEXT PRIMARY KEY,
        character_name TEXT,
        action         TEXT NOT NULL,
        trigger        TEXT NOT NULL,
        source         TEXT DEFAULT '',
        meta           TEXT DEFAULT '{}',
        created_at     TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_scheduler_char ON scheduler_jobs (character_name)",
    """CREATE TABLE IF NOT EXISTS scheduler_logs (
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id  TEXT NOT NULL,
        ts      TEXT NOT NULL,
        status  TEXT NOT NULL,
        result  TEXT DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_scheduler_logs_job_ts ON scheduler_logs (job_id, ts)",
    """CREATE TABLE IF NOT EXISTS daily_schedules (
        character_name TEXT PRIMARY KEY,
        enabled        INTEGER NOT NULL DEFAULT 0,
        slots          TEXT DEFAULT '[]',
        meta           TEXT DEFAULT '{}'
    )""",

    # ── Session / Account ──────────────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS account (
        id            INTEGER PRIMARY KEY CHECK (id = 1),    -- single-row
        user_name     TEXT NOT NULL DEFAULT 'admin',
        password_hash TEXT DEFAULT '',
        theme         TEXT DEFAULT '',
        settings      TEXT DEFAULT '{}',
        updated_at    TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS session_kv (
        key   TEXT PRIMARY KEY,
        value TEXT
    )""",

    # ── Image metadata (duplicated in sidecar JSON on disk) ──────────
    """CREATE TABLE IF NOT EXISTS image_metadata (
        filename       TEXT PRIMARY KEY,
        character_name TEXT,
        directory      TEXT NOT NULL,          -- images | outfits | instagram | world_gallery | ...
        prompt         TEXT DEFAULT '',
        negative_prompt TEXT DEFAULT '',
        seed           INTEGER,
        backend        TEXT DEFAULT '',
        model          TEXT DEFAULT '',
        workflow       TEXT DEFAULT '',
        created_at     TEXT NOT NULL,
        sidecar_json   TEXT DEFAULT '{}'       -- full sidecar content as a queryable blob
    )""",
    "CREATE INDEX IF NOT EXISTS idx_image_char ON image_metadata (character_name, directory)",
    "CREATE INDEX IF NOT EXISTS idx_image_created ON image_metadata (created_at)",

    # ── Model capabilities (cache) ─────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS model_capabilities (
        model        TEXT PRIMARY KEY,
        capabilities TEXT DEFAULT '{}'
    )""",

    # ── Multiuser / Auth (Phase 1) ─────────────────────────────────────
    """CREATE TABLE IF NOT EXISTS users (
        id                 TEXT PRIMARY KEY,          -- UUID
        username           TEXT NOT NULL UNIQUE,
        password_hash      TEXT NOT NULL,
        role               TEXT NOT NULL,             -- admin | user
        allowed_characters TEXT NOT NULL DEFAULT '[]',
        theme              TEXT DEFAULT '',
        settings           TEXT DEFAULT '{}',
        created_at         TEXT NOT NULL,
        last_login         TEXT DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_users_username ON users (username)",

    """CREATE TABLE IF NOT EXISTS user_sessions (
        token         TEXT PRIMARY KEY,               -- opaque session ID
        user_id       TEXT NOT NULL,
        created_at    TEXT NOT NULL,
        expires_at    TEXT NOT NULL,
        last_activity TEXT NOT NULL,
        ttl_hours     INTEGER,                        -- NULL: default 24 hours
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON user_sessions (expires_at)",

    """CREATE TABLE IF NOT EXISTS character_locks (
        character_name TEXT PRIMARY KEY,
        user_id        TEXT NOT NULL,
        acquired_at    TEXT NOT NULL,
        last_activity  TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",

    # ── Pose variants (step 5, May 2026) — RETIRED (Aug 2026) ────────────
    # The per-character pose-variant cache is gone: expression images are
    # keyed by the pose/expression catalog keys directly, so nothing reads or
    # writes this table any more. Kept as an empty shell because this stream
    # ships no DB migrations; drop it when a migration pass comes along.
    """CREATE TABLE IF NOT EXISTS character_pose_variants (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        character_name  TEXT NOT NULL,
        canonical_pose  TEXT NOT NULL,
        embedding       BLOB,
        example_image   TEXT DEFAULT '',
        use_count       INTEGER NOT NULL DEFAULT 0,
        created_at      TEXT NOT NULL,
        last_used_at    TEXT NOT NULL,
        FOREIGN KEY(character_name) REFERENCES characters(name) ON DELETE CASCADE
    )""",
    # RETIRED with the table above — no reader, no writer.
    "CREATE INDEX IF NOT EXISTS idx_cpv_char ON character_pose_variants (character_name)",
    "CREATE INDEX IF NOT EXISTS idx_cpv_lru ON character_pose_variants (character_name, last_used_at)",

    # ── Pose/Expression catalog candidates (plan-pose-katalog.md) ─────────
    # Free text that could NOT be mapped onto a catalog entry is logged here
    # instead of silently becoming a render key. The admin reviews the list
    # and either extends the catalog or dismisses the entry.
    POSE_CANDIDATES_TABLE_SQL,

    # ── Pose/Expression catalog, the WORLD layer (2026-09-08) ───────────
    # The shared catalog file (shared/templates/<axis>/<axis>_catalog.json)
    # is the seed; a row here REPLACES the shared entry or place type of the
    # same key (override-replace, the terrain-type rule) or adds one the
    # shared file does not carry. Deleting a row brings the shared one back.
    # This is where an entry that must never be committed lives — a licensed
    # or adult clip's name. See app/core/pose_catalog.py STORES.
    """CREATE TABLE IF NOT EXISTS pose_catalog_world (
        axis       TEXT NOT NULL CHECK(axis IN ('pose','expression')),
        kind       TEXT NOT NULL CHECK(kind IN ('entry','group')),
        key        TEXT NOT NULL,
        doc        TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (axis, kind, key)
    )""",

    # Clip transitions: world rows replace shared rules by pose pair.
    """CREATE TABLE IF NOT EXISTS clip_transitions_world (
        from_pose  TEXT NOT NULL,
        to_pose    TEXT NOT NULL,
        kind       TEXT NOT NULL,
        accel      REAL NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (from_pose, to_pose)
    )""",

    # Building styles, WORLD layer: shared/building_styles/*.json is the seed.
    # A row REPLACES the whole shared entry or adds a world-only style.
    # Deleting the row restores the shared seed. See hull_styles.py STORES.
    """CREATE TABLE IF NOT EXISTS building_styles_world (
        id         TEXT PRIMARY KEY,
        doc        TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # ── LLM call statistics (duration estimates + admin analysis) ──
    """CREATE TABLE IF NOT EXISTS llm_call_stats (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        ts          TEXT NOT NULL,
        model       TEXT NOT NULL,
        task        TEXT NOT NULL,
        provider    TEXT DEFAULT '',
        agent_name  TEXT DEFAULT '',
        in_tokens   INTEGER NOT NULL,
        out_tokens  INTEGER NOT NULL,
        max_tokens  INTEGER DEFAULT 0,
        duration_s  REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_llm_call_stats_lookup ON llm_call_stats (model, task, provider, ts DESC)",
    # ── Decision models: shadow statistics (plan-decision-models.md § 3.3) ──
    # One row per SYSTEM day × point × endpoint × question. Call-level counters
    # (calls, errors, latency, no_outcome, taken) live in the row with
    # question = ''; answer-level counters (answers, low_conf, agree, disagree)
    # in the row of the question. agree/disagree count CONFIDENT predictions
    # only — the ones that would act in mode 'on'.
    """CREATE TABLE IF NOT EXISTS decision_stats (
        day           TEXT NOT NULL,
        point         TEXT NOT NULL,
        endpoint      TEXT NOT NULL,
        question      TEXT NOT NULL DEFAULT '',
        calls         INTEGER NOT NULL DEFAULT 0,
        answers       INTEGER NOT NULL DEFAULT 0,
        low_conf      INTEGER NOT NULL DEFAULT 0,
        agree         INTEGER NOT NULL DEFAULT 0,
        disagree      INTEGER NOT NULL DEFAULT 0,
        no_outcome    INTEGER NOT NULL DEFAULT 0,
        taken         INTEGER NOT NULL DEFAULT 0,
        errors_json   TEXT NOT NULL DEFAULT '{}',
        lat_hist_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (day, point, endpoint, question)
    )""",

    # ── Missing transition clips (app/core/transition_misses.py) ────────────
    # One row per start pose × target pose × clip roles × animation set that
    # an avatar (or someone in an interaction with one) switched between
    # without a bridge clip. The Poses tab suggests them; dismissed = hidden.
    """CREATE TABLE IF NOT EXISTS transition_misses (
        start_pose   TEXT NOT NULL,
        target_pose  TEXT NOT NULL,
        start_role   TEXT NOT NULL DEFAULT '',
        target_role  TEXT NOT NULL DEFAULT '',
        cset         TEXT NOT NULL DEFAULT '',
        count        INTEGER NOT NULL DEFAULT 0,
        first_seen   TEXT NOT NULL,
        last_seen    TEXT NOT NULL,
        last_game_ts TEXT NOT NULL DEFAULT '',
        names        TEXT NOT NULL DEFAULT '[]',
        dismissed    INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (start_pose, target_pose, start_role, target_role, cset)
    )""",

    # ── Party system (travelling together) ───────────────────────────────────
    # A party has one leader and N followers (JSON list). Only the leader
    # moves independently; followers move along (save_character_current_*).
    # A character belongs to at most one party. See app/core/party_engine.py.
    """CREATE TABLE IF NOT EXISTS parties (
        party_id   TEXT PRIMARY KEY,
        leader     TEXT NOT NULL,
        members    TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    )""",
    # Open party invitations — one row for EVERY invitation, avatar or NPC
    # target. For an avatar it is the question in the chat window; for any
    # target it is the DIRECTION record of the party (whoever asked first
    # leads; a counter-invitation is read as a join) and the key an NPC's
    # JoinParty accept / answer=no resolves.
    """CREATE TABLE IF NOT EXISTS party_invites (
        invite_id  TEXT PRIMARY KEY,
        inviter    TEXT NOT NULL,
        invitee    TEXT NOT NULL,
        created_at TEXT NOT NULL,
        status     TEXT NOT NULL DEFAULT 'pending',
        intent_id  TEXT NOT NULL DEFAULT '',
        answer_requests INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_party_invites_invitee ON party_invites (invitee, status)",

    # ── Pair-interaction invitations (app/core/interaction_engine.py) ─────
    # "Shall we dance?" — one row per open proposal. A pair clip binds two
    # figures to one anchor, so it is never started AT someone: the invitee
    # answers (the avatar through /play/interact/respond, an NPC through its
    # own InteractWith turn) and only the answer starts the clip. The row
    # also records the DIRECTION: an invitation answered with a counter-
    # invitation of the same pose is read as consent, not as a second
    # proposal. Geometry is NOT checked here — an invitation stays valid
    # while the two walk towards each other and is validated on acceptance.
    """CREATE TABLE IF NOT EXISTS interaction_invites (
        invite_id  TEXT PRIMARY KEY,
        inviter    TEXT NOT NULL,
        invitee    TEXT NOT NULL,
        pose_key   TEXT NOT NULL,
        created_at TEXT NOT NULL,
        status     TEXT NOT NULL DEFAULT 'pending'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_interaction_invites_invitee "
    "ON interaction_invites (invitee, status)",

    # ── Room furnishing job (plan-room-furnish.md) ────────────────────────
    # ONE active "✨ Furnish" job per room. The job is the persisted state
    # machine behind the dialog (selecting -> proposal_ready -> generating ->
    # placing -> review_ready | error); accept/discard/reset DELETE the row,
    # so the table only ever holds jobs in flight. See app/core/room_furnish.py.
    # ── LLM prompt composition cache (prompt_compose_llm.py) ─────────────
    # Same input -> same composed prompt: a regenerate series and a batch run
    # cost ONE call, not one per image. Key = sha256 over style, subject,
    # shape hint, family and the template stamp (editing the template in
    # /admin/templates starts a new generation of keys). No eviction.
    """CREATE TABLE IF NOT EXISTS prompt_compose_cache (
        key        TEXT PRIMARY KEY,
        prompt     TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",

    """CREATE TABLE IF NOT EXISTS room_furnish (
        room_id     TEXT PRIMARY KEY,
        location_id TEXT NOT NULL,
        state       TEXT NOT NULL,
        proposal    TEXT,
        placements  TEXT,
        error       TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )""",

    # ── Seamless world / terrain ─────────────────────────────────────────
    # Per-world overrides of the terrain-type catalog. The shared seed lives
    # in shared/terrain/types.json; a row here REPLACES the whole shared
    # entry of the same kind (override-replace, the activity-library rule).
    # Deleting a row brings the shared entry back. See app/core/terrain_types.py.
    """CREATE TABLE IF NOT EXISTS terrain_types (
        kind         TEXT PRIMARY KEY,
        name         TEXT NOT NULL,
        color        TEXT DEFAULT '',
        passable     INTEGER NOT NULL DEFAULT 1,
        speed_factor REAL NOT NULL DEFAULT 1.0,
        meta         TEXT DEFAULT '{}',
        surface      TEXT DEFAULT '',
        updated_at   TEXT NOT NULL
    )""",

    # One painted terrain polygon on the free world map: a `kind` from the
    # catalog above plus its outline in world metres (JSON [[x, z], ...]).
    # Areas may overlap; z_order (then paint order = created_at) decides
    # which one answers a point query. See app/models/terrain.py.
    """CREATE TABLE IF NOT EXISTS terrain_areas (
        id         TEXT PRIMARY KEY,
        kind       TEXT NOT NULL,
        polygon    TEXT NOT NULL,
        z_order    INTEGER NOT NULL DEFAULT 0,
        meta       TEXT DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # One AUTHORED prop on the world plane — a landmark rock, a signpost, a
    # bench in the wilderness. The painted areas above say how DENSELY a
    # ground grows things; this table says "this prop, at this point, turned
    # this way". Point + yaw in world metres, `variant` NULL = the placement
    # id decides which mesh (world_props.variant_index); `blocks` NULL = the
    # prop library's `blocks` flag decides whether figures are blocked, 0/1 =
    # per-placement override. See app/models/world_props.py.
    """CREATE TABLE IF NOT EXISTS world_props (
        id         TEXT PRIMARY KEY,
        prop_id    TEXT NOT NULL,
        x          REAL NOT NULL,
        z          REAL NOT NULL,
        yaw_deg    REAL NOT NULL DEFAULT 0,
        offset_y   REAL NOT NULL DEFAULT 0,
        variant    INTEGER,
        blocks     INTEGER,
        shelter    INTEGER,
        building   TEXT,
        motion     TEXT,
        origin     TEXT NOT NULL DEFAULT '',   -- 'play' = created by play itself (app/core/play_origin.py)
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # One light WITHOUT a model on the world plane (Paket 3): coloured fill,
    # the glow of a sign without a mesh. Point in world metres, `height_m`
    # above the ground under it, the light's fields as JSON
    # (light_spec.sanitize_fields). See app/models/world_lights.py.
    """CREATE TABLE IF NOT EXISTS world_lights (
        id         TEXT PRIMARY KEY,
        x          REAL NOT NULL,
        z          REAL NOT NULL,
        height_m   REAL NOT NULL DEFAULT 2.5,
        light      TEXT NOT NULL,
        label      TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # Moving scenery that is no prop (Paket 6): a viaduct, a train line. The
    # canonical spec as JSON. See app/models/scenery.py.
    """CREATE TABLE IF NOT EXISTS scenery (
        id         TEXT PRIMARY KEY,
        kind       TEXT NOT NULL,
        spec       TEXT NOT NULL,
        label      TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # ── World relief (E8 task 2) ─────────────────────────────────────────
    # One authored HEIGHT AREA: an outline in world metres (JSON [[x, z], ...])
    # that lifts (or sinks) the ground inside it to `height_m`, ramping there
    # linearly over the last `falloff_m` metres before its edge. This is the
    # authoring SOURCE; the grid below is derived from it and nothing else.
    # See app/models/heightfield.py.
    """CREATE TABLE IF NOT EXISTS height_areas (
        id         TEXT PRIMARY KEY,
        polygon    TEXT NOT NULL,
        height_m   REAL NOT NULL DEFAULT 0,
        falloff_m  REAL NOT NULL DEFAULT 0,
        meta       TEXT DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # The RASTERED world heightfield — one row (id = 1), the derived cache of
    # the height areas above. Origin and step travel WITH the data: the grid
    # lattice is anchored at the world origin (0, 0) and never at world_bounds,
    # so growing the world moves no sample point. `sig` is the signature of the
    # areas this raster was built from; a mismatch means "re-raster".
    # See app/core/heightfield.py.
    """CREATE TABLE IF NOT EXISTS world_heightfield (
        id         INTEGER PRIMARY KEY CHECK (id = 1),
        origin_x   REAL NOT NULL,
        origin_z   REAL NOT NULL,
        step_m     REAL NOT NULL,
        n_rows     INTEGER NOT NULL,
        n_cols     INTEGER NOT NULL,
        heights    TEXT NOT NULL,
        sig        TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",

    # The PYRAMID STATISTICS of the fine height tiles (§ G2) — min, max and one
    # vertical error per mip level, derived from the very same raster the grid
    # above comes from. They are stored for ONE reason: reading them off a tile
    # means rastering that tile (~90 ms of pure arithmetic), and a client that
    # draws the world from a quadtree asks for ALL of them — on a 1000-tile
    # world that is a minute and a half of CPU, paid again by every fresh
    # process. `sig` is the same `height_sig` the grid carries, so a stale row
    # is one whose signature no longer matches and the writer drops every row of
    # another signature: the table holds one generation of the world and stays
    # around a hundred bytes per tile. See app/core/heightfield.tile_stats.
    """CREATE TABLE IF NOT EXISTS world_height_tile_stats (
        sig        TEXT    NOT NULL,
        tx         INTEGER NOT NULL,
        tz         INTEGER NOT NULL,
        stats      TEXT    NOT NULL,
        updated_at TEXT    NOT NULL,
        PRIMARY KEY (sig, tx, tz)
    )""",

    # ── The EXPLORATION MEMORY (fog memory, 2026-08-16) ─────────────────
    # Where a character has actually stood, as 64 m cells anchored at the world
    # origin: cell (cx, cz) covers [cx*64, (cx+1)*64) on both axes. The overview
    # veil spares these in addition to the known location footprints.
    # Append-only by design — nothing deletes a cell, which is what lets the row
    # count serve as the signature. See app/core/exploration.py.
    # No extra index: the primary key IS the lookup ("all cells of one
    # character" is its leading column), and every write is an
    # INSERT OR IGNORE against exactly that key.
    """CREATE TABLE IF NOT EXISTS explored_cells (
        character_id TEXT    NOT NULL,
        cx           INTEGER NOT NULL,
        cz           INTEGER NOT NULL,
        PRIMARY KEY (character_id, cx, cz)
    )""",

    # ── The IMPROVEMENTS QUEUE (2026-08-27) ─────────────────────────────────
    # A standing order ("give every character a 3D model") plus one row per
    # subject it still has to work on. The order lives in `improvements`, the
    # work list in `improvement_steps` — rebuilt by each scan as a DIFF, so a
    # subject that disappeared from the candidate list is `fulfilled`, and the
    # attempts/error of a subject already worked on survive every rescan.
    # Step status: pending | running | done (ran successfully) | fulfilled (a
    # scan saw the subject satisfied — the one end state a scan reopens when
    # the same key is listed again) | skipped (`refused` = terminal).
    # See app/core/improvements/store.py (`replace_steps_scan`).
    """CREATE TABLE IF NOT EXISTS improvements (
        id TEXT PRIMARY KEY,
        type_id TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        params TEXT NOT NULL DEFAULT '{}',
        mode TEXT NOT NULL DEFAULT 'one_shot',
        status TEXT NOT NULL DEFAULT 'open',
        position INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_scan_at TEXT,
        done_count INTEGER NOT NULL DEFAULT 0,
        failed_count INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS improvement_steps (
        improvement_id TEXT NOT NULL,
        candidate_key TEXT NOT NULL,
        candidate_label TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '',
        started_at TEXT,
        finished_at TEXT,
        duration_s REAL,
        PRIMARY KEY (improvement_id, candidate_key)
    )""",
    # World Dev free mode (app/core/world_dev_runs.py): one row per agent run.
    # Open statuses: running | awaiting_review | interrupted; terminal:
    # accepted | rolled_back | rollback_incomplete. The PARTIAL unique index
    # over a constant is the atomic "at most one open run" claim.
    """CREATE TABLE IF NOT EXISTS world_dev_runs (
        id               TEXT PRIMARY KEY,
        task             TEXT NOT NULL DEFAULT '',
        model            TEXT NOT NULL DEFAULT '',
        provider         TEXT NOT NULL DEFAULT '',
        user_id          TEXT NOT NULL DEFAULT '',
        status           TEXT NOT NULL DEFAULT 'running',
        was_frozen       INTEGER NOT NULL DEFAULT 0,
        turn             INTEGER NOT NULL DEFAULT 0,
        steps            INTEGER NOT NULL DEFAULT 0,
        max_steps        INTEGER NOT NULL DEFAULT 0,
        max_tokens_total INTEGER NOT NULL DEFAULT 0,
        max_tokens       INTEGER,
        effort           TEXT NOT NULL DEFAULT '',
        tokens_in        INTEGER NOT NULL DEFAULT 0,
        tokens_out       INTEGER NOT NULL DEFAULT 0,
        cost_total       REAL NOT NULL DEFAULT 0,
        backup_path      TEXT NOT NULL DEFAULT '',
        note             TEXT NOT NULL DEFAULT '',
        skipped_json     TEXT NOT NULL DEFAULT '[]',
        created_at       TEXT NOT NULL,
        ended_at         TEXT
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_world_dev_runs_one_open
       ON world_dev_runs ((1))
       WHERE status IN ('running', 'awaiting_review', 'interrupted')""",
    # The sync of a world variant (core.variant_sync). variant_base: what the base said at the last sync, one row per unit.
    """CREATE TABLE IF NOT EXISTS variant_base (
        kind      TEXT NOT NULL,
        object_id TEXT NOT NULL,
        field     TEXT NOT NULL,
        value     TEXT NOT NULL,
        PRIMARY KEY (kind, object_id, field)
    ) WITHOUT ROWID""",
    # action: create | sync | undo. was_frozen: the freeze state the world gets back, NULL once it has it. unsettled: 1 from the commit until
    # who stood in what went, and what lay there, has a place again. forgotten: 1 once its values in variant_undo are gone.
    # action "follow": a sync that found the world as the base has it and only noted that; it never stands in the way of an undo.
    # engine: the engine stamp (core.engine_stamp) of the code that wrote the values, as JSON. error: [English template, values] as JSON.
    """CREATE TABLE IF NOT EXISTS variant_syncs (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        action      TEXT NOT NULL,
        number      INTEGER NOT NULL DEFAULT 0,
        status      TEXT NOT NULL CHECK(status IN ('staging', 'committed', 'done', 'undone', 'failed')),
        was_frozen  INTEGER,
        unsettled   INTEGER NOT NULL DEFAULT 0,
        forgotten   INTEGER NOT NULL DEFAULT 0,
        counts      TEXT NOT NULL DEFAULT '{}',
        error       TEXT NOT NULL DEFAULT '',
        engine      TEXT NOT NULL DEFAULT '',
        started_at  TEXT NOT NULL,
        finished_at TEXT
    )""",
    # The values a sync wrote, as JSON; NULL = there was or is none. Three kinds are no units of the build. play.item: pieces of an item that
    # lay in a room which went, and where they lie since. play.person: who stood in a place that went. play.figure (also in variant_base): what
    # the base said about the files made for a character.
    """CREATE TABLE IF NOT EXISTS variant_undo (
        sync_id     INTEGER NOT NULL,
        kind        TEXT NOT NULL,
        object_id   TEXT NOT NULL,
        field       TEXT NOT NULL,
        before      TEXT,
        after       TEXT,
        base_before TEXT,
        PRIMARY KEY (sync_id, kind, object_id, field)
    )""",
    # Its files; "" = none. state: staged | done | kept (it was not what the plan saw, and stays).
    """CREATE TABLE IF NOT EXISTS variant_files (
        sync_id       INTEGER NOT NULL,
        path          TEXT NOT NULL,
        sha256        TEXT NOT NULL,
        before_sha256 TEXT NOT NULL,
        state         TEXT NOT NULL,
        PRIMARY KEY (sync_id, path)
    )""",
    # What stood in a room the base deleted (core.variant_parked). was_in: names of what it was in, from the outside in, as a JSON list.
    # entry: its entry in the room's list as it was stored, as JSON; variant_uid: which variant of its prop that shows, when it picks one.
    # target: [place, room, id] somebody is setting it down as, as JSON.
    """CREATE TABLE IF NOT EXISTS variant_parked (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        sync_id   INTEGER NOT NULL,
        kind      TEXT NOT NULL,
        object_id TEXT NOT NULL,
        name      TEXT NOT NULL,
        was_in    TEXT NOT NULL,
        entry     TEXT NOT NULL,
        variant_uid TEXT,
        target    TEXT,
        status    TEXT NOT NULL CHECK(status IN ('parked', 'placed', 'deleted')),
        parked_at TEXT NOT NULL,
        done_at   TEXT
    )""",
    # Hints about additions an admin has dismissed: what the hint says (what), about which object of the base (other), and what the
    # base said about that one then (mark).
    """CREATE TABLE IF NOT EXISTS variant_dismissed (
        kind      TEXT NOT NULL,
        object_id TEXT NOT NULL,
        what      TEXT NOT NULL,
        other     TEXT NOT NULL,
        mark      TEXT NOT NULL,
        PRIMARY KEY (kind, object_id, what, other)
    )""",
    # What an admin decided about the characters of the base (core.variant_release); one without a row waits. blocked: why one that has
    # arrived is retired although its age is accepted, "" when it is not. arrived: 1 once it came into this world. equipment: what it brought
    # along, as JSON, from the sync that brought it until it has all of that; "" from then on.
    # missing: what of that this world did not have, as JSON, until an admin has seen it.
    """CREATE TABLE IF NOT EXISTS variant_characters (
        name       TEXT PRIMARY KEY,
        state      TEXT NOT NULL CHECK(state IN ('released', 'excluded', 'own')),
        blocked    TEXT NOT NULL DEFAULT '',
        arrived    INTEGER NOT NULL DEFAULT 0,
        equipment  TEXT NOT NULL DEFAULT '',
        missing    TEXT NOT NULL DEFAULT '',
        decided_at TEXT NOT NULL
    )""",
    # Two-phase journal: a write step is inserted 'pending' BEFORE the write
    # (with its inverse when the target is known) and completed 'done' with
    # the values read back from storage. kind: read | write | refused;
    # target_kind: location | terrain | height | character.
    """CREATE TABLE IF NOT EXISTS world_dev_journal (
        run_id       TEXT NOT NULL,
        seq          INTEGER NOT NULL,
        turn         INTEGER NOT NULL DEFAULT 0,
        kind         TEXT NOT NULL,
        tool         TEXT NOT NULL DEFAULT '',
        args_json    TEXT NOT NULL DEFAULT '{}',
        target_kind  TEXT,
        target_id    TEXT,
        state        TEXT NOT NULL DEFAULT 'pending',
        before_json  TEXT,
        written_json TEXT,
        inverse_json TEXT,
        line         TEXT NOT NULL DEFAULT '',
        created_at   TEXT NOT NULL,
        undone_at    TEXT,
        PRIMARY KEY (run_id, seq)
    )""",
    # World Dev turns (app/core/world_dev_runs.py, roles in
    # app/core/world_dev_roles.py): who ran each turn of a run — role, model,
    # provider, effort, per-reply cap — its usage priced with THAT model, and
    # how it ended (outcome kept | cut_by_budget | rolled_back, '' while it
    # runs) with its final summary, the handoff text of later turns.
    """CREATE TABLE IF NOT EXISTS world_dev_turns (
        run_id      TEXT NOT NULL,
        turn        INTEGER NOT NULL,
        role        TEXT NOT NULL DEFAULT 'general',
        model       TEXT NOT NULL DEFAULT '',
        provider    TEXT NOT NULL DEFAULT '',
        effort      TEXT NOT NULL DEFAULT '',
        max_tokens  INTEGER,
        tokens_in   INTEGER NOT NULL DEFAULT 0,
        tokens_out  INTEGER NOT NULL DEFAULT 0,
        cost        REAL NOT NULL DEFAULT 0,
        outcome     TEXT NOT NULL DEFAULT '',
        summary     TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        ended_at    TEXT,
        PRIMARY KEY (run_id, turn)
    )""",
    # World Dev media lane (app/core/world_dev_media.py): one row per element
    # job (kind location | character). status: queued | running | done |
    # failed | skipped | cancelled | removed; steps_json = [{id, label,
    # status, note, fp}], produced_json = the artefacts recorded exactly.
    # scheduled_turn is informational (the run's turn when it was scheduled).
    """CREATE TABLE IF NOT EXISTS world_dev_media (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id         TEXT NOT NULL,
        kind           TEXT NOT NULL,
        target_id      TEXT NOT NULL,
        status         TEXT NOT NULL,
        scheduled_turn INTEGER,
        steps_json     TEXT,
        produced_json  TEXT,
        note           TEXT NOT NULL DEFAULT '',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_world_dev_media_element
       ON world_dev_media (run_id, kind, target_id)""",
    # The look of an element at the run's first touch: {step_id: fingerprint}
    # as JSON; fps_json NULL = created by the run (every step due).
    """CREATE TABLE IF NOT EXISTS world_dev_media_baseline (
        run_id     TEXT NOT NULL,
        kind       TEXT NOT NULL,
        target_id  TEXT NOT NULL,
        fps_json   TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (run_id, kind, target_id)
    )""",
    # Quest system (app/models/quests.py). Templates refer to
    # ROLES; a run binds roles to world entities and freezes a
    # template_snapshot at start (evaluation reads only the snapshot).
    # Template state: draft | ready; origin: admin | auto | story | import.
    # Run state — open: preparing | hidden | open; ended: done | failed |
    # cancelled | broken. Game stamps (*_game_ts, expires_at) are canonical
    # GameTime strings; created_at/updated_at/ended_at are SYSTEM time.
    # quest_runs deliberately has NO character_name column: a deleted giver
    # must leave the row for the engine to mark broken.
    """CREATE TABLE IF NOT EXISTS quest_templates (
        id              TEXT PRIMARY KEY,
        title           TEXT NOT NULL DEFAULT '',
        summary         TEXT NOT NULL DEFAULT '',
        gm_notes        TEXT NOT NULL DEFAULT '',
        giver_role      TEXT NOT NULL DEFAULT '',
        origin          TEXT NOT NULL DEFAULT 'admin'
                        CHECK(origin IN ('admin', 'auto', 'story', 'import')),
        state           TEXT NOT NULL DEFAULT 'draft'
                        CHECK(state IN ('draft', 'ready')),
        kept            INTEGER NOT NULL DEFAULT 1,
        revision        INTEGER NOT NULL DEFAULT 1,
        roles           TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(roles)),
        steps           TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(steps)),
        start_condition TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(start_condition)),
        prerequisites   TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(prerequisites)),
        dependencies    TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(dependencies)),
        setup_effects   TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(setup_effects)),
        rewards         TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(rewards)),
        repeat          TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(repeat)),
        translations    TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(translations)),
        time_limit_s    INTEGER NOT NULL DEFAULT 0,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS quest_runs (
        id                TEXT PRIMARY KEY,
        template_id       TEXT NOT NULL,
        state             TEXT NOT NULL
                          CHECK(state IN ('preparing', 'hidden', 'open', 'done',
                                          'failed', 'cancelled', 'broken')),
        current_step      INTEGER NOT NULL DEFAULT 0,
        bindings          TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(bindings)),
        binding_labels    TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(binding_labels)),
        template_snapshot TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(template_snapshot)),
        step_log          TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(step_log)),
        issues            TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(issues)),
        started_by        TEXT NOT NULL DEFAULT '',
        started_game_ts   TEXT NOT NULL DEFAULT '',
        step_started_at   TEXT NOT NULL DEFAULT '',
        ended_game_ts     TEXT NOT NULL DEFAULT '',
        expires_at        TEXT NOT NULL DEFAULT '',
        news_event_id     TEXT NOT NULL DEFAULT '',
        created_at        TEXT NOT NULL,
        updated_at        TEXT NOT NULL,
        ended_at          TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_quest_runs_state ON quest_runs (state)",
    "CREATE INDEX IF NOT EXISTS idx_quest_runs_template ON quest_runs (template_id)",
    # What a MIND did for quests (linked_characters.mind_of of the acting
    # avatar): kind + subject, e.g. ('spoke_with', '<character>'). Written
    # once (UNIQUE + INSERT OR IGNORE); delete_character clears the rows
    # where the character is the mind OR the subject.
    """CREATE TABLE IF NOT EXISTS quest_facts (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        mind         TEXT NOT NULL,
        kind         TEXT NOT NULL,
        subject      TEXT NOT NULL,
        game_ts      TEXT NOT NULL DEFAULT '',
        last_at      TEXT NOT NULL DEFAULT '',
        created_at   TEXT NOT NULL,
        UNIQUE(mind, kind, subject)
    )""",
    # Run objects and payouts (quest stage 2, app/models/quests.py).
    # quest_run_objects records every world object created by a quest run
    # (positions: 'setup', 'step:<i>', 'reward'; statuses: 'pending', 'live',
    # 'revert_pending', 'reverted', 'gone'). quest_run_payouts records every
    # effect position owed by a run (states: 'pending', 'applied', 'failed'),
    # written atomically with the run state change that owes it.
    """CREATE TABLE IF NOT EXISTS quest_run_objects (
        id         INTEGER PRIMARY KEY,
        run_id     TEXT NOT NULL,
        effect_key TEXT NOT NULL,
        position   TEXT NOT NULL,
        kind       TEXT NOT NULL,
        ref        TEXT NOT NULL CHECK(json_valid(ref)),
        label      TEXT NOT NULL DEFAULT '',
        permanent  INTEGER NOT NULL DEFAULT 0,
        status     TEXT NOT NULL DEFAULT 'live'
                   CHECK(status IN ('pending', 'live', 'revert_pending', 'reverted', 'gone')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_quest_run_objects_run ON quest_run_objects (run_id)",
    "CREATE INDEX IF NOT EXISTS idx_quest_run_objects_status ON quest_run_objects (status)",
    """CREATE TABLE IF NOT EXISTS quest_run_payouts (
        run_id     TEXT NOT NULL,
        position   TEXT NOT NULL,
        avatar     TEXT NOT NULL DEFAULT '',
        state      TEXT NOT NULL DEFAULT 'pending'
                   CHECK(state IN ('pending', 'applied', 'failed')),
        issues     TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(issues)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (run_id, position)
    )""",
    # Cached LLM judgement verdicts per (run, step, criterion, mind) (quest stage 3,
    # app/models/quests.py). Filled by the background quest_judgement task-queue job;
    # the quest engine reads only this cache and never calls an LLM directly.
    """CREATE TABLE IF NOT EXISTS quest_judgements (
        run_id         TEXT NOT NULL,
        step           INTEGER NOT NULL,
        criterion_key  TEXT NOT NULL,
        mind           TEXT NOT NULL,
        avatar         TEXT NOT NULL DEFAULT '',
        state          TEXT NOT NULL DEFAULT 'pending'
                       CHECK(state IN ('pending', 'yes', 'no', 'error')),
        reason         TEXT NOT NULL DEFAULT '',
        judged_through INTEGER NOT NULL DEFAULT 0,
        requested_at   TEXT NOT NULL DEFAULT '',
        judged_at      TEXT NOT NULL DEFAULT '',
        attempts       INTEGER NOT NULL DEFAULT 0,
        task_id        TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (run_id, step, criterion_key, mind)
    )""",
    # Stories (quest stage 4, app/models/quest_stories.py): an admin-written frame
    # (premise, direction, a fixed list of chapter goals) whose chapter quests are
    # generated during play. State: draft | running | halted | finished | stopped.
    """CREATE TABLE IF NOT EXISTS quest_stories (
        id              TEXT PRIMARY KEY,
        title           TEXT NOT NULL DEFAULT '',
        premise         TEXT NOT NULL DEFAULT '',
        direction       TEXT NOT NULL DEFAULT '',
        cast_names      TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(cast_names)),
        chapters        TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(chapters)),
        approval        TEXT NOT NULL DEFAULT 'auto'
                        CHECK(approval IN ('auto', 'manual')),
        state           TEXT NOT NULL DEFAULT 'draft'
                        CHECK(state IN ('draft', 'running', 'halted', 'finished', 'stopped')),
        current_chapter INTEGER NOT NULL DEFAULT 0,
        issues          TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(issues)),
        revision        INTEGER NOT NULL DEFAULT 1,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )""",
    # One row per chapter a running story reached. State: pending (to be generated)
    # | awaiting (generated, waits for the admin) | open (its runs started) | ended
    # (summary written) | failed (generation failed; retry) | halted (every run broken).
    # quests = [{template_id, title, bindings, ok, issues, run_id}].
    """CREATE TABLE IF NOT EXISTS quest_story_chapters (
        story_id     TEXT NOT NULL,
        idx          INTEGER NOT NULL,
        goal         TEXT NOT NULL DEFAULT '',
        state        TEXT NOT NULL DEFAULT 'pending'
                     CHECK(state IN ('pending', 'awaiting', 'open', 'ended', 'failed', 'halted')),
        quests       TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(quests)),
        summary      TEXT NOT NULL DEFAULT '',
        issues       TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(issues)),
        opened_game_ts TEXT NOT NULL DEFAULT '',
        ended_game_ts  TEXT NOT NULL DEFAULT '',
        created_at   TEXT NOT NULL,
        updated_at   TEXT NOT NULL,
        PRIMARY KEY (story_id, idx)
    )""",
]


# ALTER TABLE migrations run idempotently after all CREATE statements.
# Add missing columns per table; OperationalError means the column exists.
ALTER_MIGRATIONS = [
    # world_dev_runs: the per-reply max_tokens the run was started with (NULL
    # = the model's default), so a follow-up after a restart resolves the
    # model with the same cap.
    ("world_dev_runs", "max_tokens", "INTEGER"),
    # world_dev_runs: the Effort level the run was started with ('' = the
    # model's default; world_dev_agent.EFFORT_LEVELS), so a follow-up after a
    # restart resolves the model with the same thinking depth.
    ("world_dev_runs", "effort", "TEXT NOT NULL DEFAULT ''"),
    # world_dev_runs: the run's build box as JSON {min_x, min_z, max_x, max_z}
    # (NULL = none set; world_dev_runs.set_bounds). Run metadata, not world
    # data: out-of-box writes only warn, and the undo never touches it.
    ("world_dev_runs", "bounds", "TEXT"),
    # world_dev_runs: in a variant, what the run decided about conflicts and
    # own versions until sync_variant carries it out, as JSON (NULL = nothing;
    # world_dev_runs.variant_decisions). Never part of a run's payload.
    ("world_dev_runs", "variant_decisions", "TEXT"),
    # world_dev_runs: the run's media switch (1 = the server renders what the
    # run built at the end of every review turn; world_dev_media) and the
    # media state open | accepted | closed (accepted = no more journal rows,
    # closed = discarded, nothing new is rendered).
    ("world_dev_runs", "media_enabled", "INTEGER NOT NULL DEFAULT 1"),
    ("world_dev_runs", "media_state", "TEXT NOT NULL DEFAULT 'open'"),
    # world_dev_runs: how the run builds 3D buildings — 'hull' (default,
    # Blender hull from the floor plan via build_hull) or 'mesh' (image-based
    # 3D model from the building-front image).
    ("world_dev_runs", "building_models", "TEXT NOT NULL DEFAULT 'hull'"),
    # world_dev_media_baseline: the first dict baseline a mark_created
    # overrode (JSON {step_id: fp}); NULL = none. A rolled-back create gives
    # it back (world_dev_runs.restore_prior_baseline).
    ("world_dev_media_baseline", "prior_json", "TEXT"),
    ("chat_upload_owners", "purpose", "TEXT NOT NULL DEFAULT 'chat'"),
    ("chat_upload_owners", "created_at", "TEXT NOT NULL DEFAULT ''"),
    ("user_sessions", "ttl_hours", "INTEGER"),
    ("item_reading_sessions", "session_id", "TEXT NOT NULL DEFAULT ''"),
    ("interaction_invites", "reason", "TEXT NOT NULL DEFAULT ''"),
    # interaction_invites: how the pair began — "ask" (a question the invitee
    # answers) or "react" (started without asking, interaction_engine.
    # start_without_asking). A react start that falls through is narrated as
    # the actor's own attempt, not as an invitee's failed yes.
    ("interaction_invites", "consent", "TEXT NOT NULL DEFAULT 'ask'"),
    # A free pair's approach order (plan E5): {"order": <published>, "arrived": [names]}.
    ("interaction_invites", "order_json", "TEXT"),
    # improvements: the admin's "Run now" — the entry works off all its steps
    # past the idle window, the engine switch, a freeze and a queue pause, and
    # the engine clears the flag once nothing is left to run.
    ("improvements", "forced", "INTEGER NOT NULL DEFAULT 0"),
    # improvement_steps: the candidate's estimated hub cost (NULL = unknown)
    # and its one-line note, written by every scan; `refused` marks a step
    # whose subject's own gates refused it — terminal, never retried by the
    # engine or the tab's Retry button.
    ("improvement_steps", "hub_jobs", "INTEGER"),
    ("improvement_steps", "note", "TEXT NOT NULL DEFAULT ''"),
    ("improvement_steps", "refused", "INTEGER NOT NULL DEFAULT 0"),
    # Destination-bound invitations refer to the existing intent store.
    ("party_invites", "intent_id", "TEXT NOT NULL DEFAULT ''"),
    # How often the invitee was asked in an answer turn
    # (party_engine.note_answer_request): a standing invitation a temporary
    # NPC leaves unanswered is asked once more, then declined.
    ("party_invites", "answer_requests", "INTEGER NOT NULL DEFAULT 0"),
    # thoughts: characters present at the time of the thought (JSON name list)
    # — context for the admin journal (user feedback 2026-07-29). Old rows
    # stay empty.
    ("thoughts", "present", "TEXT DEFAULT ''"),
    # thoughts: game time at thought creation (the game clock cannot be derived
    # from ts retroactively — anchors re-anchor on set/factor/freeze).
    # Stored as a canonical GameTime string (``Y0002-D109T14:23:45``).
    ("thoughts", "game_ts", "TEXT DEFAULT ''"),
    # memories: game time the memory was formed at (canonical GameTime). The
    # ts column stays SYSTEM time (ordering, decay, technical bookkeeping);
    # everything the LLM reads ("today 14:20", "3 days ago") comes off game_ts,
    # because a real date has no business inside the world. Old rows are
    # backfilled once by app/core/game_calendar_migration.py (group
    # ``memories``); a row that stays empty simply gets no time prefix.
    ("memories", "game_ts", "TEXT DEFAULT ''"),
    # scheduler_logs: the WORLD stamp a job ran at (canonical GameTime) and
    # whether an admin started that run by hand ("Run now"). ts stays the
    # SYSTEM stamp the rows are ordered by; the scheduler schedules on the
    # game calendar, so "when did this job last run" is a world answer and the
    # per-job log in the Game-Admin shows it. Old rows keep an empty game_ts
    # and count as scheduled.
    ("scheduler_logs", "game_ts", "TEXT DEFAULT ''"),
    ("scheduler_logs", "manual", "INTEGER DEFAULT 0"),
    # events: game time the event started (canonical GameTime). ts stays the
    # SYSTEM stamp for ordering; the prompt/UI time of an event is game time,
    # and so is its TTL (``expires_at``) — a storm lasting two hours means two
    # WORLD hours. Backfilled by the ``events`` migration group.
    ("events", "game_ts", "TEXT DEFAULT ''"),
    # state_history: game time of the state change (canonical GameTime). ts
    # stays the SYSTEM stamp (ordering, ring-buffer trimming); the hour the
    # character is TOLD about ("Recently experienced" in the system prompt) is
    # world time, so it comes off game_ts. Backfilled by the ``state_history``
    # migration group; a row that stays empty simply gets no time shown.
    ("state_history", "game_ts", "TEXT DEFAULT ''"),
    # diary_entries: the game day the entry belongs to (canonical GameTime).
    # A diary date is in-world content, so it is dated by game day
    # (``Y0002-D109``), not by the server's calendar. Backfilled by the
    # ``diary`` migration group.
    ("diary_entries", "game_ts", "TEXT DEFAULT ''"),
    # thoughts: characters in OTHER rooms of the location at thought time
    # (JSON list of "Name (room)" snapshots, room names frozen at write time).
    # Makes "same building, different room" visible in the admin journal.
    ("thoughts", "nearby", "TEXT DEFAULT ''"),
    # thoughts: the linked BODY that had the thought (linked characters —
    # thoughts belong to the mind and are stored under the leader). Empty for
    # the mind's own thoughts; a recap renders the others "(as <body>)".
    ("thoughts", "body", "TEXT NOT NULL DEFAULT ''"),
    # llm_call_stats: agent_name + max_tokens added for the admin stats tab
    ("llm_call_stats", "agent_name", "TEXT DEFAULT ''"),
    ("llm_call_stats", "max_tokens", "INTEGER DEFAULT 0"),
    # character_state: last_thought_at for agent loop / inbox tracking — the
    # time of the last processed thought turn; every chat_messages row with
    # role='user' and ts > last_thought_at counts as "unread".
    ("character_state", "last_thought_at", "TEXT DEFAULT ''"),
    # prompt_filters: icon + image_modifier for the merged "conditions" tab
    # (formerly a separate status-modifier list). The icon is rendered in the
    # character header badge, image_modifier goes into the image-generation
    # prompt of active conditions.
    ("prompt_filters", "icon", "TEXT DEFAULT ''"),
    ("prompt_filters", "image_modifier", "TEXT DEFAULT ''"),
    ("prompt_filters", "bone_pose", "TEXT DEFAULT '{}'"),
    # summaries: partner column for character-vs-character daily summaries
    # (one summary per (character, partner) per day instead of one per day).
    # The UNIQUE-constraint change runs separately in db.py (table rebuild).
    ("summaries", "partner", "TEXT NOT NULL DEFAULT ''"),
    # Outfit + Pose Rethink (May 2026, plan-outfit-system-rethink.md):
    # rooms/locations get a decency model instead of the outfit_type container.
    # decency: public | private | nude_ok (hard, compliance-relevant)
    # style_hint: free-text recommendation, LLM hint only
    # swim_allowed: 0/1, decency modifier when char.is_wet
    # activity_hint: free text, "what one normally does here" (soul style)
    # outfit_type stays readable in parallel for now — it is removed in step 8
    # (cleanup) once compliance has fully moved to decency.
    ("locations", "decency",       "TEXT DEFAULT ''"),
    ("locations", "style_hint",    "TEXT DEFAULT ''"),
    ("locations", "swim_allowed",  "INTEGER NOT NULL DEFAULT 0"),
    ("locations", "activity_hint", "TEXT DEFAULT ''"),
    ("rooms",     "decency",       "TEXT DEFAULT ''"),
    ("rooms",     "style_hint",    "TEXT DEFAULT ''"),
    ("rooms",     "swim_allowed",  "INTEGER NOT NULL DEFAULT 0"),
    ("rooms",     "activity_hint", "TEXT DEFAULT ''"),
    # Step 5 (May 2026): the pose concept replaces the activity library.
    # Pose catalog (Aug 2026, plan-pose-katalog.md): what the character is
    # doing is stored as pose_key (catalog key, the ONE render/animation key)
    # plus pose_flavor (sanitized free text, prompt spice only). They replace
    # the free-text pose_intent column, which the pose_catalog_fields_v1
    # migration in db.py drops. pose_variant_id is RETIRED (Aug 2026) — it
    # pointed at character_pose_variants; the column is only kept so old and
    # new worlds keep the same shape until a migration pass drops both.
    ("character_state", "pose_key",        "TEXT DEFAULT ''"),
    ("character_state", "pose_flavor",     "TEXT DEFAULT ''"),
    ("character_state", "pose_variant_id", "INTEGER"),
    # Step 6 (May 2026): three orthogonal state flags replace the activity
    # effects. Compliance reads them:
    #   is_sleeping  → off-map, no compliance
    #   is_wet       → with swim_allowed: swim exemption for top/bottom
    #   is_intimate  → decency override to nude_ok
    ("character_state", "is_sleeping",  "INTEGER NOT NULL DEFAULT 0"),
    ("character_state", "is_wet",       "INTEGER NOT NULL DEFAULT 0"),
    ("character_state", "is_intimate",  "INTEGER NOT NULL DEFAULT 0"),
    # June 2026: decency_exempt → decency override to nude_ok, independent of
    # presence/strangers. Settable via toggle (UI), the set_flags rule and an
    # LLM skill — the manual/rule-based counterpart to is_intimate.
    ("character_state", "decency_exempt", "INTEGER NOT NULL DEFAULT 0"),
    # Seamless world (Aug 2026, plan-freie-weltkarte.md): a location sits at a
    # free metre position with its own rotation instead of on a grid cell.
    # Deliberately NO migration of the old grid_x/grid_y values — a grid world
    # is not converted, it is re-placed. The orphaned grid columns stay behind
    # in old DBs (SQLite cannot drop them cheaply) and no SQL touches them.
    ("locations", "pos_x",   "REAL"),
    ("locations", "pos_z",   "REAL"),
    ("locations", "yaw_deg", "REAL NOT NULL DEFAULT 0"),
    # Seamless world (Aug 2026): a character stands at a free metre point,
    # its current_location is DERIVED from it (location_at_point). NULL means
    # "no metre position" — either never set or the character sits in an
    # unplaced location, which has no centre to stand on.
    ("character_state", "pos_x", "REAL"),
    ("character_state", "pos_z", "REAL"),
    ("character_state", "pos_session", "TEXT"),
    ("character_state", "pos_seq", "INTEGER"),
    # Facing of a free-standing avatar in radians (view vector (sin, 0, cos)
    # in world x/z), as its own position report gave it. NULL = none known:
    # every server writer that puts the character somewhere clears it.
    ("character_state", "pos_yaw", "REAL"),
    # Wilderness perception (Aug 2026, E6): a speaker outside every location
    # has no room to name, so the utterance carries the metre point it was
    # spoken from. NULL means "spoken inside a location" — the walls, not a
    # radius, decided who heard it, and the room columns already say where.
    ("utterances", "pos_x", "REAL"),
    ("utterances", "pos_z", "REAL"),
    # Explicit surface assignment (Aug 2026): which kind of the surface-texture
    # library skins this ground. It used to be the NAME that decided — a
    # library entry called like the terrain kind — and that match is gone
    # without a fallback. Existing rows are filled once at boot
    # (app/core/terrain_surface_migration.py), so a world that relied on the
    # name keeps exactly the ground it had.
    ("terrain_types", "surface", "TEXT DEFAULT ''"),
    # characters: lifecycle status of the row. '' = an ordinary character of
    # this world, 'pooled' = a recycled temporary NPC (plan-npc-auto-spawn.md
    # § 3) whose profile is kept for re-use while it stands nowhere. The
    # column exists so ``list_available_characters`` can filter the pool out
    # inside the SAME single SELECT every roster path already runs — deciding
    # it from the profile blob would put a per-character read on the worldmap
    # payload, the earshot lists and the agent loop.
    ("characters", "status", "TEXT DEFAULT ''"),
    # utterances: game time the line was spoken (canonical GameTime); ts stays
    # the SYSTEM stamp for ordering. The conversation-pair window
    # (app/core/conversation_pairs.py) is measured in WORLD time, so a world
    # freeze freezes the pairs with it. No backfill — old rows simply never
    # form pairs.
    ("utterances", "game_ts", "TEXT DEFAULT ''"),
    # quest_templates: the quest giver's role key ('' = none); worlds created
    # before v14 get it here, a fresh DB already has it from the CREATE.
    ("quest_templates", "giver_role", "TEXT NOT NULL DEFAULT ''"),
    # quest_facts: UTC system time (microseconds) when the fact was last
    # observed (for spoke_with since_step; uses system time so a frozen game
    # clock never stalls a quest). Existing rows are backfilled from created_at.
    ("quest_facts", "last_at", "TEXT NOT NULL DEFAULT ''"),
    # quest_runs: UTC system time (microseconds) when the current step began
    # (set on entering 'open' and on advancing a step; no backfill).
    ("quest_runs", "step_started_at", "TEXT NOT NULL DEFAULT ''"),
    # quest_runs: the story and chapter a story chapter's run belongs to
    # ('' / -1 = not a story run; quest stage 4).
    ("quest_runs", "story_id", "TEXT NOT NULL DEFAULT ''"),
    ("quest_runs", "chapter_index", "INTEGER NOT NULL DEFAULT -1"),
    # quest_templates: optional per-language player text translations (lang -> {title, summary, locked_text, steps}).
    ("quest_templates", "translations", "TEXT NOT NULL DEFAULT '{}'"),
    # world_props: per-placement walk-blocking override (NULL = prop library
    # default, 0 = passable, 1 = blocks figures).
    ("world_props", "blocks", "INTEGER"),
    # world_props: per-placement rain-shelter override (Paket 4; NULL = prop
    # library default, 0 = no shelter, 1 = shelter).
    ("world_props", "shelter", "INTEGER"),
    # world_props: the signs and lit windows of a placed backdrop building
    # (Paket 5; JSON, NULL = every other prop).
    ("world_props", "building", "TEXT"),
    # world_props: this placement's own small motion (Paket 6; JSON, NULL = the prop's).
    ("world_props", "motion", "TEXT"),
    # world_props: 'play' = created by play itself, '' = placed by someone who builds (app/core/play_origin.py).
    ("world_props", "origin", "TEXT NOT NULL DEFAULT ''"),
]


# Indexes that touch migrated columns — they run AFTER ALTER_MIGRATIONS, or
# CREATE INDEX fails on old DBs ("no such column: agent_name").
POST_MIGRATION_STATEMENTS = [
    "UPDATE item_reading_sessions SET session_id=lower(hex(randomblob(16))) WHERE session_id=''",
    "UPDATE quest_facts SET last_at=created_at WHERE last_at=''",
    "CREATE INDEX IF NOT EXISTS idx_llm_call_stats_agent_ts ON llm_call_stats (agent_name, ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_llm_call_stats_ts ON llm_call_stats (ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_diary_entries_char ON diary_entries (character_name, ts)",
    "CREATE INDEX IF NOT EXISTS idx_evolution_history_char ON evolution_history (character_name, ts)",
    "CREATE INDEX IF NOT EXISTS idx_secrets_char ON secrets (character_name)",
    "CREATE INDEX IF NOT EXISTS idx_outfits_sets_char ON outfits_sets (character_name)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_partner ON chat_messages (partner, ts)",
    "CREATE INDEX IF NOT EXISTS idx_relationships_to_char ON relationships (to_char)",
    "CREATE INDEX IF NOT EXISTS idx_intents_status_owner ON intents (status, owner)",
    "CREATE INDEX IF NOT EXISTS idx_character_state_loc ON character_state (current_location)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_items_item ON inventory_items (item_id)",
]
