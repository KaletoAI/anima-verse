"""World Dev free mode — the index of the tools.

The tools stand in app/core/world_dev/, one module per subject; a tool registers itself when its module is imported
(world_dev/registry.py, which also runs them: ``run_tool``). This module imports them all and puts them in ONE fixed
order: it is the order of the tool list in the system prompt, whose bytes are a prompt-cache contract
(scripts/smoke_world_dev_roles.py). ``registry.available()`` loads it; import it before ``registry.TOOLS`` is read directly. It
has nothing else to offer.

A new tool gets its place in ``TOOL_ORDER``.
"""
from app.core import world_dev_variant  # noqa: F401 — the tools only a variant has
from app.core.world_dev import (  # noqa: F401 — each registers its tools
    buildings, characters, delete, items, layout, lights, locations, overview, placement, props, read,
    room_props, scenery, systems, terrain, world_props)
from app.core.world_dev.registry import TOOLS

#: Every tool, in the order of every list; the tools of a variant come last.
TOOL_ORDER = (
    "world_overview", "set_build_bounds", "set_walk_bounds", "set_atmosphere", "set_atmosphere_zone",
    "delete_atmosphere_zone", "set_backdrop", "check_enclosure", "find_locations", "get_location",
    "list_catalog", "map_region", "get_area", "find_characters", "get_character", "read_manual",
    "create_location", "update_location", "place_location", "set_room_layout", "build_hull", "attach_sign",
    "detach_sign", "place_building", "place_stack", "update_building", "delete_building", "promote_building",
    "set_building_style", "furnish_rooms", "place_room_prop", "list_room_props", "remove_room_prop",
    "move_room_prop", "add_terrain_area", "update_terrain_area", "add_height_area", "update_height_area",
    "add_terrain_type", "update_terrain_type", "find_props", "create_prop", "create_sign", "update_sign",
    "create_screen", "update_screen", "create_hologram", "update_hologram", "create_effect", "update_effect",
    "set_prop_motion", "place_world_prop", "update_world_prop", "set_prop_blocking", "set_prop_shelter",
    "find_items", "create_item", "give_items", "add_room_item", "describe_template", "create_character",
    "update_character", "set_address", "add_secret", "add_block_rule", "add_event", "create_quest_template",
    "update_quest_template", "place_character", "set_skill", "check_character", "check_run", "delete_created",
    "delete_area", "delete_world_prop", "set_prop_light", "place_light", "update_light", "delete_light",
    "place_viaduct", "update_viaduct", "add_train_line", "update_train_line", "add_flight_path",
    "update_flight_path", "delete_scenery", "check_lights", "variant_status", "preview_variant_sync",
    "list_variant_overrides", "list_variant_conflicts", "list_variant_characters", "resolve_variant_conflict",
    "reset_to_base", "sync_variant", "hide_base_object",
)

if len(set(TOOL_ORDER)) != len(TOOL_ORDER) or set(TOOL_ORDER) != set(TOOLS):
    raise RuntimeError(f"TOOL_ORDER and the registered tools differ: {sorted(set(TOOL_ORDER) ^ set(TOOLS))}")
_ordered = {name: TOOLS[name] for name in TOOL_ORDER}
TOOLS.clear()
TOOLS.update(_ordered)
