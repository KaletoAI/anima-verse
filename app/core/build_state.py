"""The build state of a world at one moment: what a build export contains (core.build_export writes it).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 1 and § 2. What goes in is decided here:

* sides: only what core.world_partition calls build. Something without a side is left out and logged once.
* made in play: what core.play_origin.collect names is left out, with its files and what refers to it; pieces a quest laid
  into a room are taken off the entry's quantity.
* characters: an accepted one (core.variant_age) with what core.build_characters reads of it, everybody else with name and
  reason only. An item that hangs on characters alone (possession, inventory,
  clothing, outfits, or as a part of such an item) waits in ``held_items`` for one of them, and is left out when none
  of them is accepted. An item that also lies in a room is exported like any other.
* rules, quests and every other record that names a character in a structured field: core.build_names.
* files belong to a record: the folder of a prop, place or item that is not exported stays behind, and so do temporary
  files and the untouched originals in raw/. A JSON file leaves without what it says about someone or something that stays
  behind: core.build_files.

The records come from one read transaction, and the files must look the same before the records are read and after the
last file is hashed; otherwise the round starts over. Nothing here writes, takes a write lock or blocks a writer.
"""
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet, Any, Callable, Dict, FrozenSet, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import play_origin
from app.core import world_partition as partition
from app.core.build_files import RoomsMade, cleaned, pictures_in
from app.core.build_names import Refusal, details, folded, name_finder, release_names
from app.core.engine_stamp import engine_stamp
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.shell_mode_migration import RETRY

logger = get_logger("build_state")

FORMAT = 3
EXPORT_DIR = "build_export"
#: How often an export starts over because the world changed under it.
ROUNDS = 3

_CONFIG = "config.json"
_WORLD_SETUP = "world_setup.json"
_WALK_BOUNDS = "walk.bounds"
#: Suffixes of files being written. The other temporary names of the writers start with a dot.
TEMPORARY = (".tmp", ".part", ".partial", ".wdm-restore")
#: Build folders whose first level is the id of an item.
_ITEM_FOLDERS = ("items", "footwear", "jewellery")
#: Build folders whose first level is the id of a place.
_PLACE_FOLDERS = ("locations", "world_gallery")
#: A file that changed this recently may change again within the same clock tick: its hash is not cached.
_FRESH_NS = 2_000_000_000
CHUNK = 1 << 20

#: Play moves these fields of an item lying in a room: they are exported, but a change of them alone is no change.
_ITEM_PLAY_FIELDS = ("quantity", "anchors")

Row = Dict[str, Any]
#: size, mtime_ns, ctime_ns, inode
Look = Tuple[int, int, int, int]


class ExportUnstable(Refusal):
    """The world kept changing while it was read."""


class Moved(Exception):
    """This round read something that changed meanwhile: start over (:func:`until_stable`)."""


@dataclass(frozen=True)
class BuildState:
    """The build state of the world at one moment. ``files`` is ``{path: {"size", "sha256"}}``; ``walk_bounds`` and the
    ``settings`` are the texts stored in ``world_kv``; ``markers`` says which one-time migrations these records have behind them
    (partition.BUILD_MARKERS) and is not in the signature. ``characters`` and ``character_files``: core.build_characters; what
    of them arrives once is not in the signature either. ``sources`` is every file by its path below the storage folder,
    ``rewritten`` holds the bytes of those that do not leave as they lie in the world, without those :class:`Records` knew."""
    tables: Dict[str, List[Row]]
    config: Dict[str, Any]
    world_setup: Dict[str, Any]
    walk_bounds: Optional[str]
    settings: Dict[str, str]
    files: Dict[str, Dict[str, Any]]
    characters: List[Dict[str, Any]]
    character_files: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]]
    held_items: Dict[str, List[str]]
    held_rules: Dict[str, List[str]]
    held_quests: Dict[str, List[str]]
    held_props: Dict[str, List[str]]
    dropped_conditions: List[Dict[str, Any]]
    dropped_rules: int
    markers: Dict[str, Dict[str, Optional[str]]]
    signature: str
    sources: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    rewritten: Dict[str, bytes] = field(default_factory=dict)

    def signed_files(self) -> Iterator[Dict[str, Any]]:
        """The files the signature covers."""
        return file_infos({"files": self.files, "character_files": _followed(self.character_files)})


def file_infos(manifest: Mapping[str, Any]) -> Iterator[Dict[str, Any]]:
    """``{size, sha256}`` of every file a manifest names, the characters' too; an older export has none of those."""
    yield from manifest["files"].values()
    for groups in (manifest.get("character_files") or {}).values():
        for found in groups.values():
            yield from found.values()


def _followed(character_files: Mapping[str, Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {name: {g: found for g, found in groups.items() if g != partition.ONCE} for name, groups in character_files.items()}


# --- small helpers -----------------------------------------------------------------------------------------------------

_reported: Set[Tuple[str, str]] = set()


def without_side(kind: str, name: str) -> None:
    """Log a table, key or folder nobody assigned, once per process."""
    if (kind, name) not in _reported:
        _reported.add((kind, name))
        logger.warning("Build export: %s %r has no side in world_partition and is left out", kind, name)


def as_object(text: Any) -> Optional[Dict[str, Any]]:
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
    """Write a file so that a reader sees the old content or the new one, also after a power cut. Two may write the same one."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(_dump(value))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    sync_dir(path.parent)


# --- the records -------------------------------------------------------------------------------------------------------

def read_rows(conn: sqlite3.Connection) -> Dict[str, List[Row]]:
    """Every build table as stored, in stored order (the order of a place's rooms is their row order)."""
    present = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
    for name in sorted(present):
        if partition.side_of_table(name) is None:
            without_side("table", name)
    out: Dict[str, List[Row]] = {}
    for table in partition.build_tables():
        if table in present:
            out[table] = _rows_of(conn, table)
    return out


def _rows_of(conn: sqlite3.Connection, table: str, column: str = "", value: str = "") -> List[Row]:
    """The build rows of a table; with a column only those that hold the value there."""
    where = partition.ROW_FILTERS.get(table, "1") + (f' AND "{column}"=?' if column else "")
    cursor = conn.execute(f'SELECT * FROM "{table}" WHERE {where} ORDER BY rowid', (value,) if column else ())
    names = [found[0] for found in cursor.description]
    return [dict(zip(names, tuple(row))) for row in cursor.fetchall()]


def read_settings(conn: sqlite3.Connection) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, value in conn.execute("SELECT key, value FROM world_kv ORDER BY key").fetchall():
        side = partition.side_of_kv(key)
        if side is None:
            without_side("key", key)
        elif side == partition.BUILD:
            out[key] = value
    return out


def _done(value: str) -> str:
    """A marker that still names items for the next start (shell_mode_migration) leaves this world as finished: the other
    database would judge those items by the choices of its own characters."""
    return "done" if value.startswith(RETRY) else value


def _read_markers(conn: sqlite3.Connection) -> Dict[str, Dict[str, Optional[str]]]:
    """The done-markers that are set; None in place of a value that does not leave this world."""
    out: Dict[str, Dict[str, Optional[str]]] = {}
    for table, keys in partition.BUILD_MARKERS.items():
        computed = partition.COMPUTED_MARKERS.get(table, ())
        rows = conn.execute(f"SELECT key, value FROM {table} ORDER BY key").fetchall()
        out[table] = {key: None if key in computed else _done(value) for key, value in rows if key in keys}
    return out


def _keep_built(room: Dict[str, Any], location_id: str, room_id: str, made: play_origin.PlayMade) -> None:
    """Take out of a room, in place, what play put into it, and the doors into rooms that play made."""
    gone: Set[str] = set()
    layout = room.get("layout")
    if isinstance(layout, dict) and isinstance(layout.get("openings"), list):
        kept = []
        for opening in layout["openings"]:
            if isinstance(opening, dict) and (location_id, str(opening.get("to") or "")) in made.rooms:
                if opening.get("type") != "window":
                    continue
                del opening["to"]       # one can still look out
            kept.append(opening)
        layout["openings"] = kept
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
                entry.pop("found_by", None)     # who discovered it
                if isinstance(entry.get("anchors"), list):
                    entry["anchors"] = [a for a in entry["anchors"][:quantity]
                                        if not (isinstance(a, dict) and str(a.get("on") or "") in gone)]
            kept.append(entry)
        room["items"] = kept
    play_origin.without_marks({"rooms": [room]})


def _rooms_made(root: Path, made: play_origin.PlayMade) -> Dict[str, RoomsMade]:
    """Place id -> its rooms made in play and their gallery pictures."""
    out: Dict[str, RoomsMade] = {}
    for place in {place for place, _ in made.rooms}:
        rooms = frozenset(room for p, room in made.rooms if p == place)
        shown = _read_object(root / "world_gallery" / place / "gallery_meta.json").get("rooms")
        out[place] = RoomsMade(rooms, frozenset(
            image for image, room in (shown.items() if isinstance(shown, dict) else ()) if room in rooms))
    return out


def _without_rooms(row: Row, meta: Dict[str, Any], gone: RoomsMade) -> None:
    """Take rooms made in play out of a place, in place, with everything in it that refers to them."""
    if isinstance(meta.get("rooms"), list):
        meta["rooms"] = [r for r in meta["rooms"] if not (isinstance(r, dict) and str(r.get("id") or "") in gone.rooms)]
    if str(meta.get("entry_room") or "") in gone.rooms:
        del meta["entry_room"]
    for slot in meta.get("npc_slots") or []:
        if isinstance(slot, dict) and str(slot.get("room") or "") in gone.rooms:
            slot["room"] = ""
    if isinstance(meta.get("background_images"), list):
        meta["background_images"] = [i for i in meta["background_images"] if i not in gone.images]
    shown = as_object(f'{{"images": {row.get("background_images") or "[]"}}}')
    if shown and isinstance(shown["images"], list):
        row["background_images"] = json.dumps([i for i in shown["images"] if i not in gone.images], ensure_ascii=False)


def _drop_play(tables: Dict[str, List[Row]], made: play_origin.PlayMade, rooms_made: Mapping[str, RoomsMade]) -> None:
    """Leave what play made out of the records, in place. A place's row repeats its rooms inside ``meta``."""
    tables["rooms"] = [row for row in tables["rooms"] if (row["location_id"], row["id"]) not in made.rooms]
    tables["items"] = [row for row in tables["items"] if row["id"] not in made.items]
    # a random event locks its place with rules of its own (rules.add_event_rule)
    tables["rules"] = [row for row in tables["rules"] if not details("rules", row).get("event_id")]
    tables["world_props"] = [row for row in tables["world_props"]
                             if row["id"] not in made.world_props and row["prop_id"] not in made.props]
    for table in ("locations", "rooms"):
        for row in tables[table]:
            meta = details(table, row)
            if table == "locations" and row["id"] in rooms_made:
                _without_rooms(row, meta, rooms_made[row["id"]])
            if table == "rooms":
                _keep_built(meta, row["location_id"], row["id"], made)
            elif isinstance(meta.get("rooms"), list):
                for room in meta["rooms"]:
                    if isinstance(room, dict):
                        _keep_built(room, row["id"], str(room.get("id") or ""), made)
            row["meta"] = json.dumps(meta, ensure_ascii=False)


# --- characters and what hangs on them ---------------------------------------------------------------------------------

def _characters(conn: sqlite3.Connection) -> Tuple[List[Dict[str, str]], Set[str]]:
    """``{name, refusal}`` of everybody but temporary NPCs and the system's own rows; and the names of the NPCs."""
    from app.core.variant_age import UNREADABLE, refusal_of
    from app.models.character import _is_real_character, is_temporary_npc
    rows = conn.execute("SELECT name, template, profile_json FROM characters ORDER BY name").fetchall()
    names = [r[0] for r in rows]
    # from the row: the general reader logs a stack trace for a damaged profile, and this runs once a minute
    passing = {name for name, template, document in rows if is_temporary_npc(
        name, profile={"template": (as_object(document) or {}).get("template", (template or "").strip())})}
    listed = [{"name": name, "refusal": refusal_of(name)} for name in names if _is_real_character(name) and name not in passing]
    accepted = {c["name"] for c in listed if not c["refusal"]}
    for name, _template, document in rows:
        leader = str((as_object(document) or {}).get("linked_to") or "").strip()
        if name in accepted and leader and leader not in accepted:      # a body goes nowhere without its mind
            next(c for c in listed if c["name"] == name)["refusal"] = UNREADABLE
    return listed, passing


def _ids_in(value: Any) -> Set[str]:
    """The item ids in a stored list of ids or map slot -> id."""
    if isinstance(value, dict):
        value = list(value.values())
    return {v for v in value if isinstance(v, str) and v} if isinstance(value, list) else set()


def holders(conn: sqlite3.Connection, items: List[Row]) -> Dict[str, Set[str]]:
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
            worn = as_object(document) or {}
            for key in ("equipped_pieces", "equipped_items", "equipped_mesh_pieces"):
                hold(name, _ids_in(worn.get(key)))
    for name, pieces, meta in conn.execute("SELECT character_name, pieces, meta FROM outfits_sets").fetchall():
        try:
            hold(name, _ids_in(json.loads(pieces or "[]")))
        except ValueError:
            pass
        hold(name, _ids_in([(as_object(meta) or {}).get("hairstyle")]))
    names = {r[0].casefold(): r[0] for r in conn.execute("SELECT name FROM characters").fetchall()}
    for row in items:
        owner = str(details("items", row).get("owner") or "").strip().casefold()
        if owner in names:      # a free text field: "the miller" holds nothing back
            hold(names[owner], [row["id"]])
    return out


def _bound_items(conn: sqlite3.Connection, tables: Dict[str, List[Row]]) -> Dict[str, Set[str]]:
    """Item id -> its characters, for every item that hangs on characters ALONE. A part goes where its hosts go."""
    from app.core.accessory_parts import part_ids_of
    lying = {str(entry.get("item_id")) for row in tables["rooms"]
             for entry in (as_object(row["meta"]) or {}).get("items") or [] if isinstance(entry, dict)}
    held = holders(conn, tables["items"])
    free = set(lying)
    parts: Dict[str, Set[str]] = {}
    for row in tables["items"]:
        for part in part_ids_of({**details("items", row), "category": row["category"]}):
            parts.setdefault(part, set()).add(row["id"])
    for part, hosts in parts.items():
        for host in hosts:
            if host in lying or not held.get(host):
                free.add(part)
            else:
                held.setdefault(part, set()).update(held[host])
    return {item_id: names for item_id, names in held.items() if item_id not in free}


# --- the files ---------------------------------------------------------------------------------------------------------

def look_of(info: os.stat_result) -> Look:
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


def _scan(root: Path, records: Optional[Iterable[str]] = None) -> Dict[str, Look]:
    """Every finished file on the build side: path below the storage folder -> what stat says. Links are not followed. With ``records`` only what lies in
    these folders ("<build folder>/<record id>"), which need not exist."""
    from app.blender.refine import RAW_DIR_NAME
    out: Dict[str, Look] = {}

    def visit(entry: os.DirEntry, path: str, depth: int) -> None:
        if entry.name.startswith(".") or entry.name.endswith(TEMPORARY):
            return
        if entry.is_dir(follow_symlinks=False):
            if depth < 2 or entry.name != RAW_DIR_NAME:     # <store>/<record id>/raw at the earliest
                with os.scandir(entry.path) as children:
                    for child in children:
                        visit(child, f"{path}/{child.name}", depth + 1)
        else:
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                out[path] = look_of(info)

    try:
        for record in records or ():
            folder = root / record
            if not folder.name.startswith(".") and not folder.name.endswith(TEMPORARY) and folder.is_dir() and not folder.is_symlink():
                with os.scandir(folder) as children:
                    for child in children:
                        visit(child, f"{record}/{child.name}", 2)
        if records is not None:
            return out
        with os.scandir(root) as entries:
            for entry in entries:
                side = partition.side_of_entry(entry.name)
                if side is None:
                    without_side("entry", entry.name)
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
                 rooms_made: Mapping[str, RoomsMade], left_out: Set[str]) -> Callable[[str], bool]:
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
        if folder in _PLACE_FOLDERS and record in rooms_made and rooms_made[record].owns(path.split("/")[-1]):
            return False
        return path not in (_CONFIG, _WORLD_SETUP) and (folder not in records or record in records[folder])

    return chosen


def read_small_file(root: Path, path: str, look: Look) -> bytes:
    """A small file as it looked; Moved when it does not look like that any more."""
    try:
        data = (root / path).read_bytes()
        if look_of(os.lstat(root / path)) == look:
            return data
    except FileNotFoundError:
        pass
    raise Moved(f"{path} changed while it was read")


def _is_settled(look: Look) -> bool:
    """Whether another change of this file would show in its stat."""
    return time.time_ns() - max(look[1:3]) > _FRESH_NS


class Records:
    """What leaves of the JSON records of characters, for a check that comes back every minute: size and hash, None for one that stays. Good as long as the
    file looks the same and the characters of the world have the same names, on which it depends too. In memory only, and only of the files the last
    round saw. The bytes are not kept: who stores an export reads without it."""

    def __init__(self) -> None:
        self.names: AbstractSet[str] = frozenset()
        self.known: Dict[str, Tuple[Look, Optional[Dict[str, Any]]]] = {}
        self._seen: Dict[str, Tuple[Look, Optional[Dict[str, Any]]]] = {}

    def begin(self, names: AbstractSet[str]) -> None:
        """A round among these names."""
        if names != self.names:
            self.names, self.known = frozenset(names), {}
        self._seen = {}

    def has(self, path: str, look: Look) -> bool:
        if path in self.known and self.known[path][0] == look:
            self._seen[path] = self.known[path]
            return True
        return False

    def learn(self, path: str, look: Look, info: Optional[Dict[str, Any]]) -> None:
        if _is_settled(look):
            self.known[path] = self._seen[path] = (look, info)

    def end(self) -> None:
        self.known = self._seen


class HashCache:
    """The hash cache of ``hashes.json``: a file is read again only when its stat changed. JSON files are not in it: what
    leaves of one depends on more than its own bytes, so they are read every time, but for the ``records`` of characters when
    there are some."""
    KEYS = ("size", "mtime_ns", "ctime_ns")

    def __init__(self, root: Path, path: Optional[Path] = None, records: Optional[Records] = None):
        self.root, self.path, self.records = root, path or root / EXPORT_DIR / "hashes.json", records
        try:
            known = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        self.known: Dict[str, Dict[str, Any]] = known if isinstance(known, dict) else {}
        self.learned = False    # holds a hash the file does not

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
        if _is_settled(look):
            self.known[path] = {**dict(zip(self.KEYS, look)), "sha256": digest.hexdigest()}
            self.learned = True
        return digest.hexdigest()

    def save(self, files: Iterable[str]) -> None:
        """Best effort: whoever read the world has what it asked for, and without the cache the files are read once more."""
        try:
            self.path.parent.mkdir(exist_ok=True)
            write_json(self.path, {p: self.known[p] for p in files if p in self.known})
        except OSError as e:
            logger.debug("%s could not be saved: %s", self.path, e)


class ReadFile(NamedTuple):
    """A file of the build state. ``leaves`` are the bytes of a JSON file as they may leave, None for any other file;
    ``rewritten``: they are not the bytes that lie in the world; ``shown``: the characters whose media it points to."""
    path: str
    info: Dict[str, Any]
    leaves: Optional[bytes] = None
    rewritten: bool = False
    shown: AbstractSet[str] = frozenset()


def read_files(root: Path, seen: Mapping[str, Look], chosen: Callable[[str], bool], hashes: HashCache,
               stays: Callable[[str], bool], mentions: Callable[[str], List[str]],
               rooms_made: Mapping[str, RoomsMade]) -> Iterator[ReadFile]:
    """The chosen ones of the files :func:`_scan` saw, in path order; ``stays`` and ``mentions`` as in build_files.cleaned."""
    for path in sorted(seen):
        if not chosen(path):
            continue
        if not path.endswith(".json"):
            yield ReadFile(path, {"size": seen[path][0], "sha256": hashes.of(path, seen[path])})
            continue
        data = read_small_file(root, path, seen[path])
        leaves, shown = cleaned(path, data, stays, mentions, rooms_made)
        yield ReadFile(path, {"size": len(leaves), "sha256": hashlib.sha256(leaves).hexdigest()}, leaves, leaves != data, shown)


def _held_still(root: Path, before: Mapping[str, Look], choice: Callable[[Iterable[str]], Callable[[str], bool]]) -> None:
    """Moved when a file of the build state does not look like ``before`` any more."""
    _same_still(before, _scan(root), choice)


def _same_still(before: Mapping[str, Look], after: Mapping[str, Look], choice: Callable[[Iterable[str]], Callable[[str], bool]]) -> None:
    # a folder that appeared meanwhile may belong to a record that was read: choose again, with what both looks saw
    chosen = choice({**before, **after})
    compared = lambda look: {p: v for p, v in look.items() if chosen(p) or p in (_CONFIG, _WORLD_SETUP)}  # noqa: E731
    if compared(before) != compared(after):
        raise Moved("files changed while they were read")


# --- the state ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Built:
    """The records of a world without what play made. Nothing is decided about characters yet."""
    tables: Dict[str, List[Row]]
    settings: Dict[str, str]
    made: play_origin.PlayMade
    rooms_made: Dict[str, RoomsMade]


def read_built(conn: sqlite3.Connection, root: Path) -> Built:
    """What ``conn`` sees; the caller holds the transaction that makes it one moment."""
    tables, settings = read_rows(conn), read_settings(conn)
    made = play_origin.collect(conn)
    rooms_made = _rooms_made(root, made)
    _drop_play(tables, made, rooms_made)
    return Built(tables, settings, made, rooms_made)


def read_without_characters(conn: sqlite3.Connection, root: Path,
                            hashes: HashCache) -> Tuple[Built, Dict[str, Any], Dict[str, Any], List[ReadFile]]:
    """One round over a world whose characters do not matter, as a variant looks at itself: the records, the world config, the
    world setup, the files. Inside the caller's transaction, else in a read snapshot of its own. Raises Moved like
    :func:`collect_round`."""
    before = _scan(root)
    snapshot = not conn.in_transaction
    if snapshot:
        conn.execute("BEGIN")
    try:
        built = read_built(conn, root)
    finally:
        if snapshot:
            conn.rollback()

    def choice(seen: Iterable[str]) -> Callable[[str], bool]:
        return _file_choice(seen, built.tables, built.made.props, built.rooms_made, set(built.made.items))

    files = list(read_files(root, before, choice(before), hashes, lambda name: False, lambda text: [], built.rooms_made))
    config, setup = _world_config(root), _read_object(root / _WORLD_SETUP)
    _held_still(root, before, choice)
    return built, config, setup, files


class Part(NamedTuple):
    """One record of a world with all that lies in it: ``columns`` says in which column of which tables its id stands, ``folders`` which build folders have
    a folder of that name; ``place``: it is a place; ``settings``: it is one of the stored settings."""
    ident: str
    columns: Mapping[str, str]
    folders: Sequence[str]
    place: bool = False
    settings: bool = False


_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _props_named(root: Path, tables: Mapping[str, List[Row]]) -> Set[str]:
    """The props of the library whose id stands in one of these rows, as a value or in a JSON text."""
    said = {text for rows in tables.values() for row in rows for value in row.values() if isinstance(value, str) for text in (value, *_STRING.findall(value))}
    try:
        return said & set(os.listdir(root / "props"))
    except FileNotFoundError:
        return set()


def read_part(conn: sqlite3.Connection, root: Path, hashes: HashCache, part: Part) -> Tuple[Built, Dict[str, Any], Dict[str, Any], List[ReadFile]]:
    """:func:`read_without_characters` for one record. Of everything else only the sidecars of the props it shows are read, without which a position in the list
    of their variants says nothing; no other folder is looked into."""
    from app.core.props import SIDECAR_NAME
    own = [f"{folder}/{part.ident}" for folder in part.folders]
    before = _scan(root, own)
    snapshot = not conn.in_transaction
    if snapshot:
        conn.execute("BEGIN")
    try:
        tables = {table: _rows_of(conn, table, part.columns[table], part.ident) if table in part.columns else [] for table in partition.build_tables()}
        shown = _props_named(root, tables)
        settings = read_settings(conn) if part.settings else {}
        made = play_origin.collect(conn, place=part.ident if part.place else "", props=shown | ({part.ident} if "props" in part.folders else set()))
    finally:
        if snapshot:
            conn.rollback()
    rooms_made = _rooms_made(root, made)
    _drop_play(tables, made, rooms_made)
    built = Built(tables, settings, made, rooms_made)

    def sidecars() -> Dict[str, Look]:
        out = {}
        for path in (f"props/{prop}/{SIDECAR_NAME}" for prop in shown):
            try:
                info = os.lstat(root / path)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if stat.S_ISREG(info.st_mode):
                out[path] = look_of(info)
        return out

    def choice(seen: Iterable[str]) -> Callable[[str], bool]:
        return _file_choice(seen, tables, made.props, rooms_made, set(made.items))

    seen = {**sidecars(), **before}
    files = list(read_files(root, seen, choice(seen), hashes, lambda name: False, lambda text: [], rooms_made))
    config, setup = _world_config(root), _read_object(root / _WORLD_SETUP)
    _same_still(seen, {**sidecars(), **_scan(root, own)}, choice)
    return built, config, setup, files


def without_secrets(value: Any) -> Any:
    from app.core.config import SENSITIVE_FIELDS
    if isinstance(value, dict):
        return {k: without_secrets(v) for k, v in value.items() if k not in SENSITIVE_FIELDS}
    return [without_secrets(v) for v in value] if isinstance(value, list) else value


def _world_config(root: Path) -> Dict[str, Any]:
    """The world layer as stored: no defaults, nothing of the server's settings, no secret."""
    from app.core.config_scope import split_by_scope
    return without_secrets(split_by_scope(_read_object(root / _CONFIG))[1])


def _comparable(table: str, row: Row) -> Row:
    """The row without what changes without the build changing: partition.IGNORED_FIELDS, and how many pieces of an item
    lie where in a room (an entry that comes or goes does count)."""
    ignored = partition.IGNORED_FIELDS.get(table, frozenset())
    out = {k: v for k, v in row.items() if k not in ignored}
    meta = as_object(row.get("meta")) if ignored and "meta" in row else None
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
    people = [{k: v for k, v in c.items() if k != partition.ONCE} for c in fields["characters"]]
    text = _dump({**fields, "tables": tables, "characters": people, "character_files": _followed(fields["character_files"]),
                  "format": FORMAT, "engine": engine_stamp()})
    return hashlib.sha256(text.encode()).hexdigest()


def collect_round(root: Path, hashes: HashCache) -> BuildState:
    """One round; raises Moved when a file changed between the first look and the last hash."""
    from app.core import build_characters
    from app.core.db import get_connection
    conn = get_connection()
    if conn.in_transaction:
        raise RuntimeError("a build export cannot be read inside a write transaction")
    before = _scan(root)
    # only the folders of accepted characters are looked at, so who that is comes first
    seen = {c["name"]: build_characters.look(root, c["name"]) for c in _characters(conn)[0] if not c["refusal"]}
    conn.execute("BEGIN")       # deferred: a read snapshot, writers go on
    try:
        built, markers = read_built(conn, root), _read_markers(conn)
        tables, settings, made, rooms_made = built.tables, built.settings, built.made, built.rooms_made
        characters, passing = _characters(conn)
        bound = _bound_items(conn, tables)
        adults = {c["name"] for c in characters if not c["refusal"]}
        people = build_characters.read(conn, adults)
    finally:
        conn.rollback()
    if not adults <= set(seen):
        raise Moved("a character was accepted while the world was read")
    left_out = {item_id for item_id, names in bound.items() if not names & adults} | made.items
    tables["items"] = [row for row in tables["items"] if row["id"] not in left_out]
    staying = {c["name"] for c in characters if c["refusal"]} | passing
    held_rules, held_quests, dropped, dropped_rules = release_names(tables, adults, staying)

    def choice(seen: Iterable[str]) -> Callable[[str], bool]:
        return _file_choice(seen, tables, made.props, rooms_made, left_out)

    from app.models.inventory import is_shared_item
    behind, known = {folded(n.strip()) for n in staying}, {folded(n.strip()): n for n in adults}
    mentions = name_finder(adults, staying, letter=r"[^\W_]")      # a file name goes on with an underscore
    files: Dict[str, Dict[str, Any]] = {}
    rewritten: Dict[str, bytes] = {}
    held_props: Dict[str, Set[str]] = {}
    pictures: Dict[str, Set[str]] = {}
    for file in read_files(root, before, choice(before), hashes, lambda name: folded(name.strip()) in behind, mentions, rooms_made):
        files[file.path] = file.info
        if file.rewritten:
            rewritten[file.path] = file.leaves
        folder, record = _record_of(file.path)
        if folder == "props" and (names := {known[folded(n)] for n in file.shown if folded(n) in known}):
            held_props.setdefault(record, set()).update(names)
            for name, picture in pictures_in(file.leaves):
                if folded(name) in known:
                    pictures.setdefault(known[folded(name)], set()).add(picture)
    exported = {row["id"] for row in tables["items"]} | {i for f, i in map(_record_of, files) if f in _ITEM_FOLDERS}

    def leaves(item_id: str) -> bool:
        return item_id in exported or item_id not in left_out and is_shared_item(item_id)

    entries = {name: build_characters.entry(root, person, seen[name], leaves, made.rooms) for name, person in people.items()}
    theirs = build_characters.read_files(root, people, seen, pictures, [*(c["name"] for c in characters), *passing], hashes)
    fields = {
        "tables": tables, "config": _world_config(root), "world_setup": _read_object(root / _WORLD_SETUP),
        "walk_bounds": settings.pop(_WALK_BOUNDS, None), "settings": settings, "files": files,
        "characters": [entries.get(c["name"], c) for c in characters], "character_files": theirs.files,
        "held_items": {i: sorted(names & adults) for i, names in sorted(bound.items()) if i in exported},
        "held_rules": held_rules, "held_quests": held_quests,
        "held_props": {i: sorted(names) for i, names in held_props.items()}, "dropped_conditions": dropped,
        "dropped_rules": dropped_rules,
    }
    _held_still(root, before, choice)
    for name, person in people.items():
        shown = pictures.get(name, frozenset())
        if build_characters.compared(person, seen[name], shown) != build_characters.compared(person, build_characters.look(root, name), shown):
            raise Moved(f"files of {name} changed while they were read")
    return BuildState(**fields, markers=markers, signature=_signature(fields), sources={**files, **theirs.sources},
                      rewritten={**rewritten, **theirs.rewritten})


def until_stable(attempt: Callable[[], Any]) -> Any:
    for number in range(1, ROUNDS + 1):
        try:
            return attempt()
        except Moved as e:
            reason = str(e)
            logger.debug("Build export: round %d of %d starts over: %s", number, ROUNDS, reason)
    raise ExportUnstable("The world kept changing while it was read ({reason}). Try again when it has settled.", reason=reason)


def collect_state() -> BuildState:
    """The build state of the active world now; writes nothing. ExportUnstable when the world does not hold still."""
    root = get_storage_dir()
    hashes = HashCache(root)
    return until_stable(lambda: collect_round(root, hashes))
