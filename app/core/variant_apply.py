"""What a sync writes, how it gets into place, and what a restart finishes.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4, steps 4 to 6. core.variant_sync decides and holds the locks.

A sync is ONE transaction in the middle of two steps with files:

    staging     every new file lies complete and checked in .variant/staging/<id>/<path>     nothing of the world has changed
    committed   rows, base state, journal and the list of files are in the database          the sync counts
    done        every file of that list is renamed into place, what it replaced lies in .variant/undo/<id>/<path>

So a crash leaves a staging folder to throw away, or renames to carry on with (:func:`place_files` may run as often as it takes).
:func:`recover` does either before a server reads the world. It needs the database and the files: no config, no models, no clock.
That is why it does not touch the freeze flag, which stops the game clock as well: a row of ``variant_syncs`` whose ``was_frozen`` is set
OWES the world this state, and variant_freeze.settle_freeze() pays.

A file is replaced or removed only while it is what the plan saw. Otherwise it stays (``kept``) and the base state of what it belongs to
is set back, so that the next comparison sees the difference again. The same goes for a path that leads out of the build folders, by its text
or through a link (core.variant_paths). A new file that is lost before it got into place is no such case: the sync is never done then.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple, Union

from app.core.build_names import Refusal
from app.core.build_state import CHUNK, Moved, HashCache, sync_dir, write_json
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso
from app.core.variant import WORK_DIR
from app.core.variant_paths import CHARACTERS, checked, is_safe, make_way, remove_tree, up_to, way_is_open
from app.core.world_partition import CHARACTER_FILE_GROUPS
from app.core.variant_units import IN_A_PLACE, PARENTS, RECORDS, Unit, Units, lies_in, object_id, parts_of

logger = get_logger("variant_apply")

STAGING, UNDO, BACKUPS = "staging", "undo", "backups"
DB_NAME = "world.db"
CONFIG, WORLD_SETUP = "config.json", "world_setup.json"
#: How many copies of the database stay.
KEEP_BACKUPS = 3
#: What lies beside a GLB and is valid only for the file with the name, size and mtime it names as its source.
_OF_ONE_GLB = (".surface.json", ".water.json")
#: Kind of the rows of variant_base that are no units: what the base said about the files made for a character (core.variant_characters).
OF_A_FIGURE = "play.figure"
_LOOK_FOLDERS = CHARACTER_FILE_GROUPS["look"]
_KEYS = {**{table: record.keys for table, record in RECORDS.items()}, "rooms": ("location_id", "id")}

Row = Dict[str, Any]


class FileOp(NamedTuple):
    """One file of a sync. ``sha256`` is what shall lie there, "" for nothing; ``before`` what lies there now, "" for nothing.
    A ``document`` is written as JSON, a text as it is, and its hash is known when it is staged."""
    path: str
    sha256: str
    before: str
    document: Any = None


class StagedMissing(OSError):
    """New files of a committed sync are gone: neither in the staging folder nor in the world."""


class Damaged(ValueError):
    """A file that is there does not have the content its name promises."""


class Swept(Exception):
    """A blob is not there any more: the base has a newer export."""


class NoSpace(Refusal):
    """The disk does not hold what a sync would copy."""


# --- what differs ------------------------------------------------------------------------------------------------------

def _meaning(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A row with its JSON texts read: the order of keys in them is no difference."""
    out = dict(row)
    for name, value in row.items():
        if isinstance(value, str) and value[:1] in "{[":
            try:
                out[name] = json.loads(value)
            except ValueError:
                pass
    return out


def row_changes(old: Mapping[str, List[Row]], new: Mapping[str, List[Row]]) -> Dict[str, Tuple[List[Row], List[Tuple]]]:
    """Table -> (rows to write, keys of rows to delete)."""
    out: Dict[str, Tuple[List[Row], List[Tuple]]] = {}
    for table, keys in _KEYS.items():
        def by_key(rows: Iterable[Row]) -> Dict[Tuple, Row]:
            return {tuple(row[key] for key in keys): row for row in rows}      # noqa: B023 — called right here
        before, after = by_key(old.get(table) or ()), by_key(new.get(table) or ())
        written = [row for key, row in after.items() if key not in before or _meaning(row) != _meaning(before[key])]
        deleted = [key for key in before if key not in after]
        if written or deleted:
            out[table] = (written, deleted)
    return out


def patched(raw: Mapping[str, Any], old: Any, new: Any) -> Dict[str, Any]:
    """``raw`` with what differs between ``old`` and ``new``. Keys neither of them knows stay: secrets, settings of the server."""
    out = dict(raw)
    old, new = old if isinstance(old, dict) else {}, new if isinstance(new, dict) else {}
    for key in (*old, *(k for k in new if k not in old)):
        if key in new and key in old and new[key] == old[key]:
            continue
        inner = out.get(key) if isinstance(out.get(key), dict) else {}
        if isinstance(new.get(key), dict) and (key not in old or isinstance(old[key], dict)):
            out[key] = patched(inner, old.get(key), new[key])
        elif key in new:
            out[key] = new[key]
        elif isinstance(old[key], dict) and (left := patched(inner, old[key], {})):
            out[key] = left
        else:
            out.pop(key, None)
    return out


def file_changes(old: Any, new: Any, on_disk: Mapping[str, str]) -> List[FileOp]:
    """The files that differ between two joined states (variant_units.Joined). ``on_disk``: the hash of what lies there now."""
    ops = [FileOp(path, "", on_disk.get(path, ""), document) for path, document in new.documents.items()
           if path not in old.documents or old.documents[path] != document]
    ops += [FileOp(path, info["sha256"], on_disk.get(path, "")) for path, info in new.files.items()
            if (old.files.get(path) or {}).get("sha256") != info["sha256"]]
    ops += [FileOp(path, "", on_disk[path]) for path in {*old.files, *old.documents}
            if path not in new.files and path not in new.documents and path in on_disk]
    return sorted(ops, key=lambda op: op.path)


# --- rows --------------------------------------------------------------------------------------------------------------

def write_rows(conn: sqlite3.Connection, changes: Mapping[str, Tuple[List[Row], List[Tuple]]]) -> None:
    """Inside the caller's transaction. Only the columns a row names are written, and every row gets a new ``updated_at``."""
    now = utc_now_iso("microseconds")
    tables = [table for table in ("locations", "rooms", *_KEYS) if table in changes]
    tables = list(dict.fromkeys(tables))        # a place before its rooms
    for table in reversed(tables):
        where = " AND ".join(f'"{key}"=?' for key in _KEYS[table])
        conn.executemany(f'DELETE FROM "{table}" WHERE {where}', changes[table][1])
    for table in tables:
        columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
        keys = ", ".join(f'"{key}"' for key in _KEYS[table])
        for row in changes[table][0]:
            values = {name: value for name, value in row.items() if name in columns}
            if "updated_at" in columns:
                values["updated_at"] = now
            if "created_at" in columns and not values.get("created_at"):
                values["created_at"] = now
            names = list(values)
            rest = [name for name in names if name not in _KEYS[table]]
            conn.execute(
                f'INSERT INTO "{table}" ({", ".join(f'"{n}"' for n in names)}) VALUES ({", ".join("?" * len(names))}) '
                f'ON CONFLICT({keys}) DO ' + (f'UPDATE SET {", ".join(f'"{n}"=excluded."{n}"' for n in rest)}' if rest else "NOTHING"),
                [values[name] for name in names])


def write_settings(conn: sqlite3.Connection, old: Mapping[str, Optional[str]], new: Mapping[str, Optional[str]]) -> None:
    for key in {*old, *new}:
        if new.get(key) is None:
            if old.get(key) is not None:
                conn.execute("DELETE FROM world_kv WHERE key=?", (key,))
        elif new[key] != old.get(key):
            conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, new[key]))


# --- the base state ----------------------------------------------------------------------------------------------------

def _text(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, ensure_ascii=False)


def read_base(conn: sqlite3.Connection) -> Units:
    """B: what the base said at the last sync."""
    return {(kind, ident, field): json.loads(value) for kind, ident, field, value in
            conn.execute("SELECT kind, object_id, field, value FROM variant_base WHERE kind<>?", (OF_A_FIGURE,)).fetchall()}


def read_base_of(conn: sqlite3.Connection, kind: str, ident: str) -> Units:
    """B of one object that stands alone, with all that lies in it."""
    inside = object_id(ident, "")       # ends with "/", which "0" follows
    kinds = [kind, *PARENTS]
    return {(k, i, field): json.loads(value) for k, i, field, value in conn.execute(
        f"SELECT kind, object_id, field, value FROM variant_base WHERE kind IN ({','.join('?' * len(kinds))}) AND (object_id=? OR object_id>=? AND object_id<?)",
        (*kinds, ident, inside, inside[:-1] + "0")).fetchall() if lies_in((k, i), (kind, ident))}


def write_base(conn: sqlite3.Connection, units: Mapping[Unit, Any]) -> None:
    """None forgets a unit."""
    conn.executemany("DELETE FROM variant_base WHERE kind=? AND object_id=? AND field=?", [u for u, v in units.items() if v is None])
    conn.executemany("INSERT INTO variant_base (kind, object_id, field, value) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(kind, object_id, field) DO UPDATE SET value=excluded.value",
                     [(*u, _text(v)) for u, v in units.items() if v is not None])


# --- the staging folder ------------------------------------------------------------------------------------------------

def sha_of(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def copy_checked(source: Path, target: Path, sha256: str) -> None:
    """A real copy, on the disk, with the content its name promises. Damaged otherwise."""
    digest = hashlib.sha256()
    with open(source, "rb") as reader, open(target, "wb") as writer:
        while chunk := reader.read(CHUNK):
            digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    if digest.hexdigest() != sha256:
        raise Damaged(f"{source} is damaged")


def write_document(path: Path, document: Any) -> None:
    """A JSON file, or a text as it is; on the disk."""
    if not isinstance(document, str):
        write_json(path, document)
        return
    with open(path, "wb") as f:
        f.write(document.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    sync_dir(path.parent)


def check_space(root: Path, ops: Iterable[FileOp], find: Callable[[str], Optional[Path]]) -> None:
    """NoSpace when the disk cannot hold the copy of the database and of every new file. Asked before anything is written."""
    needed = (root / DB_NAME).stat().st_size
    for op in ops:
        try:
            source = find(op.sha256) if op.sha256 else None
            needed += source.stat().st_size if source else 0
        except FileNotFoundError:
            pass        # swept: staging says so
    free = shutil.disk_usage(root).free
    if needed > free:
        raise NoSpace("The disk has no room for this sync: it needs {needed} MB, {free} MB are free.", needed=needed // 1_000_000 + 1, free=free // 1_000_000)


class Staging:
    """The folder with the new files of one sync. ``find(sha256)`` names a file with these bytes, or None."""

    def __init__(self, root: Path, sync_id: int, find: Callable[[str], Optional[Path]]):
        self.root, self.find = root, find
        self.place = f"{WORK_DIR}/{STAGING}/{sync_id}"
        self.folder = root / self.place
        self.ready: Dict[str, Tuple[FileOp, str]] = {}      # path -> what was asked for, and the hash of what lies there

    def stage(self, ops: List[FileOp]) -> Dict[str, str]:
        """Bring the folder to exactly these files; path -> hash. What is there already is not copied again. ValueError for a path that
        is none of a build file."""
        wanted = {checked(op.path): op for op in ops if op.sha256 or op.document is not None}
        make_way(self.root, f"{self.place}/x")
        for path in [p for p, (op, _) in self.ready.items() if p not in wanted or wanted[p][:2] != op[:2] or wanted[p].document != op.document]:
            (self.folder / path).unlink()
            del self.ready[path]
        folders: Set[Path] = {self.folder}
        for path, op in wanted.items():
            if path in self.ready:
                continue
            target = make_way(self.root, f"{self.place}/{path}")
            folders.add(target.parent)
            if op.document is not None:
                write_document(target, op.document)
                self.ready[path] = (op, sha_of(target))
                continue
            source = self.find(op.sha256)
            if source is None:
                raise Swept(op.sha256)
            try:
                copy_checked(source, target, op.sha256)
            except FileNotFoundError as e:
                raise Swept(op.sha256) from e
            shutil.copystat(source, target)
            self.ready[path] = (op, op.sha256)
        self._match_sources({op.path for op in ops if op.path not in wanted})
        for folder in up_to(self.root, folders):
            sync_dir(folder)
        return {path: sha for path, (_, sha) in self.ready.items()}

    def _match_sources(self, going: Set[str]) -> None:
        """A walking or water surface counts only for the GLB with the name, size and time it names: give the copy that time, and
        the surface the name and time of a GLB that lies there already."""
        models = {path if path.endswith(".glb") else path[:path.rindex(".glb") + 4] for path in self.ready
                  if path.endswith((".glb", *(".glb" + suffix for suffix in _OF_ONE_GLB)))}
        for model in models:
            staged = model in self.ready
            glb = (self.folder if staged else self.root) / model
            if not glb.is_file():
                continue
            beside = [model + suffix for suffix in _OF_ONE_GLB]
            lying = [p for p in beside if p not in self.ready and p not in going and (self.root / p).is_file()]
            coming = [p for p in beside if p in self.ready]
            stamped = False
            for path in [*lying, *coming]:
                file = (self.folder if path in self.ready else self.root) / path
                try:
                    document = json.loads(file.read_text(encoding="utf-8"))
                    source = document["source"]
                    size, mtime = source["size"], int(source["mtime"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if size != glb.stat().st_size:
                    continue        # made for another file: it was not valid where it comes from
                if staged and not stamped:
                    os.utime(glb, (mtime, mtime))
                    stamped = True
                now = {"name": glb.name, "size": size, "mtime": int(glb.stat().st_mtime)}
                if path in self.ready and any(source.get(key) != value for key, value in now.items()):
                    write_json(file, {**document, "source": {**source, **now}})
                    self.ready[path] = (self.ready[path][0], sha_of(file))

    def drop(self) -> None:
        remove_tree(self.root, self.place)


# --- the journal -------------------------------------------------------------------------------------------------------

def write_journal(conn: sqlite3.Connection, sync_id: int, rows: Iterable[Tuple[Unit, Any, Any, Any]], ops: List[FileOp],
                  staged: Mapping[str, str]) -> None:
    """``rows``: (unit, before, after, base_before)."""
    conn.executemany("INSERT INTO variant_undo (sync_id, kind, object_id, field, before, after, base_before) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(sync_id, *unit, *map(_text, values)) for unit, *values in rows])
    conn.executemany("INSERT INTO variant_files (sync_id, path, sha256, before_sha256, state) VALUES (?, ?, ?, ?, 'staged')",
                     [(sync_id, op.path, staged.get(op.path, ""), op.before) for op in ops])


class Journal(NamedTuple):
    before: Units
    after: Units
    base_before: Units
    units: List[Unit]


def read_journal(conn: sqlite3.Connection, sync_id: int) -> Journal:
    before, after, base, units = {}, {}, {}, []
    for kind, ident, field, *values in conn.execute(
            "SELECT kind, object_id, field, before, after, base_before FROM variant_undo WHERE sync_id=? ORDER BY rowid", (sync_id,)).fetchall():
        unit = (kind, ident, field)
        units.append(unit)
        for side, text in zip((before, after, base), values):
            if text is not None:
                side[unit] = json.loads(text)
    return Journal(before, after, base, units)


def _belongs(path: str, kind: str, ident: str, field: str) -> bool:
    """Whether a file is one of this object or of what it lies in; coarse on purpose (:func:`place_files`). Of a character only the field it is part of:
    the others were taken over, and an age that nobody knows of any more would be anybody's."""
    folder, _, rest = path.partition("/")
    owner = rest.split("/")[0]
    if folder == CHARACTERS:
        below = rest.split("/")[1:]
        if below[0] == "soul":
            return (kind, ident, field) == ("character", owner, f"soul.{below[-1].removesuffix('.md')}")
        return ident == owner and (kind == OF_A_FIGURE or (kind, field) == ("character", "#look") and below[0] in _LOOK_FOLDERS)
    if folder == "props":
        return kind in ("prop", "prop_variant") and parts_of(kind, ident)[0] == owner
    if folder in ("locations", "world_gallery"):
        return kind in IN_A_PLACE and parts_of(kind, ident)[0] == owner
    if folder in ("items", "footwear", "jewellery"):
        return (kind, ident) == ("item", owner)
    if folder in ("door_models", "ui"):
        return (kind, ident) == (("door_model", owner) if folder == "door_models" else ("ui_file", rest.split(".")[0]))
    return kind == {CONFIG: "config", WORLD_SETUP: "world_setup"}.get(path) or (kind, ident) == ("file", path)


# --- into place --------------------------------------------------------------------------------------------------------

def place_files(conn: sqlite3.Connection, root: Path, sync_id: int) -> List[str]:
    """Rename the staged files of a committed sync into place; the paths that stay as they are, because they are not what the plan
    saw or do not lie in a build folder. Carries on where an earlier call stopped. The caller holds no transaction. An OSError leaves the
    rest for the next call; StagedMissing comes after everything else is in place."""
    staging, undo = (f"{WORK_DIR}/{name}/{sync_id}" for name in (STAGING, UNDO))
    hashes = HashCache(root, root / WORK_DIR / "hashes.json")

    def lies(path: str) -> str:
        """The hash of what lies in the world, "" for nothing; no hash for a link or a folder."""
        try:
            info = os.lstat(root / path)
            if not stat.S_ISREG(info.st_mode):
                return "no file"
            return hashes.of(path, (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))
        except (FileNotFoundError, NotADirectoryError, Moved):
            return ""

    def move(source: str, target: str) -> None:
        there = make_way(root, target)
        os.replace(root / source, there)
        folders.update(((root / source).parent, there.parent))

    folders: Set[Path] = set()
    done: List[str] = []
    kept: List[str] = []
    missing: List[str] = []
    removed: List[Path] = []
    rows = conn.execute("SELECT path, sha256, before_sha256 FROM variant_files WHERE sync_id=? AND state='staged' ORDER BY rowid",
                        (sync_id,)).fetchall()
    nobody = _without_a_character(conn, [row[0] for row in rows])
    for path, sha256, before in rows:
        if path in nobody or not is_safe(path) or not all(way_is_open(root, way) for way in (path, f"{staging}/{path}", f"{undo}/{path}")):
            kept.append(path)
            continue
        now, saved = lies(path), (root / undo / path).is_file()
        if now == sha256:                   # there already; or gone, as it should be
            done.append(path)
            if not sha256:
                removed.append(root / path)
            continue
        if now != before and (now or not saved):            # nothing there is fine when its old file was moved and then the crash came
            kept.append(path)
            continue
        if sha256 and ((root / staging / path).is_symlink() or not (root / staging / path).is_file()):
            missing.append(path)
            continue
        if now:
            move(path, f"{undo}/{path}")
        if sha256:
            move(f"{staging}/{path}", path)
        else:
            removed.append(root / path)
        done.append(path)
    for folder in up_to(root, folders):
        sync_dir(folder)
    for path in removed:
        _remove_empty(path.parent, root)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("UPDATE variant_files SET state='done' WHERE sync_id=? AND path=?", [(sync_id, p) for p in done])
        conn.executemany("UPDATE variant_files SET state='kept' WHERE sync_id=? AND path=?", [(sync_id, p) for p in kept])
        if kept:
            journal = read_journal(conn, sync_id)
            write_base(conn, {unit: journal.base_before.get(unit) for unit in journal.units
                              if any(_belongs(path, *unit) for path in kept)})
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if kept:
        logger.warning("Sync %s: %d files changed meanwhile, lie behind a link or are of a character that is gone, and stay as they are: %s", sync_id, len(kept), ", ".join(kept[:5]))
    if missing:
        raise StagedMissing(f"{len(missing)} new files are lost: {', '.join(missing[:5])}")
    remove_tree(root, staging)
    return kept_files(conn, sync_id)


def _without_a_character(conn: sqlite3.Connection, paths: Iterable[str]) -> Set[str]:
    """Those of these files that are of a character of the base which is not here any more; one of this world may have its name by now."""
    people = {path: path.split("/")[1] for path in paths if path.startswith(f"{CHARACTERS}/")}
    if not people:
        return set()
    here = {name for name, in conn.execute("SELECT c.name FROM characters c JOIN variant_characters v ON v.name = c.name WHERE v.arrived").fetchall()}
    return {path for path, name in people.items() if name not in here}


def lost_files(conn: sqlite3.Connection, root: Path, sync_id: int) -> List[Tuple[str, str]]:
    """(path, hash) of the new files of a committed sync that are neither staged nor in place, and that nothing else keeps from it."""
    staging = f"{WORK_DIR}/{STAGING}/{sync_id}"
    out = []
    rows = conn.execute("SELECT path, sha256 FROM variant_files WHERE sync_id=? AND state='staged' AND sha256<>'' ORDER BY rowid", (sync_id,)).fetchall()
    nobody = _without_a_character(conn, [row[0] for row in rows])
    for path, sha256 in rows:
        if path not in nobody and is_safe(path) and way_is_open(root, path) and way_is_open(root, f"{staging}/{path}") and not _is_file(root / staging / path) \
                and not (_is_file(root / path) and sha_of(root / path) == sha256):
            out.append((path, sha256))
    return out


def _is_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def stage_again(conn: sqlite3.Connection, root: Path, sync_id: int, find: Callable[[str, str], Iterable[Path]],
                documents: Callable[[], Mapping[str, Any]]) -> List[str]:
    """Bring lost files back into the staging folder of a committed sync: ``find(path, hash)`` names files that may have these bytes,
    ``documents()`` what the JSON files and texts say that the sync wrote itself. Only what has the hash the sync noted is taken. A walking or
    water surface that is gone for good is given up, for it is baked again on demand. Says which files stay lost."""
    place = f"{WORK_DIR}/{STAGING}/{sync_id}"
    made: Optional[Mapping[str, Any]] = None
    gone: List[str] = []
    again: Dict[str, str] = {}
    folders: Set[Path] = set()
    for path, sha256 in lost_files(conn, root, sync_id):
        target = make_way(root, f"{place}/{path}")
        partial = target.with_name(f".{target.name}.partial")
        try:
            for source in find(path, sha256):
                try:
                    copy_checked(source, partial, sha256)
                    shutil.copystat(source, partial)
                    break
                except (FileNotFoundError, ValueError):     # swept, or damaged
                    continue
            else:
                if path.endswith((".json", ".md")):
                    made = documents() if made is None else made
                if made is None or path not in made or (write_document(partial, made[path]), sha_of(partial))[1] != sha256:
                    gone.append(path)
                    continue
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
        again[path] = sha256
        folders.add(target.parent)
    if again:
        _give_time(root, place, again)
        for folder in up_to(root, folders):
            sync_dir(folder)
        logger.info("Sync %d: %d lost files are staged again", sync_id, len(again))
    given_up = [path for path in gone if path.endswith(tuple(".glb" + suffix for suffix in _OF_ONE_GLB))]
    if given_up:
        conn.executemany("UPDATE variant_files SET sha256='' WHERE sync_id=? AND path=?", [(sync_id, path) for path in given_up])
        conn.commit()
    return [path for path in gone if path not in given_up]


def _give_time(root: Path, place: str, again: Mapping[str, str]) -> None:
    """A GLB that was staged again gets the time the surfaces that came with it name (Staging._match_sources)."""
    for path in again:
        if not path.endswith(".glb"):
            continue
        glb = root / place / path
        for suffix in _OF_ONE_GLB:
            for folder in (root / place, root):
                try:
                    source = json.loads((folder / (path + suffix)).read_text(encoding="utf-8"))["source"]
                    if source["size"] == glb.stat().st_size:
                        os.utime(glb, (int(source["mtime"]),) * 2)
                        break
                except (OSError, ValueError, KeyError, TypeError):
                    continue


def kept_files(conn: sqlite3.Connection, sync_id: int) -> List[str]:
    """What stayed as it was, over all calls of :func:`place_files`."""
    return [path for path, in conn.execute("SELECT path FROM variant_files WHERE sync_id=? AND state='kept' ORDER BY rowid", (sync_id,)).fetchall()]


def _remove_empty(folder: Path, root: Path) -> None:
    """The folders a removed file leaves empty, but none of the build folders themselves."""
    while folder != root and folder.parent != root:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


# --- after a crash -----------------------------------------------------------------------------------------------------

def error_text(error: Union[str, BaseException]) -> str:
    """How ``variant_syncs`` keeps what went wrong: the English template and its values, so that a page can translate it."""
    said = (error.template, error.params) if isinstance(error, Refusal) else (
        (error, {}) if isinstance(error, str) else ("{error}", {"error": str(error) or type(error).__name__}))
    return json.dumps(said, ensure_ascii=False, default=str)


def drop_staged(conn: sqlite3.Connection, root: Path, error: str) -> int:
    """Forget every sync that never committed; how many there were."""
    count = conn.execute("UPDATE variant_syncs SET status='failed', error=?, finished_at=? WHERE status='staging'",
                         (error_text(error), utc_now_iso())).rowcount
    conn.commit()
    return count


def unfinished(conn: sqlite3.Connection) -> Optional[int]:
    """The sync that is committed and whose files are not all in place."""
    row = conn.execute("SELECT id FROM variant_syncs WHERE status='committed' ORDER BY id LIMIT 1").fetchone()
    return row[0] if row else None


def set_done(conn: sqlite3.Connection, sync_id: int) -> None:
    conn.execute("UPDATE variant_syncs SET status='done', error='', finished_at=? WHERE id=?", (utc_now_iso(), sync_id))
    conn.commit()


def recover(root: Path) -> str:
    """Before the server reads the world: "dropped" when a sync broke off before it counted, "finished" when its files were put into place
    now, else "nothing". Raises OSError when they cannot be (StagedMissing: never again by itself); the sync stays committed then. A
    sqlite3.Error is logged with the number of the sync and ends the start: that database cannot be trusted."""
    if not (root / WORK_DIR).is_dir() or not (root / DB_NAME).is_file():
        return "nothing"
    conn = sqlite3.connect(root / DB_NAME, timeout=30)
    open_sync: Optional[int] = None
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='variant_syncs'").fetchone():
            return "nothing"
        open_sync = unfinished(conn)
        if open_sync is not None:
            place_files(conn, root, open_sync)
            set_done(conn, open_sync)
            return "finished"
        dropped = drop_staged(conn, root, "The server stopped during this sync. Nothing of it was taken over.")
        remove_tree(root, f"{WORK_DIR}/{STAGING}")
        return "dropped" if dropped else "nothing"
    except sqlite3.Error as e:
        logger.error("%s broke off and could not be recovered, the database refuses: %s", "The last sync" if open_sync is None else f"Sync {open_sync}", e)
        raise
    finally:
        conn.close()


# --- copies ------------------------------------------------------------------------------------------------------------

def backup(root: Path, sync_id: int) -> Path:
    """A copy of the database as it was before the sync."""
    target = make_way(root, f"{WORK_DIR}/{BACKUPS}/world-{sync_id:06d}.db")
    folder = target.parent
    partial = target.with_name(target.name + ".partial")
    partial.unlink(missing_ok=True)
    source, copy = sqlite3.connect(root / DB_NAME, timeout=30), sqlite3.connect(partial)
    try:
        source.backup(copy)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        copy.close()
        source.close()
    os.replace(partial, target)
    for above in up_to(root, [folder]):
        sync_dir(above)
    return target


def sweep_backups(root: Path, sync_id: int, counts: bool) -> None:
    """The last copies stay. The one of a sync that came to nothing goes: it says no more than the world, and attempt after attempt would
    push out the ones somebody may need."""
    folder = root / WORK_DIR / BACKUPS
    if not way_is_open(root, f"{WORK_DIR}/{BACKUPS}/x"):
        return
    try:
        if not counts:
            (folder / f"world-{sync_id:06d}.db").unlink(missing_ok=True)
        for old in sorted(folder.glob("world-*.db"))[:-KEEP_BACKUPS]:
            old.unlink()
    except OSError as e:
        logger.warning("Old copies of the database could not be removed: %s", e)
