"""The build state of a world at one moment: what a build export contains (core.build_export writes it).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 1 and § 2. What goes in is decided here:

* sides: only what core.world_partition calls build. Something without a side is left out and logged once.
* made in play: what core.play_origin.collect names is left out, with its files; pieces a quest laid into a room are
  taken off the entry's quantity.
* characters: name and refusal only (core.variant_age). An item that hangs on characters alone (possession, inventory,
  clothing, outfits, or as a part of such an item) waits in ``held_items`` for one of them, and is left out when none
  of them is accepted. An item that also lies in a room is exported like any other.
* files belong to a record: the folder of a prop, place or item that is not exported stays behind, and so do temporary
  files and the untouched originals in raw/.

The records come from one read transaction, and the files must look the same before the records are read and after the
last file is hashed; otherwise the round starts over. Nothing here writes, takes a write lock or blocks a writer.
"""
import ast
import hashlib
import json
import os
import sqlite3
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

from app.core import play_origin
from app.core import world_partition as partition
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.world_db_schema import SCHEMA_VERSION

logger = get_logger("build_state")

FORMAT = 1
EXPORT_DIR = "build_export"
#: How often an export starts over because the world changed under it.
ROUNDS = 3

_CONFIG = "config.json"
_WORLD_SETUP = "world_setup.json"
_WALK_BOUNDS = "walk.bounds"
#: Suffixes of files being written. The other temporary names of the writers start with a dot.
_TEMPORARY = (".tmp", ".part", ".partial", ".wdm-restore")
#: Build folders whose first level is the id of an item.
_ITEM_FOLDERS = ("items", "footwear", "jewellery")
#: Build folders whose first level is the id of a place.
_PLACE_FOLDERS = ("locations", "world_gallery")
#: A file that changed this recently may change again within the same clock tick: its hash is not cached.
_FRESH_NS = 2_000_000_000
CHUNK = 1 << 20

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
        "migrate_file", "_apply_file_migrations", "_migrate_backend_categories", "_migrate_base_body_routing",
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
        "migrate_ground_rooms_once", "ground_room_action", "ground_room_target", "GROUND_ROOM_ID", "migrate_floor_rooms_once",
        "evict_rooms_to_ground", "_drop_gallery_prompt", "corridor_door_rooms",
        "count_corridor_doors", "ensure_floor_rooms", "floor_levels", "floor_room_id",
        "floor_room_level", "is_floor_room", "FLOOR_ROOM_PREFIX", "migrate_room_exits_once", "project_exit_to_opening",
        "EXIT_DOOR_HEIGHT_M", "EXIT_DOOR_WIDTH_M", "migrate_clear_entry_rooms_once", "_migrate_room_image_prompts"),
}
#: Play moves these fields of an item lying in a room: they are exported, but a change of them alone is no change.
_ITEM_PLAY_FIELDS = ("quantity", "anchors")

Row = Dict[str, Any]
#: size, mtime_ns, ctime_ns, inode
Look = Tuple[int, int, int, int]


class ExportUnstable(RuntimeError):
    """The world kept changing while it was read."""


class Moved(Exception):
    """This round read something that changed meanwhile: start over (:func:`until_stable`)."""


@dataclass(frozen=True)
class BuildState:
    """The build state of the world at one moment. ``files`` is ``{path: {"size", "sha256"}}``; ``walk_bounds`` and the
    ``settings`` are the texts stored in ``world_kv``."""
    tables: Dict[str, List[Row]]
    config: Dict[str, Any]
    world_setup: Dict[str, Any]
    walk_bounds: Optional[str]
    settings: Dict[str, str]
    files: Dict[str, Dict[str, Any]]
    characters: List[Dict[str, str]]
    held_items: Dict[str, List[str]]
    signature: str


# --- the engine --------------------------------------------------------------------------------------------------------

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
    return hashlib.sha256(_dump(sources).encode()).hexdigest()


# --- small helpers -----------------------------------------------------------------------------------------------------

_reported: Set[Tuple[str, str]] = set()


def _without_side(kind: str, name: str) -> None:
    """Log a table, key or folder nobody assigned, once per process."""
    if (kind, name) not in _reported:
        _reported.add((kind, name))
        logger.warning("Build export: %s %r has no side in world_partition and is left out", kind, name)


def _object(text: Any) -> Optional[Dict[str, Any]]:
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read_object(path: Path) -> Dict[str, Any]:
    """The JSON object in a file of the world, {} without one. Its writer may be at work: unreadable means again."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Moved(f"{path.name} is not readable: {e}") from e
    if not isinstance(value, dict):
        raise Moved(f"{path.name} is no JSON object")
    return value


def sync_dir(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path: Path, value: Any) -> None:
    """Write a file so that a reader sees the old content or the new one, also after a power cut."""
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(_dump(value))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    sync_dir(path.parent)


#: Taken when the module is loaded, which app/server.py does at boot: it describes the code that runs, not files somebody
#: changes under a running server.
_ENGINE = {"schema_version": SCHEMA_VERSION, "fingerprint": engine_fingerprint()}


def engine_stamp() -> Dict[str, Any]:
    """Which code wrote the records. Two worlds exchange them only when this is equal: a migration leaves no mark."""
    return dict(_ENGINE)


# --- the records -------------------------------------------------------------------------------------------------------

def _read_rows(conn: sqlite3.Connection) -> Dict[str, List[Row]]:
    """Every build table as stored, in stored order (the order of a place's rooms is their row order)."""
    present = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
    for name in sorted(present):
        if partition.side_of_table(name) is None:
            _without_side("table", name)
    out: Dict[str, List[Row]] = {}
    for table in partition.build_tables():
        if table in present:
            where = partition.ROW_FILTERS.get(table, "1")
            cursor = conn.execute(f'SELECT * FROM "{table}" WHERE {where} ORDER BY rowid')
            names = [column[0] for column in cursor.description]
            out[table] = [dict(zip(names, tuple(row))) for row in cursor.fetchall()]
    return out


def _read_settings(conn: sqlite3.Connection) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, value in conn.execute("SELECT key, value FROM world_kv ORDER BY key").fetchall():
        side = partition.side_of_kv(key)
        if side is None:
            _without_side("key", key)
        elif side == partition.BUILD:
            out[key] = value
    return out


def _keep_built(room: Dict[str, Any], location_id: str, room_id: str, made: play_origin.PlayMade) -> None:
    """Take out of a room, in place, what play put into it."""
    gone: Set[str] = set()
    layout = room.get("layout")
    if isinstance(layout, dict) and isinstance(layout.get("props"), list):
        kept = []
        for placement in layout["props"]:
            if isinstance(placement, dict) and ((location_id, str(placement.get("id"))) in made.room_props
                                                or placement.get("prop_id") in made.props):
                gone.add(str(placement.get("id")))
            else:
                kept.append(placement)
        layout["props"] = kept
        for placement in kept:
            if isinstance(placement, dict) and str(placement.get("on") or "") in gone:
                del placement["on"]     # what stood on it stands on the floor
    if isinstance(room.get("items"), list):
        kept = []
        for entry in room["items"]:
            if isinstance(entry, dict):
                item_id = str(entry.get("item_id") or "")
                if item_id in made.items:
                    continue
                units = made.room_items.get((location_id, room_id, item_id), 0)
                quantity = int(entry.get("quantity", 1) or 1) - units
                if quantity <= 0:
                    continue
                if units:
                    entry["quantity"] = quantity
                if isinstance(entry.get("anchors"), list):
                    entry["anchors"] = [a for a in entry["anchors"][:quantity]
                                        if not (isinstance(a, dict) and str(a.get("on") or "") in gone)]
            kept.append(entry)
        room["items"] = kept
    play_origin.without_marks({"rooms": [room]})


def _drop_play(tables: Dict[str, List[Row]], made: play_origin.PlayMade) -> None:
    """Leave what play made out of the records, in place. A place's row repeats its rooms inside ``meta``."""
    tables["items"] = [row for row in tables["items"] if row["id"] not in made.items]
    tables["world_props"] = [row for row in tables["world_props"]
                             if row["id"] not in made.world_props and row["prop_id"] not in made.props]
    for table in ("locations", "rooms"):
        for row in tables[table]:
            meta = _object(row["meta"])
            if meta is None:
                logger.warning("Build export: the details of %s %r are not readable and are left out", table, row["id"])
                meta = {}
            if table == "rooms":
                _keep_built(meta, row["location_id"], row["id"], made)
            elif isinstance(meta.get("rooms"), list):
                for room in meta["rooms"]:
                    if isinstance(room, dict):
                        _keep_built(room, row["id"], str(room.get("id") or ""), made)
            row["meta"] = json.dumps(meta, ensure_ascii=False)


# --- characters and what hangs on them ---------------------------------------------------------------------------------

def _characters(conn: sqlite3.Connection) -> List[Dict[str, str]]:
    """``{name, refusal}`` of everybody but temporary NPCs and the system's own rows."""
    from app.core.variant_age import refusal_of
    from app.models.character import _is_real_character, is_temporary_npc
    names = [r[0] for r in conn.execute("SELECT name FROM characters ORDER BY name").fetchall()]
    return [{"name": name, "refusal": refusal_of(name)} for name in names
            if _is_real_character(name) and not is_temporary_npc(name)]


def _ids_in(value: Any) -> Set[str]:
    """The item ids in a stored list of ids or map slot -> id."""
    if isinstance(value, dict):
        value = list(value.values())
    return {v for v in value if isinstance(v, str) and v} if isinstance(value, list) else set()


def _holders(conn: sqlite3.Connection, items: List[Row]) -> Dict[str, Set[str]]:
    """Item id -> the characters it hangs on: carried, worn, in a saved outfit (with its hairstyle), or owned."""
    out: Dict[str, Set[str]] = {}

    def hold(name: str, ids: Iterable[str]) -> None:
        for item_id in ids:
            out.setdefault(item_id, set()).add(name)

    for table in ("inventory_items", "equipped_pieces", "equipped_items"):
        for name, item_id in conn.execute(f"SELECT character_name, item_id FROM {table}").fetchall():
            hold(name, [item_id])
    # what is worn lies in the state document; a profile from before that split may still carry it
    for query in ("SELECT character_name, meta FROM character_state", "SELECT name, profile_json FROM characters"):
        for name, document in conn.execute(query).fetchall():
            worn = _object(document) or {}
            for key in ("equipped_pieces", "equipped_items", "equipped_mesh_pieces"):
                hold(name, _ids_in(worn.get(key)))
    for name, pieces, meta in conn.execute("SELECT character_name, pieces, meta FROM outfits_sets").fetchall():
        try:
            hold(name, _ids_in(json.loads(pieces or "[]")))
        except ValueError:
            pass
        hold(name, _ids_in([(_object(meta) or {}).get("hairstyle")]))
    names = {r[0] for r in conn.execute("SELECT name FROM characters").fetchall()}
    for row in items:
        owner = str((_object(row["meta"]) or {}).get("owner") or "").strip()
        if owner in names:      # a free text field: "the miller" holds nothing back
            hold(owner, [row["id"]])
    return out


def _bound_items(conn: sqlite3.Connection, tables: Dict[str, List[Row]]) -> Dict[str, Set[str]]:
    """Item id -> its characters, for every item that hangs on characters ALONE. A part goes where its hosts go."""
    from app.core.accessory_parts import part_ids_of
    lying = {str(entry.get("item_id")) for row in tables["rooms"]
             for entry in (_object(row["meta"]) or {}).get("items") or [] if isinstance(entry, dict)}
    held = _holders(conn, tables["items"])
    free = set(lying)
    parts: Dict[str, Set[str]] = {}
    for row in tables["items"]:
        for part in part_ids_of({**(_object(row["meta"]) or {}), "category": row["category"]}):
            parts.setdefault(part, set()).add(row["id"])
    for part, hosts in parts.items():
        for host in hosts:
            if host in lying or not held.get(host):
                free.add(part)
            else:
                held.setdefault(part, set()).update(held[host])
    return {item_id: names for item_id, names in held.items() if item_id not in free}


# --- the files ---------------------------------------------------------------------------------------------------------

def _look(info: os.stat_result) -> Look:
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


def _scan(root: Path) -> Dict[str, Look]:
    """Every finished file on the build side: path below the storage folder -> what stat says. Links are not followed."""
    from app.blender.refine import RAW_DIR_NAME
    out: Dict[str, Look] = {}

    def visit(entry: os.DirEntry, path: str, depth: int) -> None:
        if entry.name.startswith(".") or entry.name.endswith(_TEMPORARY):
            return
        if entry.is_dir(follow_symlinks=False):
            if depth < 2 or entry.name != RAW_DIR_NAME:     # <store>/<record id>/raw at the earliest
                with os.scandir(entry.path) as children:
                    for child in children:
                        visit(child, f"{path}/{child.name}", depth + 1)
        else:
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                out[path] = _look(info)

    try:
        with os.scandir(root) as entries:
            for entry in entries:
                side = partition.side_of_entry(entry.name)
                if side is None:
                    _without_side("entry", entry.name)
                elif side == partition.BUILD:
                    visit(entry, entry.name, 0)
    except FileNotFoundError as e:
        raise Moved(f"a file went away: {e.filename}") from e
    return out


def _record_of(path: str) -> Tuple[str, str]:
    """``(build folder, id of the record the file belongs to)``; the id is "" for a file directly in the folder."""
    parts = path.split("/")
    return parts[0], parts[1] if len(parts) > 2 else ""


def _file_choice(seen: Iterable[str], tables: Dict[str, List[Row]], props_made: FrozenSet[str],
                 left_out: Set[str]) -> Callable[[str], bool]:
    """Which files go in: those of an exported record, and folders that belong to none (doors, ui) as a whole."""
    from app.core.props import SIDECAR_NAME
    from app.models.inventory import is_shared_item
    props = {_record_of(p)[1] for p in seen if p.startswith("props/") and p.split("/")[2:] == [SIDECAR_NAME]}
    places = {row["id"] for row in tables["locations"]}
    items = {row["id"] for row in tables["items"]}
    folders = {i for folder, i in map(_record_of, seen) if folder in _ITEM_FOLDERS and i}
    items |= {i for i in folders - items - left_out if is_shared_item(i)}
    records = {"props": props - props_made, **dict.fromkeys(_PLACE_FOLDERS, places), **dict.fromkeys(_ITEM_FOLDERS, items)}

    def chosen(path: str) -> bool:
        folder, record = _record_of(path)
        return path not in (_CONFIG, _WORLD_SETUP) and (folder not in records or record in records[folder])

    return chosen


class HashCache:
    """The hash cache of ``hashes.json``: a file is read again only when its stat changed."""
    KEYS = ("size", "mtime_ns", "ctime_ns")

    def __init__(self, root: Path):
        self.root, self.path = root, root / EXPORT_DIR / "hashes.json"
        try:
            known = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        self.known: Dict[str, Dict[str, Any]] = known if isinstance(known, dict) else {}

    def of(self, path: str, look: Look) -> str:
        entry = self.known.get(path)
        if entry and tuple(entry.get(k) for k in self.KEYS) == look[:3]:
            return entry["sha256"]
        digest = hashlib.sha256()
        try:
            with open(self.root / path, "rb") as f:
                while chunk := f.read(CHUNK):
                    digest.update(chunk)
        except FileNotFoundError as e:
            raise Moved(f"{path} went away") from e
        self.known.pop(path, None)
        if time.time_ns() - max(look[1:3]) > _FRESH_NS:
            self.known[path] = {**dict(zip(self.KEYS, look)), "sha256": digest.hexdigest()}
        return digest.hexdigest()

    def save(self, files: Iterable[str]) -> None:
        write_json(self.path, {p: self.known[p] for p in files if p in self.known})


# --- the state ---------------------------------------------------------------------------------------------------------

def _without_secrets(value: Any) -> Any:
    from app.core.config import SENSITIVE_FIELDS
    if isinstance(value, dict):
        return {k: _without_secrets(v) for k, v in value.items() if k not in SENSITIVE_FIELDS}
    return [_without_secrets(v) for v in value] if isinstance(value, list) else value


def _world_config(root: Path) -> Dict[str, Any]:
    """The world layer as stored: no defaults, nothing of the server's settings, no secret."""
    from app.core.config_scope import split_by_scope
    return _without_secrets(split_by_scope(_read_object(root / _CONFIG))[1])


def _comparable(table: str, row: Row) -> Row:
    """The row without what changes without the build changing: partition.IGNORED_FIELDS, and how many pieces of an item
    lie where in a room (an entry that comes or goes does count)."""
    ignored = partition.IGNORED_FIELDS.get(table, frozenset())
    out = {k: v for k, v in row.items() if k not in ignored}
    meta = _object(row.get("meta")) if ignored and "meta" in row else None
    if meta is not None:
        out["meta"] = {k: v for k, v in meta.items() if k not in ignored}
        if table == "rooms":
            out["meta"] = _comparable_room(meta)
        elif table == "locations" and isinstance(meta.get("rooms"), list):
            out["meta"]["rooms"] = [_comparable_room(r) if isinstance(r, dict) else r for r in meta["rooms"]]
    return out


def _comparable_room(room: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in room.items() if k not in partition.IGNORED_FIELDS["rooms"]}
    if isinstance(out.get("items"), list):
        out["items"] = [{k: v for k, v in e.items() if k not in _ITEM_PLAY_FIELDS} if isinstance(e, dict) else e
                        for e in out["items"]]
    return out


def _signature(fields: Mapping[str, Any]) -> str:
    tables = {t: [_comparable(t, row) for row in rows] for t, rows in fields["tables"].items()}
    text = _dump({**fields, "tables": tables, "format": FORMAT, "engine": engine_stamp()})
    return hashlib.sha256(text.encode()).hexdigest()


def collect_round(root: Path, hashes: HashCache) -> BuildState:
    """One round; raises Moved when a file changed between the first look and the last hash."""
    from app.core.db import get_connection
    before = _scan(root)
    conn = get_connection()
    if conn.in_transaction:
        raise RuntimeError("a build export cannot be read inside a write transaction")
    conn.execute("BEGIN")       # deferred: a read snapshot, writers go on
    try:
        tables, settings = _read_rows(conn), _read_settings(conn)
        made = play_origin.collect(conn)
        characters = _characters(conn)
        _drop_play(tables, made)
        bound = _bound_items(conn, tables)
    finally:
        conn.rollback()
    adults = {c["name"] for c in characters if not c["refusal"]}
    left_out = {item_id for item_id, names in bound.items() if not names & adults} | made.items
    tables["items"] = [row for row in tables["items"] if row["id"] not in left_out]
    chosen = _file_choice(before, tables, made.props, left_out)
    files = {path: {"size": before[path][0], "sha256": hashes.of(path, before[path])}
             for path in sorted(before) if chosen(path)}
    exported = {row["id"] for row in tables["items"]} | {i for f, i in map(_record_of, files) if f in _ITEM_FOLDERS}
    fields = {
        "tables": tables, "config": _world_config(root), "world_setup": _read_object(root / _WORLD_SETUP),
        "walk_bounds": settings.pop(_WALK_BOUNDS, None), "settings": settings, "files": files, "characters": characters,
        "held_items": {i: sorted(names & adults) for i, names in sorted(bound.items()) if i in exported},
    }
    after = _scan(root)
    compared = lambda look: {p: v for p, v in look.items() if chosen(p) or p in (_CONFIG, _WORLD_SETUP)}  # noqa: E731
    if compared(before) != compared(after):
        raise Moved("files changed while they were read")
    return BuildState(**fields, signature=_signature(fields))


def until_stable(attempt: Callable[[], Any]) -> Any:
    for number in range(1, ROUNDS + 1):
        try:
            return attempt()
        except Moved as e:
            reason = str(e)
            logger.info("Build export: round %d of %d starts over: %s", number, ROUNDS, reason)
    raise ExportUnstable(f"The world kept changing while it was read ({reason}). Try again when it has settled.")


def collect_state() -> BuildState:
    """The build state of the active world now; writes nothing. ExportUnstable when the world does not hold still."""
    root = get_storage_dir()
    hashes = HashCache(root)
    return until_stable(lambda: collect_round(root, hashes))
