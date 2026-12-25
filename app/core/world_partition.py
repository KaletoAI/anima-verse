"""Which side of a world everything is on — the one table for tables, ``world_kv`` keys and storage folders.

A world's build state can be exported and followed by a second world; its play state never leaves it. Both live in the
same ``world.db`` and the same storage folder, so every reader that has to tell them apart asks THIS module
(design: docs/superpowers/specs/2026-12-23-world-variants-design.md § 1).

The sides:

* ``build`` — what someone built: places, terrain, props, items, rules, world settings. Exported.
* ``character`` — who a character is: profile, wardrobe sets, media. An export carries it for accepted adults only, value by
  value and folder by folder: :data:`CHARACTER_PROFILE`, :data:`CHARACTER_CONFIG`, :data:`CHARACTER_FILES`.
* ``play`` — what stays in the world it happened in: chats, state, inventories, users, queues, logs, backups, and the
  done-markers of one-time migrations (they describe this database, not the build; :data:`BUILD_MARKERS` travel beside it).
* ``derived`` — recomputed or rendered again from the rest: grids and caches.

Something new without a side is an error, not a default: the ``side_of_*`` functions answer ``None``, a reader leaves it
out, and scripts/smoke_world_partition.py fails until it is assigned here. A skill package assigns its own tables with
the manifest key ``world_tables`` (docs/plugins.md).

Pure data: importing this module touches no storage and no database.
"""
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

BUILD, CHARACTER, PLAY, DERIVED = "build", "character", "play", "derived"
SIDES = (BUILD, CHARACTER, PLAY, DERIVED)


def assign(sides: Mapping[str, Tuple[str, ...]], known: Tuple[str, ...] = SIDES) -> Dict[str, str]:
    """``{side: names}`` → ``{name: side}``; ValueError for an unknown side or a name that is assigned twice."""
    out: Dict[str, str] = {}
    for side, names in sides.items():
        if side not in known:
            raise ValueError(f"unknown side {side!r}")
        for name in names:
            if name in out:
                raise ValueError(f"{name!r} is assigned twice: {out[name]} and {side}")
            out[name] = side
    return out


# --- tables of world.db ------------------------------------------------------------------------------------------------

TABLES: Dict[str, str] = assign({
    # Order matters to readers of build_tables(): a table comes after the ones its rows refer to.
    BUILD: (
        "locations", "rooms",
        "terrain_types", "terrain_areas", "height_areas",
        "world_props", "world_lights", "scenery", "building_styles_world",
        "rules", "prompt_filters", "llm_template_overrides",
        "items", "activities", "pose_catalog_world", "clip_transitions_world",
        "stat_overrides",       # this world's changes to the shared stat rules
        "quest_templates",      # only some rows, see ROW_FILTERS
    ),
    CHARACTER: ("characters", "outfits_sets"),
    PLAY: (
        # the database itself, users and sessions; world_kv is split by key below
        "schema_meta", "world_kv", "session_kv", "account", "users", "user_sessions", "character_locks",
        # what the characters live through
        "character_state", "chat_messages", "chat_stat_evaluations", "chat_upload_owners", "utterances", "perceptions",
        "scenes", "thoughts", "memories", "summaries", "mood_history", "state_history", "evolution_history",
        "diary_entries", "knowledge", "secrets", "intents", "stories", "events", "character_action_log", "notifications",
        "relationships", "group_chats", "parties", "party_invites", "interaction_invites", "explored_cells",
        # what they hold, wear and do every day
        "inventory_items", "equipped_pieces", "equipped_items", "item_caught_today", "item_reading_sessions", "item_reads",
        "item_discoveries", "daily_schedules", "scheduler_jobs", "scheduler_logs",
        "prop_action_runs", "prop_action_claims", "prop_action_effect_receipts",
        # running quests and the stories that write them
        "quest_runs", "quest_facts", "quest_run_objects", "quest_run_payouts", "quest_judgements", "quest_stories",
        "quest_story_chapters",
        # work lists, run journals and telemetry of this server
        "hub_ops", "room_furnish", "improvements", "improvement_steps", "world_dev_runs", "world_dev_journal",
        "variant_base", "variant_syncs", "variant_undo", "variant_files", "variant_parked", "variant_dismissed",
        "variant_characters",
        "world_dev_turns", "world_dev_media", "world_dev_media_baseline", "pose_candidates", "transition_misses",
        "llm_call_stats", "decision_stats", "model_capabilities",
        # legacy tables nothing writes any more (image data lies in files: world_gallery/<id>/*.json, image sidecars)
        "status_modifiers", "assignments", "character_pose_variants", "image_metadata",
        # Tables of packages kept in the private packs repo, which carry no world_tables of their own.
        "intimate_requests", "intimate_sessions", "intimate_session_participants", "intimate_pair_starts",
        "secret_diary_entries", "secret_diary_digest", "secret_diary_images", "secret_diary_image_jobs",
    ),
    DERIVED: ("world_heightfield", "world_height_tile_stats", "memory_embeddings", "prompt_compose_cache"),
})

#: SQL WHERE clause of a build table whose rows are only partly build state; every other row of it is play state.
ROW_FILTERS: Dict[str, str] = {
    # an automatically generated template is kept=0 until an admin keeps it
    "quest_templates": "kept=1",
}

_STAMPS = frozenset({"created_at", "updated_at"})

#: Fields of a build record that are never compared: stamps, and the "prompt was edited" flag of a place or room (a
#: top-level key of its ``meta`` document). They change without the build changing.
IGNORED_FIELDS: Dict[str, frozenset] = {
    "locations": _STAMPS | {"prompt_changed"},
    "rooms": frozenset({"prompt_changed"}),
    "terrain_types": frozenset({"updated_at"}),
    "terrain_areas": _STAMPS,
    "height_areas": _STAMPS,
    "world_props": _STAMPS,
    "world_lights": _STAMPS,
    "scenery": _STAMPS,
    "building_styles_world": frozenset({"updated_at"}),
    "llm_template_overrides": frozenset({"updated_at"}),
    "items": _STAMPS,
    "pose_catalog_world": frozenset({"updated_at"}),
    "clip_transitions_world": frozenset({"updated_at"}),
    "stat_overrides": frozenset({"updated_at"}),
    "quest_templates": _STAMPS,
}


# --- world_kv ----------------------------------------------------------------------------------------------------------

KV_KEYS: Dict[str, str] = assign({
    BUILD: ("walk.bounds", "news.title", "news.style"),
    PLAY: (
        # clocks, freeze and sleep
        "game_time.anchor_real", "game_time.anchor_game", "game_time.factor", "game_time.anchors_frozen",
        "game_time.alive_real", "motion_clock.anchor_real", "motion_clock.anchor_s", "motion_clock.anchors_frozen",
        "motion_order_seq", "motion_alive_s", "world_frozen", "world_sleeping", "world_sleep_prior",
        # the world-wide atmosphere of old worlds, moved into the seasons and deleted at boot
        "world.temperature", "world.weather",
        # settings of this server's own services
        "variant.automatic", "improvements_enabled", "improvements_idle_minutes", "pose.embedding_input_prefix",
        # done-markers of one-time migrations that carry no common prefix
        "accessory_parts_v1", "derived_piece_back_texts", "discovery_scale", "dropped_model_pipeline_key",
        "dropped_removed_fit_globs", "hull_wall_kinds_cleanup_v1", "prefilled_open_below",
        "redefaulted_unworn_piece_modes", "rekeyed_figure_bodies", "remade_model_fit_views", "stamped_base_heads",
        "stamped_base_pictures",
        "stamped_outfit_model_figures",
    ),
    DERIVED: ("garment_transfer_sources",),     # index of finished drapes; without an entry a piece is draped again
})

#: A key that is not in KV_KEYS takes the side of the longest prefix it starts with.
KV_PREFIXES: Dict[str, str] = assign({
    PLAY: (
        "birthday_done:", "day_cursor:", "sleep_start:", "woke_main_sleep:", "retrospect.last_at:", "phone_read:",
        # done-markers of one-time migrations
        "migration.", "migration:", "migrated_", "world.migration.",
        # private packs repo
        "secret_diary.reset_generation:",
    ),
})

#: Done-markers of the one-time migrations that write build data, per table. An export carries them, because a database made
#: from it has none: the migrations would run again on data that is current, clear every entry room or delete a hairstyle
#: nobody owns. A migration that changes characters or play only is not listed; scripts/smoke_variant_identity.py holds the
#: reasons and reports a new marker. The values are "1", "done", "stat" or a time stamp, but for those in COMPUTED_MARKERS.
BUILD_MARKERS: Dict[str, Tuple[str, ...]] = {
    "world_kv": (
        # places, their rooms and props
        "migration.ground_room_v1", "migration.floor_rooms_v1", "migration.room_exit_doors_v1",
        "migration.clear_entry_room_v1", "migration.places_v1", "migration.place_groups_v1", "discovery_scale",
        "world.migration.scale_frame_v2", "hull_wall_kinds_cleanup_v1", "world.migration.prop_fields_to_variants_v1",
        # terrain, and the drops of state prompts
        "migrated_terrain_surface_v1", "migrated_terrain_movement_v1", "migrated_area_relief_v1",
        "migration:skill_drop_blocks_removed",
        # items; the two hair migrations delete and make hairstyles
        "migrated_worn_piece_modes", "redefaulted_unworn_piece_modes", "migrated_shell_mode", "migrated_painted_mode",
        "migrated_trouser_params", "accessory_parts_v1", "prefilled_open_below", "derived_piece_back_texts",
        "migrated_hair_from_body", "migrated_hairstyle_items",
    ),
    "schema_meta": (
        "rooms_composite_pk_v1", "map_icons_removed_v1", "story_arcs_dropped_v1",
        "expression_sets_v1",
    ),
}

#: Of BUILD_MARKERS those whose value is text an admin wrote and may name a character. An export says null for them: set the
#: marker, and compute the value where it is set. expression_sets_v1: expression_sets_migration.ungrouped_shared_keys.
COMPUTED_MARKERS: Dict[str, Tuple[str, ...]] = {"schema_meta": ("expression_sets_v1",)}


# --- the storage folder ------------------------------------------------------------------------------------------------

#: First path component below the world's storage folder.
STORAGE_ENTRIES: Dict[str, str] = assign({
    BUILD: (
        "props", "door_models", "locations", "world_gallery", "items",
        "footwear", "jewellery",            # <store>/<item id>/…: the prepared mesh of an ITEM, not of who wears it
        "ui",                               # the messaging frame an admin made for this world
        "config.json", "world_setup.json",
    ),
    CHARACTER: ("characters", "agents"),    # agents: the folder's name in old worlds
    PLAY: (
        # databases: their content is assigned per table, the files are never copied
        "world.db", "world.db-wal", "world.db-shm", "world.db.restore-tmp",
        "task_queue.db", "task_queue.db-wal", "task_queue.db-shm",
        "secrets.json", ".config-history",
        "variant.json", ".variant",         # which base this world follows, and the work folder of its sync (core.variant)
        "chat_uploads", "events", "instagram", "stories", "storyteller.json",
        "hub_ops", ".world_dev_media", ".last_consolidation", "suitability_cases.json",
        "source",       # build scripts shipped beside the bundled demo world; nothing in the app reads them
        "migration_backup", "world_gallery_backup",
        # files of old worlds that a migration or a fallback reader still names
        "account.json", "events.json", "images", "instagram_feed.json", "items.json", "model_capabilities.json",
        "surface_textures", "world", "world.json",
    ),
    DERIVED: (".cache", "tmp", "scene_render", "build_export",
              "piece_views"),               # <item id>/…: a piece-only view of an item, for its next wearer
})


# --- a character -------------------------------------------------------------------------------------------------------

#: What a variant does with a value or folder of a released character (docs/world-variants.md):
#: ``follow`` - who it is and how it looks: goes on following the base. ``once`` - its starting equipment, what play and
#: the installation change afterwards: arrives with it and is its own from then on. ``local`` - runtime, history, names of
#: others, leftovers of old versions: never leaves the world.
FOLLOW, ONCE, LOCAL = "follow", "once", "local"
CLASSES = (FOLLOW, ONCE, LOCAL)

#: Keys of ``characters.profile_json``. A field of the character's template that is not listed follows; any other key that is not
#: listed is an error (:func:`side_of_profile_key`).
CHARACTER_PROFILE: Dict[str, str] = assign({
    FOLLOW: (
        # who it is
        "template", "language", "species", "breed", "gender", "age", "height", "birthday", "dialogue_style", "communication",
        "linked_to", "shared_soul_sections",
        # how it looks and moves
        "character_appearance", "face_appearance", "body_slots", "body_shape", "decency_preference", "default_outfit",
        "tail_motion", "animation_set", "motion_gravity_scale", "expression_set",
        # its pictures and what its figure is built with
        "profile_image", "full_body_reference", "reference_postprocess", "model_ref_auto", "model_ref_views", "model3d_opts",
        "figure_auto_build", "garment_fit_settings", "footwear_width_cap", "footwear_allowance", "footwear_manual",
    ),
    ONCE: ("equipped_options",),
    LOCAL: (
        "name", "character_name", "created_by",
        # the soul, which lies in soul/*.md: a copy in the profile is older than the file
        "character_personality", "character_presence", "character_task", "character_soul", "character_beliefs",
        "character_lessons", "character_goals", "roleplay_instructions",
        # where it is and what it does
        "current_location", "current_room", "current_activity", "current_activity_detail", "current_feeling", "current_mood",
        "location_changed_at", "activity_changed_at", "pose_key", "pose_flavor", "is_sleeping", "is_wet", "is_intimate",
        "decency_exempt", "active_conditions", "status_effects", "activity_cooldowns", "state_flag_since", "outfit_intent",
        "movement_target", "place", "interaction", "last_interaction_result", "follow_pose_until", "journey",
        "last_journey_result", "order", "dormant_from", "_offmap_return_location", "_offmap_return_room",
        # what it wears: an old profile may still carry it, the truth is character_state
        "equipped_pieces", "equipped_pieces_meta", "equipped_items", "equipped_mesh_pieces", "outfit_worn",
        # belongs to the config
        "outfit_imagegen", "outfit_exceptions",
        # a temporary NPC
        "expires_at", "lifetime", "lifetime_hours", "npc_briefing", "npc_goals", "npc_home", "npc_slot_role", "npc_slot_area",
        "npc_slot_location", "npc_wanderer", "npc_permanent", "npc_pooled_reason", "npc_assets_pending", "npc_figure_gave_up",
        "wander_origin", "wander_target", "arrival_reason", "standing_task", "outfit_description", "hair_appearance",
        "hair_appearance_picture_tried",
        # old worlds; boot migrations remove these
        "current_outfit", "outfit_last_changed", "outfit_last_location", "outfit_body_mode", "outfit_references",
        "garment_paint_colours", "model_pipeline", "base_hairstyle", "hair_method", "hair_colour", "hair_cut", "hair_forward_m",
        "hair_up_m", "hair_tilt_deg", "hair_width_scale", "hair_swing", "hair_stiffness", "hair_shell_mm",
        "hair_subtract_shape", "hair_source_mesh_workflow", "hair_views_mesh_workflow", "haar_seed", "safehair_waves",
        "safehair_outline",
    ),
}, CLASSES)

#: Keys of ``characters.config_json``. Fields and feature switches of the template and the stat rates that are not listed arrive
#: once, any other key that is not listed is an error (:func:`side_of_config_key`).
CHARACTER_CONFIG: Dict[str, str] = assign({
    ONCE: (
        "tts_enabled", "tts_auto", "tts_model", "tts_voice", "tts_param", "tts_speaker_wav", "tool_format", "chat_mode",
        "importance", "mood_tracking", "outfit_imagegen", "relationships_enabled", "photographer_mode",
        "avatar_only_presence", "thoughts_enabled", "retrospect_enabled", "extraction_enabled", "popularity",
        "trustworthiness", "social_dialog_probability", "roles", "romantic_interests",
        "home_location", "home_room",       # travel as "home"
    ),
    LOCAL: (
        "known_locations", "away_note", "romantic_blocked_with", "gallery_allowed_viewers",
        "llm_routing_overrides",            # models of this installation
        # copies every reader injects and a read-then-save writes back
        "name", "tts_language", "decency_preference", "language",
        # old worlds
        "allowed_locations", "outfit_exceptions",
    ),
}, CLASSES)
#: The rates of a stat, whose name the template or a rule gives.
_STAT_RATES = ("_hourly", "_baseline")

#: First path component below the folder of a character. A folder that follows is still chosen from: of ``images`` (the
#: gallery) only the pictures the profile names, and core.build_characters leaves work folders out.
CHARACTER_FILES: Dict[str, str] = assign({
    FOLLOW: ("images", "body_heads", "model_refs", "model3d", "garments", "jewellery", "template_front",
             "soul"),                       # as text in the character's entry, never as a file
    ONCE: ("outfits", "skills"),
    LOCAL: (
        "documents", "chats", "stories", "scheduler", "model", ".cache", ".profile_hash", "pending_reports.json", "diary.json",
        "mood_history.json", "state_history.json", "character_profile.json", "character_config.json",
    ),
}, CLASSES)

#: The groups of a character's files in an export, and the folders each may name.
CHARACTER_FILE_GROUPS: Dict[str, Tuple[str, ...]] = {
    "look": ("images", "body_heads", "model_refs"),     # what the profile names
    "models": ("model_refs", "model3d", "garments", "jewellery", "template_front"),
    "once": ("outfits", "skills"),
    "shown": ("images",),                               # pictures that props of the build show
}

#: The sections of the soul (soul/*.md, core.soul_sections). What play rewrites arrives once.
CHARACTER_SOUL: Dict[str, str] = assign({
    FOLLOW: ("personality", "tasks", "presence", "roleplay_rules", "soul"),
    ONCE: ("beliefs", "lessons", "goals"),
}, CLASSES)


# --- questions ---------------------------------------------------------------------------------------------------------

def side_of_table(name: str) -> Optional[str]:
    """The side of a world.db table, None when nobody assigned it. The core's word beats a package's."""
    return TABLES.get(name) or _package_tables().get(name)


def side_of_kv(key: str) -> Optional[str]:
    """The side of a ``world_kv`` key, None when nobody assigned it."""
    if key in KV_KEYS:
        return KV_KEYS[key]
    prefix = max((p for p in KV_PREFIXES if key.startswith(p)), key=len, default=None)
    return KV_PREFIXES[prefix] if prefix else None


def side_of_entry(name: str) -> Optional[str]:
    """The side of a file or folder directly below the storage folder, None when nobody assigned it."""
    return STORAGE_ENTRIES.get(name)


def _fields_of(template: Optional[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    """Key -> field, for every field of a character template."""
    return {str(f["key"]): f for section in (template or {}).get("sections") or () if isinstance(section, dict)
            for f in section.get("fields") or () if isinstance(f, dict) and f.get("key")}


def side_of_profile_key(key: str, template: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The class of a key in a stored profile, None when nobody assigned it. ``template``: the character's, as
    character_template.get_template gives it; what a skill package adds to it follows, its state flags are local."""
    if key in CHARACTER_PROFILE:
        return CHARACTER_PROFILE[key]
    if key in _package_flags():
        return LOCAL
    field = _fields_of(template).get(key)
    if field is None:
        return None
    return LOCAL if field.get("source_file") or field.get("store") else FOLLOW


def side_of_config_key(key: str, template: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The class of a key in a stored character config, None when nobody assigned it."""
    if key in CHARACTER_CONFIG:
        return CHARACTER_CONFIG[key]
    if key.endswith(_STAT_RATES) or key in ((template or {}).get("features") or {}):
        return ONCE
    return ONCE if (_fields_of(template).get(key) or {}).get("store") == "config" else None


def side_of_character_entry(name: str) -> Optional[str]:
    """The class of a file or folder directly below a character's folder, None when nobody assigned it."""
    return CHARACTER_FILES.get(name)


def _package_flags() -> Set[str]:
    """The state flags the skill packages declare."""
    from app.plugins.loader import declared_packages
    return {flag.flag for package in declared_packages() for flag in package.flags}


def build_tables() -> List[str]:
    """Every build table, a referenced table before the ones that refer to it; the packages' own come last."""
    tables = {**_package_tables(), **TABLES}
    return ([t for t, side in TABLES.items() if side == BUILD]
            + sorted(t for t, side in tables.items() if side == BUILD and t not in TABLES))


def _package_tables() -> Dict[str, str]:
    from app.plugins.loader import package_world_tables
    return package_world_tables()
