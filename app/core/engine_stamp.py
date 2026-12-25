"""Which code wrote the records of a world: the engine stamp of a build export.

A boot migration leaves no mark in the records it changes, so two worlds may exchange them only when the schema and the
migrations of both are the same code. The stamp names that code (docs/superpowers/specs/2026-12-23-world-variants-design.md
§ 2). A new migration in one of the shared modules has to be listed here; scripts/smoke_build_export.py finds it.
"""
import ast
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from app.core.world_db_schema import SCHEMA_VERSION

#: What decides how a stored record looks (:func:`engine_fingerprint`). These files count as a whole, beside
#: app/core/*migrat*.py:
ENGINE_FILES = ("app/core/boot_migrations.py", "app/core/world_db_schema.py", "app/core/world_partition.py")
#: Of the big shared modules only the migrations app/server.py and boot_migrations.py run count, with the helpers and
#: constants that decide WHAT they write. Left out: general readers,
#: writers, locks and caches of the module, and shipped defaults (scripts/smoke_build_export.py keeps that list).
ENGINE_PARTS: Dict[str, Tuple[str, ...]] = {
    "app/core/animation_clips.py": (
        "migrate_contact_target_words", "RENAMED_CONTACT_TARGETS", "migrate_bend_limits_total", "_bend_limits_total",
        "migrate_partner_shift_roles", "migrate_partner_turn_roles", "add_role_turns", "read_role_turn", "wrap_yaw",
        "CLIP_ROLES"),
    "app/core/config.py": (
        "migrate_file", "_apply_file_migrations", "_migrate_backdrop_sections", "_migrate_backend_categories", "_migrate_base_body_routing",
        "_migrate_footwear_routing", "_migrate_garment_routing", "_migrate_image_routing", "_migrate_item_mesh_routing",
        "_migrate_jewellery_routing", "_migrate_lora_library_out", "_migrate_lora_triggers", "_migrate_mesh_rig_split",
        "_migrate_outfit_side_routing", "_migrate_reference_routing", "_migrate_removed_fit_occasions",
        "_migrate_removed_hair_methods", "_migrate_tpose_view_routing", "_migrate_tts_extra_aliases",
        "_seed_default_marketplace_catalogs", "_seed_default_mesh_backends", "_seed_default_providers",
        "_seed_default_use_cases", "_strip_dead_config_fields", "_strip_dead_use_cases",
        "_strip_legacy_imagegen_prompt_fields", "_seed_routing_copies", "_BASE_BODY_ROUTING_SEEDS", "_FOOTWEAR_ROUTING_SEEDS",
        "_GARMENT_ROUTING_SEEDS", "_IMAGE_ROUTING_SEED", "_IMAGE_ROUTING_LEGACY_FIELDS", "_IMAGE_ROUTING_MESH_FIELD",
        "_ITEM_MESH_ROUTING_SEEDS", "_JEWELLERY_ROUTING_SEEDS", "_OUTFIT_SIDE_ROUTING_SEEDS", "_REFERENCE_ROUTING_SEEDS",
        "_legacy_route_spec", "_dotted_value", "_pop_dotted", "_mesh_routing_occasions", "_quadruped_chain_hints",
        "REMOVED_FIT_OCCASIONS", "REMOVED_PAINTED_OCCASIONS", "REMOVED_HAIR_OCCASIONS", "REMOVED_HAIR_METHODS",
        "LEGACY_HAIR_METHOD_KEY", "HAIRSTYLE_DEFAULT_MODE_KEY", "DEAD_TOPLEVEL_FIELDS", "DEAD_CONFIG_FIELDS", "DEAD_USE_CASES",
        "DEAD_TOPLEVEL_ONLY_FIELDS", "_PROMPT_STYLE_FAMILIES"),
    "app/core/db.py": ("init_schema", "_strip_arc_var", "_parses", "_ARC_VAR", "_ARC_COMMENT_LINE", "_ARC_IF_BLOCK",
                       "_JINJA_COMMENT"),
    "app/core/extension_rig.py": ("migrate_extension_rig_models_once",),
    "app/core/height.py": ("migrate_height_to_profile_once", "migrate_profile_height", "_WORD_TO_CM", "_WORD_TO_CM_NEUTRAL"),
    "app/core/hull_model.py": ("cleanup_wall_write_back",),
    "app/core/interaction_engine.py": ("migrate_members_once",),
    "app/core/item_placement.py": ("migrate_legacy_anchors", "entry_anchors", "Anchor"),
    "app/core/location_model3d.py": ("migrate_scale_frame_once", "_MEASURED_KEYS", "_explicit_plan_width", "_legacy_plan_width"),
    "app/core/model3d.py": ("migrate_legacy_model_store_once", "_MIGRATABLE_EXTS"),
    "app/core/model_fit_remake.py": ("start_once", "remake_once", "remake_character"),
    "app/core/npc_hair.py": ("migrate_npc_hair", "HAIR_FIELD", "extract_hair", "_hair_clauses", "_CLAUSE_SPLIT",
                             "_NOT_HEAD", "_PART_SPLIT", "_names_hair", "hair_text", "_NOT_SCALP", "_HEAD_HAIR", "_BALD",
                             "_HEAD_ONLY_TEXT", "_NONE"),
    "app/core/piece_back_text.py": ("start_migration", "_migrate_in_background", "migrate_once", "_run_scope", "_candidates",
                                    "normalise", "back_field", "FIELD"),
    "app/core/pose_catalog.py": ("migrate_catalog_overlay_once", "migrate_participants_once", "AXES"),
    "app/core/surface_textures.py": ("migrate_world_dirs_once", "_handover_dir", "migrate_kind_meta_once", "SURFACE_SUBJECTS",
                                     "safe_kind", "_KIND_RE", "unslug"),
    "app/models/character_template.py": ("migrate_prune_stale_stats_once", "migrate_stale_templates_once",
                                         "normalize_character_template", "resolve_template_name"),
    "app/models/perception_store.py": ("migrate_storyteller_speaker_once",),
    "app/models/terrain.py": ("migrate_scatter_yaw_mode_once", "_migrate_scatter_yaw_meta", "_RETIRED_YAW_MODES"),
    "app/models/world.py": (
        "migrate_location_ids", "_generate_location_id", "_migrate_filesystem_and_backgrounds", "_migrate_references_to_ids",
        "_migrate_character_refs", "migrate_building_image_type_once", "rewrite_building_types", "migrate_map_images_once",
        "_MAP_ICON_KEYS", "_MAP_ICON_TYPES", "migrate_transit_places_once", "_migrate_transit_places_locked", "_TRANSIT_KEYS",
        "store_migrated", "migrate_ground_rooms_once", "ground_room_action", "ground_room_target", "GROUND_ROOM_ID", "migrate_floor_rooms_once",
        "evict_rooms_to_ground", "_drop_gallery_prompt", "corridor_door_rooms",
        "count_corridor_doors", "ensure_floor_rooms", "floor_levels", "floor_room_id",
        "floor_room_level", "is_floor_room", "FLOOR_ROOM_PREFIX", "migrate_room_exits_once", "project_exit_to_opening",
        "EXIT_DOOR_HEIGHT_M", "EXIT_DOOR_WIDTH_M", "migrate_clear_entry_rooms_once", "_migrate_room_image_prompts"),
}

_ROOT = Path(__file__).resolve().parents[2]


def _source(name: str) -> str:
    return (_ROOT / name).read_text(encoding="utf-8")


def source_parts(text: str) -> Dict[str, str]:
    """Name -> source of every function, class and constant at the top level of a module, decorators included."""
    lines = text.splitlines()
    out: Dict[str, str] = {}
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names, start = [node.name], min([node.lineno, *(d.lineno for d in node.decorator_list)])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names, start = [t.id for t in targets if isinstance(t, ast.Name)], node.lineno
        else:
            continue
        for name in names:
            out[name] = "\n".join(lines[start - 1:node.end_lineno])
    return out


def engine_fingerprint(read: Callable[[str], str] = _source) -> str:
    """SHA-256 over the schema, the partition and every boot migration; ``read`` delivers a source file by its path."""
    whole = set(ENGINE_FILES) | {p.relative_to(_ROOT).as_posix() for p in (_ROOT / "app/core").glob("*migrat*.py")}
    sources = {name: read(name) for name in whole}
    for module, names in ENGINE_PARTS.items():
        parts = source_parts(read(module))
        # a name that is gone counts as empty; scripts/smoke_build_export.py reports it
        sources.update({f"{module}:{name}": parts.get(name, "") for name in names})
    return hashlib.sha256(json.dumps(sources, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


#: Taken when the module is loaded, which app/server.py does at boot: it describes the code that runs, not files somebody
#: changes under a running server.
_ENGINE = {"schema_version": SCHEMA_VERSION, "fingerprint": engine_fingerprint()}


def engine_stamp() -> Dict[str, Any]:
    """Which code wrote the records. Two worlds exchange them only when this is equal: a migration leaves no mark."""
    return dict(_ENGINE)
