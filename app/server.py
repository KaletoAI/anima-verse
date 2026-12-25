"""Main FastAPI application - Refactored modular structure"""
import logging


#: glibc's malloc arena cap for this process. Unset, glibc allows 8 arenas per
#: core (128 on a 16-core host); a thread that meets a locked arena opens a
#: new one, and memory freed into one arena never serves another — with the
#: server's worker, queue and threadpool threads the heap fragments across
#: dozens of arenas and RSS climbs with the thread count instead of the live
#: data. The GIL serializes Python's own allocations anyway, so a few arenas
#: cost no measurable contention; only C extensions (onnxruntime, numpy, PIL)
#: allocate in parallel.
MALLOC_ARENA_MAX = 4


def _cap_malloc_arenas(limit: int) -> None:
    """``mallopt(M_ARENA_MAX, limit)`` as early as possible — arenas already
    open stay, so this runs before the imports below start their threads. A
    libc that is not glibc (musl, macOS) has no such knob: skipped."""
    try:
        import ctypes
        M_ARENA_MAX = -8
        if not ctypes.CDLL("libc.so.6").mallopt(M_ARENA_MAX, limit):
            logging.getLogger("server").warning("mallopt(M_ARENA_MAX) refused")
    except (OSError, AttributeError):
        pass


_cap_malloc_arenas(MALLOC_ARENA_MAX)

#: How long a thread may keep the GIL before another one is let in. Python's
#: default is 5 ms, and a thread that drops the GIL for a syscall waits up to
#: that long to get it back — per CPU-bound thread in the process (figure
#: builds, cut textures, geometry). Two measurements of 2026-11-25, mean per
#: SELECT at 5 ms -> 0.5 ms: 4 CPU-bound threads 42 -> 8.5 ms, 16 threads
#: 250 -> 54 ms (single runs go from 308 ms down to 0.5 ms; the spread is
#: wide). Count on a factor of about five; the CPU-bound threads lose nothing
#: measurable. It cannot preempt C code that keeps the GIL (a large json
#: decode). Plan: docs/superpowers/plans/2026-11-25-event-loop-stability.md.
GIL_SWITCH_INTERVAL_S = 0.0005

import sys as _sys
_sys.setswitchinterval(GIL_SWITCH_INTERVAL_S)
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.core.log import get_logger

logger = get_logger("server")


class _SuppressHealthPolling(logging.Filter):
    """Suppress noisy polling endpoints from uvicorn access logs."""
    _SUPPRESS = {
        "/queue/status",
        "/health",
    }

    def filter(self, record: logging.LogRecord) -> bool:
        args = getattr(record, "args", None)
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            req_path = args[2].partition("?")[0]
            return req_path not in self._SUPPRESS
        return True


logging.getLogger("uvicorn.access").addFilter(_SuppressHealthPolling())
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path

# Initialize storage paths first. The world is chosen by whoever STARTS the
# server — start.sh (--world / --storage) and docker-entrypoint.sh (WORLD) both
# export STORAGE_DIR, and start.sh supplies the ./worlds/demo default. There is
# no fallback here on purpose: importing this module without STORAGE_DIR raises
# paths.StorageNotInitialised instead of silently opening the tracked demo world.
from app.core import paths as _paths
_paths.init()
# The instance directory (per-installation server config) comes the same way:
# INSTANCE_DIR from start.sh (default ./instance) or docker (/app/instance).
_paths.init_instance()

# A variant follows another world (app/core/variant.py). A damaged variant.json ends the start: as an ordinary world it would run without the
# age rule. A sync the last process broke off is thrown away or finished before anything reads the world, its config.json included. When its
# files cannot be put into place, the sync stays open and the world starts all the same.
from app.core import variant as _variant
_variant.refuse_unfinished()
if _variant.link():
    from app.core.variant_apply import recover as _recover_sync
    try:
        _recovered = _recover_sync(_paths.get_storage_dir())
        if _recovered != "nothing":
            logger.warning("Variant: a sync that broke off was %s", _recovered)
    except OSError as _rse:
        logger.error("Variant: the last sync could not be finished: %s", _rse)

# Load the JSON config: the instance layer + the world layer. The boot refuses
# to start while the world still carries instance settings and no instance
# config exists (InstanceConfigMissing names the migration command). The load
# itself is read-only; migrate_file() is the ONE place that persists the
# dead-field strip, the default seeding and the pruning — the running pair of
# files stays current, while every script that merely loads a world leaves
# them untouched.
from app.core.config import (load as _load_config,
                             migrate_file as _migrate_config_file,
                             check_instance_ready as _check_instance_ready,
                             get as _config_get)
_check_instance_ready(_paths.get_config_path(), _paths.get_instance_config_path())
# strict: a broken config.json / secrets.json ends the start loudly instead of
# running on an empty layer that the next save would write over the file.
_load_config(_paths.get_config_path(), _paths.get_instance_config_path(), strict=True)
if _variant.is_variant():       # migrate_file is the first migration
    from app.core.variant_boot import before_migrations as _before_migrations
    _before_migrations()
_migrate_config_file(_paths.get_config_path(), _paths.get_instance_config_path())

# Initialise the world DB (idempotent, creates world.db if needed)
from app.core.db import init_schema as _init_db_schema
_init_db_schema()

# Loaded now, so that the engine stamp describes the code this process runs.
import app.core.engine_stamp  # noqa: E402,F401

# A prop light's single `at` became its `points` list (2026-12-16). FIRST of the
# prop migrations and on the raw files: the store's normalizing read must not
# see an unmigrated light before this has moved the authored point.
try:
    from app.core.prop_light_migration import migrate_prop_lights as _migrate_prop_lights
    _migrate_prop_lights()
except Exception as _ple:  # noqa: BLE001
    logger.warning("prop light migration failed: %s", _ple)

# Run one-time installation and world boot migrations (extracted from server.py).
from app.core.boot_migrations import run_boot_migrations as _run_boot_migrations
_run_boot_migrations()

# Import routers
from app.routes import auth, characters, chat, scheduler, instagram, world, templates, story, story_dev, world_dev, tts, queue as queue_route, logs, admin, notifications, dashboard, events, intents, diary
from app.routes import admin_settings
from app.routes import stat_rules
from app.routes import assets
from app.routes import clip_catalog_loops
from app.routes import game_audio
from app.routes import poses as poses_route
from app.routes import secrets
from app.routes import character_panels as character_panels_route
from app.routes import figure as figure_route
from app.routes import inventory
from app.routes import account
from app.routes import i18n as i18n_route
from app.routes import game_admin as game_admin_route
from app.routes import world_setup as world_setup_route
from app.routes import world_settings as world_settings_route
from app.routes import build_export as build_export_route
from app.routes import variant as variant_route
from app.routes import storyteller as storyteller_route
from app.routes import observer as observer_route
from app.routes import play as play_route
from app.routes import api_images as api_images_route
from app.routes import assist as assist_route
from app.routes import prop_variants as prop_variants_route
from app.routes import prop_actions as prop_actions_route
from app.routes import improvements as improvements_route
from app.routes import npc as npc_route
from app.routes import quests as quests_route
from app.scheduler.scheduler_manager import SchedulerManager
from app.core.dependencies import get_skill_manager
from app.core.provider_manager import initialize_provider_manager
from app.core.tts_service import initialize_tts_service, clear_tts_tmp

# Global Scheduler Instance
_scheduler_manager = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle manager for server startup and shutdown"""
    global _scheduler_manager

    # World Dev free mode: a run left "running" by the last process becomes
    # "interrupted" — nothing else is written (plan 2026-11-22, Task 7).
    from app.core.world_dev_agent import mark_interrupted_on_boot
    mark_interrupted_on_boot()

    # Startup
    from app.core.stat_rewards import register_hooks
    register_hooks()
    # Delete temporary files
    from app.routes.story import clear_story_tmp
    clear_story_tmp()
    clear_tts_tmp()

    from app.core import tool_call_log
    tool_call_log.configure(tool_call_log.LIVE_LOG_FILE)

    # Log retention: entries older than the window are moved out of
    # llm_calls.jsonl + image_prompts.jsonl into their monthly bucket under
    # logs/archive/ (default 5 days, configurable via server.log_retention_days
    # in the admin config). Keeps the live logs from growing without bound
    # without losing the history.
    try:
        from app.utils.llm_logger import prune_logs_on_startup
        _log_pruned = prune_logs_on_startup()
        if _log_pruned.get("archived"):
            logger.info("Log retention: %s", _log_pruned)
    except Exception as _le:
        logger.warning("Log retention at startup failed: %s", _le)

    # Bootstrap a default admin when no user exists yet
    from app.core.users import ensure_default_admin
    ensure_default_admin()

    # Remove obsolete state prompt drops before any runtime prompt reads.
    from app.core.skill_drop_migration import migrate_skill_drop_blocks_once
    migrate_skill_drop_blocks_once()

    # Boot migration (2026-11-20): a state's bone_pose names a package pose ({group: pose id}) instead of raw
    # values; idempotent by format (app/core/bone_pose_migration.py).
    try:
        from app.core.bone_pose_migration import migrate_bone_pose_names
        _bp = migrate_bone_pose_names()
        if _bp:
            logger.info("State bone poses: %d state(s) now name a package pose", _bp)
    except Exception as _bpe:  # noqa: BLE001 — never blocks the boot
        logger.warning("bone pose migration failed: %s", _bpe)

    # Reference pictures a figure uses that were generated/uploaded into the gallery move to
    # model_refs/references (user rule 2026-11-16; idempotent, one log line per file).
    try:
        from app.core.reference_images import move_all_gallery_references
        move_all_gallery_references()
    except Exception as _rm:  # noqa: BLE001 — never blocks the boot
        logger.warning("Moving reference pictures out of the gallery failed: %s", _rm)

    # Add persistent location IDs and clean up legacy filesystem storage.
    from app.models.world import migrate_location_ids
    migrate_location_ids()

    # Promises now live exclusively in intents; legacy memory rows are discarded.
    try:
        from app.models.memory import delete_commitment_memories
        delete_commitment_memories()
    except Exception as exc:
        logger.warning("Obsolete promise memory cleanup failed: %s", exc)

    # World calendar: the game clock stopped being a datetime. Every persisted
    # GAME stamp (clock anchor, sleep starts, thought game_ts, condition /
    # state-flag / journey stamps, scheduler + intent run dates) is rewritten
    # ONCE into the canonical GameTime form. Idempotent by format — an already
    # migrated world converts nothing. See plan-game-calendar.md §2.4.
    try:
        from app.core.game_calendar_migration import migrate_game_calendar_once
        _gc = migrate_game_calendar_once()
        if any(_gc.values()):
            logger.info("Game calendar migration: %s", _gc)
    except Exception as _gce:
        logger.warning("game calendar migration failed: %s", _gce)

    # The game clock stands still while the server is stopped: remove the span
    # since the last liveness stamp, then stamp again. BEFORE anything decides on
    # game_time() (scheduler, flag TTLs, quests, periodic jobs, motion orders).
    try:
        from app.core import timeutils as _clock
        _clock.resume_game_clock()
        _clock.stamp_game_alive()
    except Exception as _gre:
        logger.error("Game clock resume failed: %s", _gre, exc_info=True)

    # A sync that broke off left the world frozen. After the clock: it is what a freeze stops.
    if _variant.is_variant():
        try:
            from app.core.variant_freeze import settle_freeze
            settle_freeze()
        except Exception as _sfr:  # noqa: BLE001 — still owed
            logger.error("The freeze state from before the sync could not be restored: %s", _sfr)

    try:
        from app.core.discovery_scale_migration import migrate_discovery_scale_once
        migrate_discovery_scale_once()
    except Exception as exc:
        logger.warning("Item discovery scale migration failed: %s", exc)

    # 3D scale: one frame (the location footprint square, side
    # map3d.plan_width_m) and one scale factor. Extract plan_width_m and
    # storey_height_m before removing the old model fields (2026-07-28).
    try:
        from app.core.location_model3d import migrate_scale_frame_once
        _sf = migrate_scale_frame_once()
        if _sf:
            logger.info("3D-Massstab migriert: %s", _sf)
    except Exception as _sfe:
        logger.warning("scale-frame migration failed: %s", _sfe)

    try:
        from app.core.hull_model import cleanup_wall_write_back
        _hw = cleanup_wall_write_back()
        if _hw:
            logger.info("Hull wall write-back cleaned: %s", _hw)
    except Exception as _hwe:
        logger.warning("hull wall write-back cleanup failed: %s", _hwe)

    # Location model sources carry a VIEW since 2026-09-02: the bare
    # "building" gallery image type becomes "building-front" once.
    try:
        from app.models.world import migrate_building_image_type_once
        _bt = migrate_building_image_type_once()
        if _bt:
            logger.info("Building image types migrated: %s", _bt)
    except Exception as _bte:
        logger.warning("building image-type migration failed: %s", _bte)

    # The scatter turn modes "fixed"/"quarter" became the single "aligned"
    # (plan-scatter-erweiterung.md, 2026-09-10). Nothing reads the old pair
    # any more, so stored areas are rewritten once — the function logs how
    # many and is idempotent, so it may run on every boot.
    try:
        from app.models.terrain import migrate_scatter_yaw_mode_once
        migrate_scatter_yaw_mode_once()
    except Exception as _sye:
        logger.warning("scatter yaw-mode migration failed: %s", _sye)

    # The 2D map icon is gone (plan-rueckbau-2d-karte.md): delete every
    # gallery image typed "map"/"map_2d" and strip the map-icon keys from
    # every location. Content-idempotent, so it runs on every boot.
    try:
        from app.models.world import migrate_map_images_once
        _mi = migrate_map_images_once()
        if _mi.get("images_deleted") or _mi.get("fields_stripped"):
            logger.info("Map icons removed: %s", _mi)
    except Exception as _mie:
        logger.warning("map icon migration failed: %s", _mie)

    # Surface textures are shared across all worlds, not per world: leftover
    # world folders hand their files to shared/surface_textures/ once, on boot
    # (E5 Task 4, 2026-08-12). The sweep covers EVERY world under the worlds
    # root, not just the one that is open — otherwise a world without an old
    # folder migrates nothing and strands the others (finding B9). Must run
    # BEFORE the kind-meta migration below — that one reads the shared library.
    try:
        from app.core.surface_textures import migrate_world_dirs_once
        _sd = migrate_world_dirs_once()
        if _sd:
            logger.info("Surface texture folder handover to shared: %s", _sd)
    except Exception as _sde:
        logger.warning("surface texture move to shared failed: %s", _sde)

    # Surface kinds: name / ID / description kept apart. Writes the curated
    # wording ONCE into the description field so it stops being an invisible
    # runtime precedence (2026-07-28). Idempotent by content.
    try:
        from app.core.surface_textures import migrate_kind_meta_once
        _km = migrate_kind_meta_once()
        if _km:
            logger.info("Surface kinds migrated: %s", _km)
    except Exception as _kme:
        logger.warning("surface kind-meta migration failed: %s", _kme)

    # A terrain kind now SAYS which surface it wears (terrain_types.surface);
    # the old "same name = same material" match is gone without a fallback.
    # Writes the assignment the old rule derived into every world row, once,
    # so no existing ground is undressed. Runs AFTER the two library
    # migrations above — it asks the library which ids exist.
    try:
        from app.core.terrain_surface_migration import (
            migrate_terrain_surfaces_once)
        _ts = migrate_terrain_surfaces_once()
        if _ts.get("assigned"):
            logger.info("Terrain surfaces assigned: %s", _ts)
    except Exception as _tse:
        logger.warning("terrain surface migration failed: %s", _tse)

    # Terrain declares movement; preserve historical water clips in world poses.
    try:
        from app.core.terrain_movement_migration import migrate_terrain_movement_once
        _tm = migrate_terrain_movement_once()
        if _tm:
            logger.info("Terrain movement migrated: %s", _tm)
    except Exception as _tme:
        logger.warning("terrain movement migration failed: %s", _tme)

    # The micro-relief belongs to the painted AREA now, not to the terrain KIND
    # (2026-08-23): a kind-level amplitude made every meadow in a world equally
    # bumpy. The kind lost the two keys without a fallback reader, so the value
    # the old rule would have used is copied onto every area of that kind once
    # — otherwise every existing world would flatten on this boot. Runs AFTER
    # the surface migration for no reason but order; the two do not touch.
    try:
        from app.core.terrain_relief_migration import migrate_area_relief_once
        _tr = migrate_area_relief_once()
        if _tr and (_tr.get("areas") or _tr.get("kept")):
            logger.info("Terrain relief moved to the areas: %s", _tr)
    except Exception as _tre:
        logger.warning("terrain relief migration failed: %s", _tre)

    # Semantic action inventory depends on legacy stable marker/placement IDs,
    # variant field moves and place-group normalization, in that exact order.
    # Complete the same production preparation before any runtime job starts.
    from app.core.prop_action_migration import prepare_runtime
    prepare_runtime()

    # A sitting/lying pose held without a place is played in mid-air; the
    # pose setter refuses such poses now, this clears the ones written before.
    # AFTER prepare_runtime: a figure in a furniture action keeps its pose.
    try:
        from app.core.places import clear_placeless_poses
        _pp = clear_placeless_poses()
        if _pp:
            logger.info("Poses without their place cleared: %s", ", ".join(_pp))
    except Exception as _ppe:
        logger.warning("placeless pose cleanup failed: %s", _ppe)

    # A character with no location, room, point or journey stands nowhere —
    # off the map with nothing that brings it back (a fresh start used to
    # leave it so). Put it where it belongs: slot, home, schedule hour, free
    # bed (``belonging``). In the background: the bed search composes scenes.
    def _place_unplaced():
        try:
            from app.core.belonging import place_unplaced_characters
            _pu = place_unplaced_characters()
            if _pu:
                logger.info("Characters standing nowhere placed: %s",
                            ", ".join(f"{n} ({how})" for n, how in _pu.items()))
        except Exception as _pue:
            logger.warning("placing characters that stand nowhere failed: %s", _pue)
    import threading as _threading
    _threading.Thread(target=_place_unplaced, name="place-unplaced", daemon=True).start()

    # Picture areas, the door-leaf box and the orientation fix belong to the
    # MODEL FILE now (spec-bild-props-v2.md E1, ruling V0, 2026-08-28): every
    # variant is its own generation with its own axes. The legacy prop-level
    # values are moved ONCE onto the primary variant's active full file (its
    # low file inherits, the pane defaults onto the variant entry); no reader
    # keeps a fallback for the prop-level keys. Idempotent by content — a
    # sidecar without a legacy key is left alone — so no world_kv flag.
    # AFTER the field migration above, which reads the pre-move `rotation`
    # for its size arithmetic.
    try:
        from app.core.prop_areas_migrate import migrate_prop_areas_to_files
        _pa = migrate_prop_areas_to_files()
        if _pa.get("moved"):
            logger.info("Prop area fields moved onto the model files: %s", _pa)
    except Exception as _pae:
        logger.warning("prop area migration failed: %s", _pae)

    # Soul values (personality/presence/tasks/soul/beliefs/lessons/goals) live
    # in the character's soul/*.md files. Saves used to leave a second copy in
    # profile_json that no UI showed and no reset reached, but that the prompt
    # fell back to once the file was cleared — a reset character kept speaking
    # from months-old text. Strips that copy; authored prose whose file is
    # empty is moved INTO the file first, dropped Retrospect text is backed up.
    try:
        from app.core.soul_blob_migration import migrate_soul_blobs_once
        _sb = migrate_soul_blobs_once()
        if _sb:
            logger.info("Soul values stripped from the profile blob: %s", _sb)
    except Exception as _sbe:
        logger.warning("soul-blob migration failed: %s", _sbe)

    # Transit places are gone (plan-rueckbau-2d-karte.md E5): every record
    # flagged passable or bound to a template is deleted with its gallery.
    try:
        from app.models.world import migrate_transit_places_once
        _cleanup_stats = migrate_transit_places_once()
        if _cleanup_stats.get("deleted_locations") or _cleanup_stats.get("fields_stripped"):
            logger.info("Transit-place migration at startup: %s", _cleanup_stats)
    except Exception as _tpe:
        logger.warning("transit-place migration failed: %s", _tpe)

    # Location hygiene: characters keep pointing at places that were deleted
    # before the delete path swept up after itself — a dead id in the travel
    # knowledge is a target the journey engine then refuses, and one in a
    # daily plan used to reach the thought prompt as the raw hex string the
    # character was told to be at.
    try:
        from app.models.world import cleanup_orphan_location_references
        _loc_stats = cleanup_orphan_location_references()
        if any(_loc_stats.values()):
            logger.info("Dangling location references cleaned at startup: %s",
                        _loc_stats)
    except Exception as _lre:
        logger.warning("location-reference cleanup failed: %s", _lre)

    # WHERE IN A ROOM a character stands is the server's word since T4
    # (plan-animationen-echtzeit-stehplatz.md): it is written when somebody
    # enters a room and when it stands up from a place. Everyone who has been
    # standing in a room since before that keeps the point it has — a client
    # invented one until now — so each of them is put on its free standing
    # point once. AFTER the marker migrations above, which the room inventory
    # is read through, and after the dangling-reference cleanup, so no
    # character is placed in a room that no longer exists.
    try:
        from app.core.room_stand_migration import migrate_room_stands_once
        _rs = migrate_room_stands_once()
        if _rs:
            logger.info("room stand migration: %s", _rs)
    except Exception as _rse:
        logger.warning("room stand migration failed: %s", _rse)

    # Background hygiene: prune dead file references in background_images +
    # gallery_meta.json + prompts.json. Deletes no files.
    from app.models.world import cleanup_orphan_backgrounds
    _bg_stats = cleanup_orphan_backgrounds()
    if _bg_stats.get("pruned_bgs") or _bg_stats.get("pruned_meta"):
        logger.info("Background cleanup at startup: %s", _bg_stats)

    # Orphan files: move gallery PNGs without any reference to
    # world_gallery_backup/ (never delete). Runs AFTER the DB/meta cleanup,
    # so references pruned a moment ago cannot wrongly keep files alive.
    from app.models.world import move_orphan_gallery_files
    _orphan_stats = move_orphan_gallery_files()
    if _orphan_stats.get("moved"):
        logger.info("Orphan-Bilder verschoben: %s", _orphan_stats)


    # Migration: rename the legacy narrator-speaker sentinel to the canonical
    # STORYTELLER_SPEAKER in all persisted rows (idempotent, world_kv-marked).
    try:
        from app.models.perception_store import migrate_storyteller_speaker_once
        migrate_storyteller_speaker_once()
    except Exception as _se:
        logger.debug("storyteller-speaker migration failed: %s", _se)

    # Migration: normalize any character whose template is not installed here
    # (e.g. the deleted human-roleplay-nsfw, whose substance lives in packages
    # now) to an installed one. Catches post-migration imports; idempotent,
    # world_kv-marked.
    try:
        from app.models.character_template import migrate_stale_templates_once
        migrate_stale_templates_once()
    except Exception as _te:
        logger.debug("stale-template migration failed: %s", _te)

    # Migration: drop stat values a character's template no longer declares
    # (e.g. a package-declared stat on an animal template without it).
    try:
        from app.models.character_template import migrate_prune_stale_stats_once
        migrate_prune_stale_stats_once()
    except Exception as _pe:
        logger.debug("stale-stats prune failed: %s", _pe)

    # Migration: height moved out of the human package (a word in the build
    # slot) into a standard profile field in centimetres — the 3D client needs
    # a number to scale the figures. Idempotent, world_kv-marked.
    try:
        from app.core.height import migrate_height_to_profile_once
        migrate_height_to_profile_once()
    except Exception as _he:
        logger.debug("height migration failed: %s", _he)

    # Migration: appearance/face prompts saved with tokens the body-slot
    # shrink (bc98b6a) orphaned — every character created from the stale
    # template defaults carries literal {skin_color}/{size}/... into its
    # image and chat prompts. Idempotent, world_kv-marked.
    try:
        from app.core.appearance_token_migration import (
            migrate_dead_appearance_tokens_once)
        _at = migrate_dead_appearance_tokens_once()
        if _at.get("texts"):
            logger.info("Dead appearance tokens cleaned: %s", _at)
    except Exception as _ate:
        logger.debug("dead-appearance-token migration failed: %s", _ate)

    # Migration: per-character render overrides saved in the ComfyUI-era
    # "workflow:<glob>" shape — they resolve to None today, so the configured
    # backend was silently ignored. Idempotent, world_kv-marked.
    try:
        from app.core.workflow_spec_migration import (
            migrate_legacy_workflow_specs_once)
        _ws = migrate_legacy_workflow_specs_once()
        if _ws.get("fields"):
            logger.info("Legacy render specs rewritten: %s", _ws)
    except Exception as _wse:
        logger.debug("legacy workflow-spec migration failed: %s", _wse)

    # Preserve existing extension fingerprints when switches become per-model —
    # before the legacy store import below, which processes its model with them.
    try:
        from app.core.extension_rig import migrate_extension_rig_models_once
        _erm = migrate_extension_rig_models_once()
        if _erm:
            logger.info("Extension rig switches migrated to per-model storage: %s characters", _erm)
    except Exception as _erme:
        logger.warning("Extension rig per-model migration failed: %s", _erme)

    # Migration: the pre-per-outfit global 3D-model store (characters/<name>/
    # model/) lost its routes; import its GLB/FBX into the current outfit's v2
    # slot and drop the legacy folder, so the banned serving fallback can go.
    try:
        from app.core.model3d import migrate_legacy_model_store_once
        migrate_legacy_model_store_once()
    except Exception as _me:
        logger.debug("legacy-model migration failed: %s", _me)

    # Migration: the ground of a location becomes a room of its own — every
    # location gets the reserved ground room, and every character and
    # utterance that stood in no room moves onto it
    # (plan-grundflaeche.md § 8). Idempotent, world_kv-marked.
    try:
        from app.models.world import migrate_ground_rooms_once
        _gr = migrate_ground_rooms_once()
        if any(_gr.values()):
            logger.info("Ground-room migration: %s", _gr)
    except Exception as _gre:
        logger.debug("ground-room migration failed: %s", _gre)

    # Migration: every used storey of a location gets its corridor room, so
    # an unlinked door upstairs or downstairs leads into a hallway instead of
    # into the open (2026-09-09-etagen-flur-design.md § 3.5). Runs after the
    # ground-room migration. Idempotent, world_kv-marked.
    try:
        from app.models.world import migrate_floor_rooms_once
        _fr = migrate_floor_rooms_once()
        if any(_fr.values()):
            logger.info("Floor-room migration: %s", _fr)
    except Exception as _fre:
        logger.debug("floor-room migration failed: %s", _fre)

    # Migration: a stored exit point becomes a door opening on the nearest
    # wall — the doors are the way in and out now
    # (plan-betreten-und-tueren.md § 6). Idempotent (the exit is removed),
    # world_kv-marked.
    try:
        from app.models.world import migrate_room_exits_once
        _rx = migrate_room_exits_once()
        if any(_rx.values()):
            logger.info("Exit-door migration: %s", _rx)
    except Exception as _rxe:
        logger.debug("exit-door migration failed: %s", _rxe)

    # Migration: every location drops its entry room — arriving on the ground
    # is the default now, and a declared entry room is the deliberate
    # exception an author sets by hand (plan-grundflaeche.md § 6). Runs after
    # the ground-room migration, which is what makes that ground exist.
    # Idempotent, world_kv-marked.
    try:
        from app.models.world import migrate_clear_entry_rooms_once
        _er = migrate_clear_entry_rooms_once()
        if any(_er.values()):
            logger.info("Entry-room migration: %s", _er)
    except Exception as _ere:
        logger.debug("entry-room migration failed: %s", _ere)

    logger.info("Initializing Providers...")
    provider_manager = initialize_provider_manager()

    logger.info("Initializing LLM Routing...")
    from app.core import config as _cfg
    _routing = _cfg.get("llm_routing", []) or []
    logger.info("llm_routing: %d Einträge", len(_routing))

    # Warm up models with preload_on_startup=True asynchronously, so
    # llama-swap & co. load the model into memory before the first real
    # user request arrives. create_task = non-blocking.
    try:
        import asyncio as _asyncio
        from app.core.llm_router import preload_models as _preload_models
        _asyncio.create_task(_preload_models())
    except Exception as _pe:
        logger.warning("LLM preload task could not be started: %s", _pe)

    logger.info("Initialisiere Skills (Image Backends, etc.)...")
    skill_manager = get_skill_manager()

    logger.info("Registriere Task-Queue Handler...")
    # Social reactions live in the instagram package now — it registers its
    # queue handlers + hook subscriptions itself when its skills load.
    from app.core.social_dialog import register_social_dialog_handler
    register_social_dialog_handler()
    from app.core import reading_watch
    reading_watch.register()
    from app.core import quest_authoring, quest_auto, quest_engine, quest_judgement, quest_story, quest_types
    quest_types.register()
    quest_engine.register()
    quest_judgement.register()
    quest_authoring.register()
    quest_auto.register()
    quest_story.register()
    from app.core.relationship_decay import register_relationship_decay_handler
    register_relationship_decay_handler()
    from app.core.intent_engine import register_intent_handlers
    register_intent_handlers()
    from app.core.memory_service import register_consolidation_handler
    register_consolidation_handler()
    from app.core.outfit_batch import register_outfit_batch_handler
    register_outfit_batch_handler()
    from app.core.npc_spawn import register_npc_spawn_handler
    register_npc_spawn_handler()
    from app.core.npc_assets import register_npc_assets_handler
    register_npc_assets_handler()
    # World Dev free mode: the ONE global media lane (plan 2026-11-25-world-dev-free-media, Task 8).
    from app.core.world_dev_media import register_world_dev_media_handler
    register_world_dev_media_handler()
    from app.core.pose_animation import register as _reg_pose_anim
    _reg_pose_anim()
    from app.core.pose_transition import register as _reg_pose_transition
    _reg_pose_transition()
    from app.core.improvements.engine import register_improvement_handler
    register_improvement_handler()
    # Importing the package registers the built-in improvement types.
    import app.core.improvements.types  # noqa: F401

    # The age gate of a world variant: whoever has no accepted age is retired
    # before anybody acts. Not in a try: a server that could not check does not start.
    from app.core.variant_gate import settle_all
    for _name, _what in settle_all().items():
        logger.info("Age gate at boot: %s %s", _name, _what)

    # Linked characters: exactly one member of each family stands in the
    # world. Runs AFTER the packages loaded (get_skill_manager above), so a
    # registered `linked.expected_present` provider is asked; the periodic
    # tick repeats it.
    try:
        from app.core.linked_characters import repair_families
        _lf = repair_families()
        if _lf:
            logger.info("Linked families repaired at boot: %d", _lf)
    except Exception as _lfe:
        logger.warning("Linked family repair at boot failed: %s", _lfe)

    # Boot migration (pair scene spec 2026-11-22): multi-person poses without a
    # lead role ask a package's `pose.lead_role_default` once. AFTER the packages
    # loaded, so the provider is registered; a stored answer is never asked again.
    try:
        from app.core.pose_lead_role_migration import migrate_lead_role_once
        _lr = migrate_lead_role_once()
        if _lr:
            logger.info("Pose catalog: lead role pre-filled on %d multi-person poses", _lr)
    except Exception as _lre:
        logger.warning("Lead role migration failed: %s", _lre)

    # Migration (hair-from-body spec 2026-11-11, § Design 6): the hair a
    # character no longer uses goes — every hair item, fit and HairDeck job of
    # a character whose hair method is ``body``, and every edit-chain /
    # subtract leftover. Once per world, world_kv-marked. Synchronous on
    # purpose and AFTER the packages loaded (species hair slots): it must be
    # done before the garment refit sweep and the hub-job resumer below start
    # on the same items; only characters with hair files cost time.
    try:
        from app.core.hair_migration import delete_all_hair_once
        delete_all_hair_once()
    except Exception as _hme:
        logger.warning("Hair migration failed (retried at the next start): %s", _hme)

    # Migration (plan 2026-11-12-unified-worn-pieces Task 3, ruling 4): every
    # stored outfit piece gets its mode (outfit_piece.mesh_mode) from the
    # removed own-mesh flag and its wearers' removed body mode, then both keys
    # leave the items and profiles (figure_migration names them). The world's items and profiles once per
    # world (world_kv-marked), the shared library once per installation (its own marker in the shared items
    # file, Ruling FR-C1); before the garment refit sweep below reads the modes.
    try:
        from app.core.figure_migration import migrate_modes_once
        migrate_modes_once()
    except Exception as _fme:
        logger.warning("Worn-piece mode migration failed (retried at the next start): %s", _fme)

    # Migration (same plan, Task 5, ruling 4): the stored outfit bodies are
    # re-keyed onto their shape keys under the migrated modes where their
    # records match exactly, else left stale (rebuilt on the next Build).
    # Once per world, only after the mode migration; renames only, before the
    # garment refit sweep and the hub-job resumer below touch the bodies.
    try:
        from app.core.figure_migration import rekey_bodies_once
        rekey_bodies_once()
    except Exception as _fre:
        logger.warning("Outfit body re-key failed (retried at the next start): %s", _fre)

    # Migration (same plan, Task 6, Ruling 6a): every outfit model built before
    # the figure records none; the rule before Task 6 judges it once and a
    # current one gets the figure delivered now stamped in (no rebuild).
    try:
        from app.core.figure_migration import stamp_figures_once
        stamp_figures_once()
    except Exception as _fse:
        logger.warning("Outfit model figure stamp failed (retried at the next start): %s", _fse)

    # Migration (same plan, Rulings A10 / A12): the default mode is "in the
    # body" now and a mode is stored only when someone picks it — every outfit
    # piece no test character (stored model_pipeline base_body) wears or owns
    # loses the mode the migration above wrote. The world's items once per
    # world, the shared library once for all worlds (by the first world with
    # test characters); after the figure migrations; item writes only (no
    # Build, no hub job), before the garment refit sweep below reads the modes.
    try:
        from app.core.figure_migration import redefault_modes_once
        redefault_modes_once()
    except Exception as _frd:
        logger.warning("Mode re-default failed (retried at the next start): %s", _frd)

    # Clean-up (same plan, Task 11h, Ruling A13): the "Use base body pipeline"
    # switch is gone — every humanoid is on the pipeline — and its stored
    # profile key model_pipeline leaves every profile. ORDER: strictly AFTER
    # the re-default above, which reads that stored key to find the test
    # characters; drop_pipeline_key_once itself waits (drops nothing, no flag)
    # until the re-default is done, so a world that never booted since the
    # re-default landed still gets it right. Once per world, one log line.
    try:
        from app.core.figure_migration import drop_pipeline_key_once
        drop_pipeline_key_once()
    except Exception as _fpk:
        logger.warning("Pipeline switch removal failed (retried at the next start): %s", _fpk)

    # Clean-up (same plan, Task 11g fix round 1): the per-character globs of
    # the removed fit occasions outfit_back / outfit_side (a CPU composite
    # replaced them) leave every profile. Once per world, one log line.
    try:
        from app.core.figure_migration import drop_fit_globs_once
        drop_fit_globs_once()
    except Exception as _fgd:
        logger.warning("Removed fit globs clean-up failed (retried at the next start): %s", _fgd)

    # Prefill (contact clips and clothes, owner decisions 2026-11-25): every outfit piece on a slot a package's
    # part or channel needs free gets ``outfit_piece.open_below`` once from its words (skirt, dress, kilt, …) —
    # the world's items once per world, the shared library once per installation; after the packages loaded
    # (their contact_free slots decide which pieces count). One log line per flagged item.
    try:
        from app.core.open_below_migration import prefill_once
        prefill_once()
    except Exception as _obp:
        logger.warning("Open-below prefill failed (retried at the next start): %s", _obp)

    # Migration (A168): "Shell from the body" is its own mode — every own-mesh piece whose fits were shells under
    # the removed per-character mesh-shape setting becomes mode "shell", and the setting leaves the profiles. Item
    # and profile writes only (no Build, no hub job); after the mode migrations above, before the refit sweep.
    try:
        from app.core.shell_mode_migration import migrate_shell_mode_once
        migrate_shell_mode_once()
    except Exception as _sme:
        logger.warning("Shell mode migration failed (retried at the next start): %s", _sme)

    # Migration (A224): the worn-piece mode "painted" is gone — every piece stored in it gets its mode of today by
    # an explicit table (two pieces become accessories, every other one goes in the body), the removed per-piece
    # colours leave the profiles. Item and profile writes only (no Build, no hub job); after the mode migrations
    # above, before the refit sweep reads the modes.
    try:
        from app.core.painted_mode_migration import migrate_painted_mode_once
        migrate_painted_mode_once()
    except Exception as _pme:
        logger.warning("Painted mode migration failed (retried at the next start): %s", _pme)

    # Migration (plan-anhaenger Task 5, D1): a necklace's pendant / a belt's buckle made from the host's image become
    # part items — the pendant gets its own item (image copied byte-equal, accepted mesh moved: 0 hub jobs), the
    # image buckle is dropped. Item writes only, once per world and once for the shared library.
    try:
        from app.core.accessory_parts_migration import migrate_parts_once
        migrate_parts_once()
    except Exception as _apm:
        logger.warning("Part item migration failed (retried at the next start): %s", _apm)

    # Migration (bug round 2026-11-20): template trousers saved before A233 kept the skirt's length_m / waist_height,
    # which no trouser reads — they get rise / trouser_length / leg_shape by an explicit mapping, once per world and
    # once for the shared library. Item writes only (no Build, no hub job); the next Build re-drapes them.
    try:
        from app.core.trouser_params_migration import migrate_trouser_params_once
        migrate_trouser_params_once()
    except Exception as _tpm:
        logger.warning("Trouser params migration failed (retried at the next start): %s", _tpm)

    # Migration (same plan, Task 13, D3): hairstyles are items — every humanoid
    # gets ONE hairstyle from today's hair (text, stored method, colour /
    # placement / motion keys), worn and the plain body's own; the legacy
    # profile keys leave. Nothing is rebuilt (the plain body's prompts read
    # the same text). ORDER: after the hair migration above (it reads the
    # stored hair_method and removes old hair items first; this one waits for
    # its flag) and after the figure migrations above, before the garment
    # refit sweep below reads the hair. Once per world, one log line.
    try:
        from app.core.figure_migration import migrate_hairstyles_once
        migrate_hairstyles_once()
    except Exception as _fhs:
        logger.warning("Hairstyle migration failed (retried at the next start): %s", _fhs)

    # the plain body's head becomes part of its identity (decision 2026-11-27); stamps the stored sets once, renders nothing
    try:
        from app.core.figure_migration import stamp_base_heads_once
        stamp_base_heads_once()
    except Exception as _bhs:
        logger.warning("Base head stamp failed (retried at the next start): %s", _bhs)

    # The appearance words leave the identity of a body made from a picture (review 2026-12-25); carries the stored sets
    # over once, renders nothing.
    try:
        from app.core.figure_migration import stamp_base_pictures_once
        stamp_base_pictures_once()
    except Exception as _bps:
        logger.warning("Base picture stamp failed (retried at the next start): %s", _bps)

    # A stored hair job from before the ``made_from`` key learns what it was made from (JSON only), before the settings
    # of a hair backend can be changed.
    try:
        from app.core.figure_migration import stamp_hair_jobs
        stamp_hair_jobs()
    except Exception as _shj:
        logger.warning("Hair job stamp failed (retried at the next start): %s", _shj)

    # Items in the world (Task 6): one anchor per unit — first the one-time move
    # of the old single ``anchor`` into ``anchors``, then a spot for every
    # world-placeable unit that has none yet (both idempotent, every start).
    try:
        from app.core.item_placement import backfill_anchors, migrate_legacy_anchors
        migrated = migrate_legacy_anchors()
        if migrated:
            logger.info("Item anchors: %d room entries moved to one anchor per unit", migrated)
        backfill_anchors()
    except Exception as _iba:
        logger.warning("Item anchor backfill failed: %s", _iba)

    # The last migration that writes build records is through: what they changed is no deviation of a variant.
    if _variant.is_variant():
        from app.core.variant_boot import after_migrations
        after_migrations()

    # Re-make (same plan, Task 11g fix round 2, Ruling C2): the dressed
    # back/side views and worn backs the old MODEL fit made are stale (they
    # came back nude); readers refuse them, and once per world a background
    # thread composites each again from its stored draft on the CPU — no hub
    # job — or removes it (drafted anew by the next Build).
    try:
        from app.core.model_fit_remake import start_once as _remake_model_fits
        _remake_model_fits()
    except Exception as _mfr:
        logger.warning("Model fit re-make not started (retried at the next start): %s", _mfr)

    logger.info("Initializing TTS Service...")
    tts_service = initialize_tts_service()

    # Preload rembg/u2net in the background — avoids a ~5s event-loop block
    # on the first outfit post-processing request.
    try:
        from app.models.character import preload_rembg_session
        preload_rembg_session()
    except Exception as _rembg_err:
        logger.warning("rembg preload not started: %s", _rembg_err)

    # ── Startup Availability Summary ──
    import os as _os
    _summary_lines = ["-" * 80, "AVAILABILITY SUMMARY", "-" * 80]
    for prov in provider_manager.providers.values():
        status = "OK" if prov.available else "FAIL"
        _summary_lines.append(
            f"  Prov  {status:4s}  {prov.name} "
            f"({prov.type}, concurrent={prov.max_concurrent})")
    if not provider_manager.providers:
        _summary_lines.append("  Prov  --    No providers configured")
    for _entry in _routing:
        _ts = ", ".join(f"{t.get('task')}:{t.get('order')}" for t in (_entry.get("tasks") or []))
        _summary_lines.append(
            f"  LLM   OK    {_entry.get('provider','?')} / {_entry.get('model','?')} -> {_ts}")
    if not _routing:
        _summary_lines.append("  LLM   --    No routing entries configured")
    for skill in skill_manager.skills:
        _summary_lines.append(f"  Skill OK    {skill.name}")
    if not skill_manager.skills:
        _summary_lines.append("  Skill --    No skills loaded")
    tts_info = tts_service.status_info()
    if tts_info["enabled"]:
        tts_status = "OK" if tts_info["available"] else "FAIL"
        _summary_lines.append(
            f"  TTS   {tts_status:4s}  {tts_info['backend'].upper()} "
            f"({tts_info['url']}, voice={tts_info['voice']})")
    else:
        _summary_lines.append(f"  TTS   --    Disabled")
    _summary_lines.append("-" * 80)
    logger.info("\n%s", "\n".join(_summary_lines))

    # Character-Validierung (LLM-Overrides, etc.)
    logger.info("Validiere Character-Konfigurationen...")
    from app.core.character_validation import validate_all_characters
    validate_all_characters()

    logger.info("Initialisiere Scheduler...")
    _scheduler_manager = SchedulerManager()
    from app.routes.scheduler import set_scheduler_manager
    set_scheduler_manager(_scheduler_manager)
    logger.info("Scheduler bereit!")

    # Instantiate the thought container — no background task any more,
    # just the access object for ``run_thought_turn``. The AgentLoop calls
    # the function via ``get_thought_runner()``.
    from app.core.thoughts import ThoughtRunner, set_thought_runner
    _thought_runner = ThoughtRunner()
    set_thought_runner(_thought_runner)
    logger.info("ThoughtRunner initialisiert")

    # Warm the pose/expression alias embeddings in the background: a cold
    # cache costs one embedding call per alias on the first match, which ran
    # on the event loop inside a chat turn (5 s measured). After the provider
    # manager (an external embedding route must resolve), before the
    # AgentLoop (its first thought turns match poses).
    try:
        import threading as _threading
        from app.core.pose_catalog import prewarm_alias_embeddings
        _threading.Thread(target=prewarm_alias_embeddings,
                          name="alias-embedding-warmup", daemon=True).start()
    except Exception as _we:
        logger.warning("Alias embedding warm-up not started: %s", _we)

    # Garment fits made by an older fit algorithm (garment_fit.FIT_VERSION)
    # are refitted in the background, one character at a time, CPU only —
    # asset maintenance, so a world freeze does not hold it back.
    try:
        # The CPU refits compute on a process pool (server.refit_workers;
        # app/core/refit_pool.py), created on the first refit.
        from app.core import refit_pool
        refit_pool.enable()
        from app.core.garment_refit import start_sweep
        start_sweep()
    except Exception as _gre:
        logger.warning("Garment refit sweep not started: %s", _gre)

    # Route searches run in worker processes of their own
    # (app/core/route_worker.py), both started warm on a daemon thread.
    try:
        from app.core import route_worker
        route_worker.enable()
    except Exception as _rwe:
        logger.warning("Route workers not started: %s", _rwe)

    # One-time back texts of the outfit pieces (plan 2026-11-12-unified-worn-pieces
    # Task 11e): queued LLM calls at background priority in a daemon thread —
    # never blocking the start, also in a frozen world (no simulation); the
    # world's items once per world, the shared library once for all worlds.
    try:
        from app.core.piece_back_text import start_migration
        start_migration()
    except Exception as _pbt:
        logger.warning("Back text migration not started (retried at the next start): %s", _pbt)

    # Hub jobs that outlived the previous process (docs/hub-job-resume.md):
    # AFTER every handler is registered, BEFORE the AgentLoop and the queue
    # workers start — the resumer takes the guards of the operations it
    # continues synchronously, so an auto-mesh hook or a re-run handler sees
    # those targets as busy instead of submitting the same work again. The
    # hub traffic itself runs on daemon threads.
    try:
        from app.core.hub_ops import start_resumer
        start_resumer()
    except Exception as _hr:
        logger.error("Hub-job resumer failed: %s", _hr, exc_info=True)

    # Start the quest effects worker AFTER the hub resumer so a quest prop whose
    # mesh op outlived the restart already reads as pending (never as failed and
    # never deleted under a resuming generation).
    try:
        from app.core import quest_effects
        quest_effects.start()
    except Exception as _qe:
        logger.error("Quest effects worker not started: %s", _qe, exc_info=True)

    # Motion orders BEFORE the AgentLoop, periodic_jobs and the TravelTicker
    # start (plan E3 decision 7c): pre-order approaches cancelled, old approach
    # journeys dropped, every live order shifted by the downtime since the
    # last liveness stamp, the published index rebuilt, the stamp written —
    # nothing may publish into an empty index or flip on unshifted times first.
    try:
        from app.core import motion_orders
        motion_orders.boot()
    except Exception as _mo:
        logger.error("Motion order boot failed: %s", _mo, exc_info=True)

    # Start the continuous AgentLoop with importance-weighted round robin.
    # Replaces the old periodic tick; pause follows the world pause toggle
    # (task_queue 'default').
    from app.core.agent_loop import get_agent_loop
    _agent_loop = get_agent_loop()
    await _agent_loop.start()
    logger.info("AgentLoop bereit!")

    # TravelTicker: settles running journeys independently of the AgentLoop.
    from app.core.travel_engine import get_travel_ticker
    await get_travel_ticker().start()

    # Start task-queue workers only after all handlers are registered
    # Otherwise recovered persisted tasks fail during recovery.
    from app.core.task_queue import get_task_queue
    # World Dev media (F1): rows of an interrupted run are held BEFORE the
    # workers start — start() turns the last process's lane task back to
    # pending, and that lane must not pick up a row waiting for Accept.
    # Ordering assumption: nothing earlier in this lifespan submits to the
    # task queue (a submit would start the workers before this hold);
    # scripts/smoke_world_dev_media_interrupted.py (h4) pins hold < start < reset.
    try:
        from app.core.world_dev_media import hold_on_boot as _wdm_hold
        _wdm_held = _wdm_hold()
        if _wdm_held:
            logger.info("World Dev media at boot: %d row(s) of interrupted runs held", _wdm_held)
    except Exception as _wdmh:
        logger.error("World Dev media boot hold failed: %s", _wdmh, exc_info=True)
    get_task_queue().start()
    logger.info("Task-Queue Worker gestartet")

    # World Dev media lane: rows left running by the last process are queued
    # again and the one lane task is ensured. AFTER the queue started — a
    # submit before start() would auto-start the workers before every
    # handler is registered, and start() has turned the old lane task (if
    # any) back to pending, so no duplicate is made.
    try:
        from app.core.world_dev_media import reset_on_boot as _wdm_reset
        _wdm_reset_counts = _wdm_reset()
        if any(_wdm_reset_counts.values()):
            logger.info("World Dev media lane at boot: %s", _wdm_reset_counts)
    except Exception as _wdme:
        logger.error("World Dev media lane boot reset failed: %s", _wdme, exc_info=True)

    # Item meshes: a restart leaves the records of the jobs it killed at
    # "running" (Generate disabled, the automatic path skipping them). Reset
    # them and restart the automatic generation of world-placeable items
    # without a mesh — AFTER the queue started, the jobs are tracked tasks.
    try:
        from app.core.item_mesh import recover_interrupted as _recover_item_meshes
        _recover_item_meshes()
    except Exception as _imr:
        logger.warning("Item mesh recovery failed: %s", _imr)

    # A state flag whose package was switched off or removed since the last start has nothing left that would end it.
    try:
        from app.core.flag_lifecycle import clear_ownerless_flags
        clear_ownerless_flags()
    except Exception as _fe:
        logger.warning("Clearing ownerless state flags failed: %s", _fe)

    # Startup event: packages hook one-time bootstrap here (e.g. the
    # attraction package's romantic-interests extraction). Core names only
    # the event; without the package nobody listens (R1).
    try:
        from app.core import hooks
        hooks.emit("startup")
    except Exception as _se:
        logger.debug("startup hook failed: %s", _se)

    # Consolidate memories periodically in the background
    import asyncio as _aio

    async def _periodic_consolidation():
        """Consolidate memories every six hours, independently of server restarts."""
        from app.core.paths import get_storage_dir as _get_sd
        _ts_file = _get_sd() / ".last_consolidation"

        def _hours_since_last() -> float:
            if not _ts_file.exists():
                return 999.0
            try:
                from datetime import datetime as _dt
                last = _dt.fromisoformat(_ts_file.read_text().strip())
                return (_dt.now() - last).total_seconds() / 3600
            except Exception:
                return 999.0

        def _mark_done():
            from datetime import datetime as _dt
            _ts_file.parent.mkdir(parents=True, exist_ok=True)
            _ts_file.write_text(_dt.now().isoformat())

        await _aio.sleep(60)  # Wait briefly for server readiness
        while True:
            # The stamp file, the roster and the submissions are blocking
            # reads and writes: off the event loop.
            hours = await _aio.to_thread(_hours_since_last)
            if hours >= 6:
                try:
                    from app.core.memory_service import run_consolidation_for_all_users
                    await _aio.to_thread(run_consolidation_for_all_users)
                    await _aio.to_thread(_mark_done)
                except Exception as ce:
                    logger.error("Memory consolidation error: %s", ce)
            # Check every 30 minutes whether six hours have elapsed
            await _aio.sleep(30 * 60)

    _consolidation_task = _aio.create_task(_periodic_consolidation())

    async def _game_alive_heartbeat():
        """Liveness stamp of the game clock (timeutils.resume_game_clock)."""
        from app.core import timeutils as _clock
        while True:
            await _aio.sleep(_clock.GAME_ALIVE_HEARTBEAT_S)
            await _aio.to_thread(_clock.stamp_game_alive)

    _game_alive_task = _aio.create_task(_game_alive_heartbeat())

    # A sync that recover() finished above, or whose server stopped too early: who stood in a deleted place goes home, what lies in a changed
    # room gets its spot. In the background like place-unplaced: it composes scenes.
    if _variant.is_variant():
        def _settle_recovered():
            try:
                from app.core.variant_sync import settle_recovered
                settle_recovered()
            except Exception as _sre:  # noqa: BLE001
                logger.error("After the recovered sync: %s", _sre, exc_info=True)
        _threading.Thread(target=_settle_recovered, name="variant-settle", daemon=True).start()

    # Periodic background jobs (replace old ThoughtRunner tick).
    from app.core import periodic_jobs
    periodic_jobs.start()

    from app.core import channel_health
    channel_health.start()

    from app.core import event_loop_watchdog
    event_loop_watchdog.start(tick=0.1, threshold_ms=1000.0)
    # From here on requests are served: every world-DB access on this thread
    # is counted and reported once a minute (app/core/loop_guard.py).
    from app.core import loop_guard
    loop_guard.register_server_loop()

    yield

    loop_guard.unregister()
    event_loop_watchdog.stop()
    _consolidation_task.cancel()
    _game_alive_task.cancel()
    try:
        from app.core import timeutils as _clock
        _clock.stamp_game_alive()
    except Exception as _gae:
        logger.debug("game clock final stamp failed: %s", _gae)
    try:
        channel_health.stop()
    except Exception as _che:
        logger.debug("channel_health stop failed: %s", _che)
    try:
        from app.core import refit_pool
        refit_pool.shutdown()
    except Exception as _rpe:
        logger.debug("Refit pool shutdown failed: %s", _rpe)
    try:
        from app.core import periodic_jobs
        await periodic_jobs.stop()
    except Exception as _pe:
        logger.debug("periodic_jobs stop failed: %s", _pe)
    try:
        from app.core import quest_effects
        quest_effects.stop()
    except Exception as _qee:
        logger.debug("quest_effects stop failed: %s", _qee)

    # Shutdown
    try:
        from app.core.travel_engine import get_travel_ticker
        await get_travel_ticker().stop()
    except Exception as _te:
        logger.debug("TravelTicker stop failed: %s", _te)
    try:
        from app.core.agent_loop import get_agent_loop
        await get_agent_loop().stop()
    except Exception as _ae:
        logger.debug("AgentLoop stop failed: %s", _ae)
    try:
        from app.core.task_queue import get_task_queue
        get_task_queue().stop()
    except Exception as _tqe:
        logger.debug("TaskQueue stop failed: %s", _tqe)
    # The route workers go after the simulation stops above: from here on no
    # new turn or tick starts. One already in flight (an LLM turn, the
    # detached wanderer task) may still ask for a route; a shut-down worker
    # answers it with the reason route_unavailable, which every caller treats
    # as transient and stores nothing for (travel_engine.ROUTE_UNAVAILABLE).
    try:
        from app.core import route_worker
        route_worker.shutdown()
    except Exception as _rwse:
        logger.debug("Route worker shutdown failed: %s", _rwse)
    try:
        from app.core.provider_manager import get_provider_manager
        get_provider_manager().shutdown()
    except Exception as _pme:
        logger.debug("ProviderManager shutdown failed: %s", _pme)
    # ThoughtRunner no longer has a background task, so no stop() is needed
    if _scheduler_manager:
        logger.info("Fahre Scheduler herunter...")
        _scheduler_manager.shutdown()


# Initialize FastAPI app
app = FastAPI(title="Agent System API", version="2.0", lifespan=lifespan)


def _cors_origins() -> list:
    """The origins allowed to call this API cross-site (server.cors_origins).

    `allow_origins=["*"]` together with `allow_credentials=True` makes
    Starlette mirror back whatever Origin asked, so any page a user opened in
    the same network could read this API's answers (SEC-3). Same-origin calls
    — the two SPAs served from this server — need no entry at all; the list is
    for the separately served dev/3D clients.

    Read once at import: the config is already loaded at the top of this
    module, and CORSMiddleware bakes its headers at construction. Changing the
    list therefore needs a server restart.
    """
    from app.core.config_schema import SECTIONS as _SECTIONS
    raw = _config_get("server.cors_origins", None)
    if raw is None:
        # The key is absent until an admin saves the settings page once —
        # migrate_file() does not seed plain scalar defaults. Falling back to
        # the schema's own default keeps ONE source of truth and stops a world
        # that has never opened /admin/settings from locking the dev clients
        # out entirely.
        raw = _SECTIONS["server"]["fields"]["cors_origins"]["default"]
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace(",", "\n").splitlines()]
    else:
        items = [str(x).strip() for x in (raw or [])]
    cleaned = []
    for item in items:
        origin = item.rstrip("/")
        if not origin:
            continue
        if origin == "*":
            logger.warning("Dropping unsafe wildcard '*' from server.cors_origins (credentials enabled)")
            continue
        cleaned.append(origin)
    return cleaned


# Middleware ORDER matters and reads bottom-up: `add_middleware` prepends, so
# the LAST one added is the outermost. Execution is therefore
#   request_timing -> selective_gzip -> sync_stream -> CORS -> user_context -> auth gate -> player_activity
#   -> write gate -> router
# CORSMiddleware wraps user_context_middleware so even 403s emitted by
# user_context_middleware carry CORS headers; player_activity_middleware sits
# inside auth_gate_middleware so anonymous 401 writes never reset idle timers.

# Writes of the build wait while a variant is synchronised; does nothing in an ordinary world.
from app.core.write_gate_middleware import WriteGateMiddleware
app.add_middleware(WriteGateMiddleware)

# The ONE place the user-activity stamp is written: only authenticated humans
# issue HTTP writes, queue work never does, and the improvements admin API
# itself is not player activity.
from app.core.user_activity import activity_middleware_hook


@app.middleware("http")
async def player_activity_middleware(request, call_next):
    activity_middleware_hook(request.method, request.url.path)
    return await call_next(request)


# Default-deny auth gate (SEC-2): no session -> 401, except an explicit
# allowlist; logged-in non-admins are kept out of the admin surfaces.
from app.core.auth_dependency import auth_gate_middleware, user_context_middleware
app.middleware("http")(auth_gate_middleware)

# Resolve current_user_ctx from the session cookie for each request.
app.middleware("http")(user_context_middleware)

# CORS Middleware — named origins only, never "*" with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag"])


from app.core.request_timing import RequestTimingMiddleware
from app.core.selective_gzip import SelectiveGZipMiddleware
from app.core.sync_stream import SyncStreamMiddleware
app.add_middleware(SyncStreamMiddleware)
app.add_middleware(SelectiveGZipMiddleware)
app.add_middleware(RequestTimingMiddleware)

# Include routers
app.include_router(auth.router)
app.include_router(assets.router)
app.include_router(clip_catalog_loops.router)
app.include_router(game_audio.router)
app.include_router(poses_route.router)
app.include_router(characters.router)
app.include_router(character_panels_route.router)
app.include_router(figure_route.router)
app.include_router(npc_route.router)
app.include_router(chat.router)
app.include_router(scheduler.router, prefix="/scheduler", tags=["scheduler"])
app.include_router(instagram.router, tags=["instagram"])
app.include_router(world.router, tags=["world"])
# Prop MODEL VARIANTS — the variant-scoped twins of the prop gallery routes
# above. Registered AFTER world.router: the paths are disjoint
# (…/props/{id}/variants/…), so this is order-independent, but the variant
# routes are an extension of the prop library and belong beside it.
app.include_router(prop_variants_route.router)
app.include_router(prop_actions_route.router)
app.include_router(templates.router)
app.include_router(story.router)
app.include_router(story_dev.router)
app.include_router(world_dev.router)
app.include_router(tts.router)
app.include_router(queue_route.router)
app.include_router(improvements_route.router)
app.include_router(logs.router)
app.include_router(dashboard.router)
app.include_router(admin.router)
app.include_router(admin_settings.router)
app.include_router(stat_rules.router)
app.include_router(stat_rules.world_router)
app.include_router(notifications.router, tags=["notifications"])
app.include_router(events.router, tags=["events"])
from app.routes import rules
app.include_router(rules.router, tags=["rules"])
from app.routes import content_packs
app.include_router(content_packs.router)
app.include_router(intents.router, tags=["intents"])
app.include_router(diary.router, tags=["diary"])
app.include_router(secrets.router, tags=["secrets"])
app.include_router(inventory.router, tags=["inventory"])
app.include_router(i18n_route.router, tags=["i18n"])
app.include_router(account.router)
app.include_router(game_admin_route.router)
app.include_router(world_setup_route.router)
app.include_router(world_settings_route.router)
app.include_router(build_export_route.router)
app.include_router(variant_route.router)
app.include_router(storyteller_route.router)
app.include_router(quests_route.router)
app.include_router(observer_route.router)
app.include_router(play_route.router)
app.include_router(api_images_route.router)
app.include_router(assist_route.router)
from app.routes import shared_lists as shared_lists_route
app.include_router(shared_lists_route.router)
from app.routes import thumbnails as thumbnails_route
app.include_router(thumbnails_route.router)

from app.imagegen.base import MediaGenerationDisabled


# The ONE HTTP mapping of the world's media master switch: every route that
# calls the image service synchronously (render, regenerate, scene photo, mesh,
# video) ends here when `image_generation.enabled` is off, instead of repeating
# the same try/except in three dozen routes. 409 Conflict = the request is
# fine, the world's state refuses it.
@app.exception_handler(MediaGenerationDisabled)
async def media_generation_disabled_handler(_request, exc: MediaGenerationDisabled):
    return JSONResponse(status_code=409,
                        content={"detail": str(exc) or
                                 "Media generation is disabled for this world"})


from app.core.i18n import language_of
from app.core.variant_gate import AgeRefused, CharacterRetired


# The age gate of a world variant: an entry that would let a retired character
# act, speak or be rendered answers 409, a write it refuses 422.
@app.exception_handler(CharacterRetired)
async def character_retired_handler(request, exc: CharacterRetired):
    return JSONResponse(status_code=409, content={"detail": exc.said(language_of(request.headers))})


@app.exception_handler(AgeRefused)
async def age_refused_handler(request, exc: AgeRefused):
    return JSONResponse(status_code=422, content={"detail": exc.said(language_of(request.headers))})


# Static files (the legacy vanilla-JS UI in templates/index.html was removed)
class _StaticFiles(StaticFiles):
    """The static files. A built Game-Admin asset carries the hash of its content in its name, so it never changes
    under its address; everything else (``static/admin``, the HUD, the pages themselves) keeps being revalidated."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.startswith("game_admin/assets/") and response.status_code in (200, 206, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


app.mount("/static", _StaticFiles(directory="static"), name="static")


@app.get("/")
async def read_root():
    """Redirect to the Player UI (legacy index.html removed)."""
    return RedirectResponse(url="/play")


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "version": "2.0"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
