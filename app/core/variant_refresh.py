"""After a sync put rows and files into place: drop every cache that holds the old ones, and tell the clients.

The sync writes rows and files itself, past the writers that do this for their own record. One rule each, in the order in which the
caches read each other; only what was touched. The caller still holds the gate and the write locks, so nobody reads a new row through an
old cache in between. A step that fails is logged and the others go on: the world is written, and a restart drops every cache anyway.

Never from here: anything that queues a render. What a changed item makes stale is for the admin to decide (variant_sync, ``stale_media``).
"""
from typing import Callable, Iterable, List, Set, Tuple

from app.core.log import get_logger
from app.core.variant_paths import CHARACTERS
from app.core.variant_units import IN_A_PLACE, Unit, parts_of

logger = get_logger("variant_refresh")


def places_in(units: Iterable[Unit]) -> Set[str]:
    return {parts_of(kind, ident)[0] for kind, ident, _ in units if kind in IN_A_PLACE}


def characters_in(units: Iterable[Unit], paths: Iterable[str]) -> Set[str]:
    """Of whom something was written or removed."""
    return {ident for kind, ident, _ in units if kind == "character"} | {path.split("/")[1] for path in paths if path.startswith(f"{CHARACTERS}/")}


def after(units: Iterable[Unit], paths: Iterable[str]) -> None:
    """``units``: everything the sync set or dropped, and whose row it rewrote; ``paths``: every file it wrote or removed."""
    units, paths = list(units), list(paths)
    kinds = {unit[0] for unit in units}
    settings = {ident for kind, ident, _ in units if kind == "settings"}
    sections = {field.split(".")[0] for kind, _, field in units if kind == "config"}
    folders = {path.split("/")[0] for path in paths}
    places = places_in(units)
    world = kinds & (IN_A_PLACE | {"terrain_area", "height_area"})
    props = kinds & {"prop", "prop_variant"}
    people = characters_in(units, paths)
    steps: List[Tuple[object, Callable[[], None]]] = [
        ("terrain_type" in kinds, _terrain_types), ("terrain_area" in kinds, _terrain), ("world_prop" in kinds, _world_props),
        ("scenery" in kinds, _scenery), ("world_light" in kinds, _lights), ("walk.bounds" in settings, _walk_bounds),
        ("building_style" in kinds, _styles), (world, _world),
        ("rule" in kinds, lambda: _rules([ident for kind, ident, _ in units if kind == "rule"])), ("prompt_filter" in kinds, _filters),
        ("template_override" in kinds, _templates), ("item" in kinds, _items), ("pose" in kinds, _poses), ("stat_override" in kinds, _stats),
        ("clip_transition" in kinds, _clips), ("config" in kinds, lambda: _config(sections)),
        (props or folders & {"props", "locations"}, _models), ("door_models" in folders, _doors),
        (props or "pose" in kinds or places, _places), (paths, lambda: _thumbnails(paths)), (places, lambda: _scenes(places)),
        (people, lambda: _characters(people, paths))]
    for touched, step in steps:
        if touched:
            try:
                step()
            except Exception as e:  # noqa: BLE001 — see the module docstring
                logger.error("After the sync: %s failed: %s", getattr(step, "__name__", "a step"), e, exc_info=True)


def _terrain_types() -> None:
    from app.core.terrain_types import _bump_types_generation
    _bump_types_generation()


def _terrain() -> None:
    from app.models.terrain import _bump_terrain_generation
    _bump_terrain_generation()


def _world_props() -> None:
    from app.models.world_props import _bump_world_props_generation
    _bump_world_props_generation()


def _scenery() -> None:
    from app.models.scenery import _bump_scenery_generation
    _bump_scenery_generation()


def _lights() -> None:
    from app.models.world_lights import _bump_generation
    _bump_generation()


def _walk_bounds() -> None:
    from app.core.walk_blockers import _bump_walk_bounds_generation
    _bump_walk_bounds_generation()


def _styles() -> None:
    from app.core.hull_styles import _style_changed
    _style_changed()


def _world() -> None:
    """The places, and the relief, which reads places, painted areas and height areas: once for all."""
    from app.models.world import _after_world_write
    _after_world_write(sync_world=True)


def _rules(ids: List[str]) -> None:
    from app.models.rules import _rules_changed
    _rules_changed([{"id": ident} for ident in set(ids)], [])       # whom they were about is gone: everybody looks again


def _filters() -> None:
    from app.core.prompt_filters import invalidate_filter_snapshot
    invalidate_filter_snapshot()


def _templates() -> None:
    from app.core.template_overrides import _invalidate
    _invalidate()


def _items() -> None:
    from app.core.motion_item_cache import invalidate
    invalidate()


def _poses() -> None:
    from app.core.pose_catalog_edit import after_write
    after_write()


def _stats() -> None:
    from app.core.stat_rules import invalidate
    invalidate()


def _clips() -> None:
    from app.core.animation_clips import notify_library_changed
    notify_library_changed()


def _config(sections: Set[str]) -> None:
    from app.core import config, config_admin, config_scope
    config.reload()
    config_admin.apply_section_reloads(sorted(sections), config_scope.WORLD)


def _models() -> None:
    from app.core.model_water import forget_water
    forget_water()      # with the walking surfaces and the token of the prop library


def _doors() -> None:
    from app.core.door_models import bump_generation
    bump_generation()


def _places() -> None:
    from app.core.places import invalidate
    invalidate()


def _thumbnails(paths: List[str]) -> None:
    from app.core.paths import get_storage_dir
    from app.core.thumbnails import forget_sources
    root = get_storage_dir()
    forget_sources([root / path for path in paths])


def _characters(names: Set[str], paths: List[str]) -> None:
    from app.core.variant_characters import refresh
    refresh(names, [path for path in paths if path.startswith(f"{CHARACTERS}/")])


def _scenes(places: Set[str]) -> None:
    from app.core import sync_topics
    sync_topics.notify("scene", to=[sync_topics.AtLocation(place) for place in sorted(places)])
