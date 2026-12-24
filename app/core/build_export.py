"""A world writes its build state as one self-contained folder that another world can read.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 2. Below the world's storage folder:

    build_export/world.json                {id, enabled} - written once, the id never changes
                 exports/<n>/manifest.json the records and the file list (:data:`FORMAT`)
                 blobs/<sha256>            every file once, a copy and never a link
                 current.json              {number, signature} - replaced last, names the valid export
                 hashes.json               a cache: path -> size, mtime_ns, ctime_ns, sha256

core.build_state decides what goes in and reads it consistently. A blob is hashed from the very bytes that were copied
and has to match that state, otherwise the export starts over. A process that dies on the way leaves the previous export
valid; the next export sweeps the leftovers.

Once the first export exists, the others follow by themselves (:func:`tick`): right after an accepted World Dev run
(:func:`request`), else when the build differs from the current export and looks the same one tick later.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

from app.core.build_names import RecordUnreadable, Refusal
from app.core.build_state import (CHUNK, EXPORT_DIR, FORMAT, BuildState, ExportUnstable, HashCache, Moved, Records,
                                  collect_round, collect_state, file_infos, sync_dir, until_stable, write_json)
from app.core.engine_stamp import engine_stamp
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.timeutils import utc_now_iso
from app.core.variant import is_variant

__all__ = ["EXPORT_DIR", "FORMAT", "KEEP", "BuildState", "ExportBusy", "ExportUnstable", "OlderFormat", "RecordUnreadable", "Refusal",
           "collect_state", "enabled", "engine_stamp", "read_current", "request", "tick", "write_export"]

logger = get_logger("build_export")

#: So many exports stay; a reader of an older one has that long to finish.
KEEP = 3


class OlderFormat(ValueError):
    """An older version of the program wrote this export: nothing is damaged, a new one is all it takes."""


class ExportBusy(Refusal):
    """Another export is being written, or a World Dev run is open."""


# --- writing -----------------------------------------------------------------------------------------------------------

_writer = threading.Lock()


def _copy_file(source: Path, target: Path) -> str:
    """Copy the bytes and return THEIR hash."""
    digest = hashlib.sha256()
    with open(source, "rb") as src, open(target, "wb") as dst:
        while chunk := src.read(CHUNK):
            digest.update(chunk)
            dst.write(chunk)
        dst.flush()
        os.fsync(dst.fileno())
    return digest.hexdigest()


def _write_bytes(data: bytes, target: Path) -> str:
    with open(target, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    return hashlib.sha256(data).hexdigest()


def _has_blob(blobs: Path, info: Mapping[str, Any]) -> bool:
    try:
        return (blobs / info["sha256"]).stat().st_size == info["size"]
    except FileNotFoundError:
        return False


def _store_blobs(root: Path, state: BuildState, hashes: HashCache) -> None:
    blobs = root / EXPORT_DIR / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    for path, info in state.sources.items():
        if _has_blob(blobs, info):
            continue
        tmp = blobs / f".{uuid.uuid4().hex}.tmp"
        try:
            data = state.rewritten.get(path)
            if (_copy_file(root / path, tmp) if data is None else _write_bytes(data, tmp)) != info["sha256"]:
                hashes.known.pop(path, None)
                raise Moved(f"{path} changed while it was copied")
            os.replace(tmp, blobs / info["sha256"])
        except FileNotFoundError as e:
            raise Moved(f"{path} went away") from e
        finally:
            tmp.unlink(missing_ok=True)
    sync_dir(blobs)


def _world_id(export: Path) -> str:
    path = export / "world.json"
    if not path.exists():
        write_json(path, {"id": uuid.uuid4().hex, "enabled": True})
    return json.loads(path.read_text(encoding="utf-8"))["id"]


def _export_numbers(export: Path) -> List[int]:
    folder = export / "exports"
    return sorted(int(p.name) for p in folder.iterdir() if re.fullmatch(r"[0-9]+", p.name)) if folder.is_dir() else []


def _sweep(export: Path, number: int, older: List[int]) -> None:
    """Remove what no kept export needs: older exports, ones that never became current, their blobs, aborted writes."""
    kept = {number, *older[-(KEEP - 1):]}
    for path in (export / "exports").iterdir():
        if path.name not in map(str, kept):
            shutil.rmtree(path)
    needed = {info["sha256"] for n in kept for info in file_infos(_manifest(export, n))}
    for path in (export / "blobs").iterdir():
        if path.name not in needed:
            path.unlink()


def _manifest(export: Path, number: int) -> Dict[str, Any]:
    return json.loads((export / "exports" / str(number) / "manifest.json").read_text(encoding="utf-8"))


def _pointer(export: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads((export / "current.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def current_number(world_dir: Path) -> int:
    """The number of the valid export of a world, 0 without one. Cheap: for a question asked every few seconds."""
    return int((_pointer(Path(world_dir) / EXPORT_DIR) or {}).get("number") or 0)


def _says_the_same(export: Path, pointer: Optional[Mapping[str, Any]], state: BuildState) -> bool:
    """Whether the current export holds this state and is whole, by signature: what the signature does not cover (the
    quantity of an item in a room, a stamp, a done-marker, the starting equipment of a character) makes no difference. Costs
    one stat per file."""
    return bool(pointer) and pointer["signature"] == state.signature and all(
        _has_blob(export / "blobs", info) for info in state.signed_files())


def _content(state: BuildState) -> Dict[str, Any]:
    """The part of a manifest that says what is built."""
    return {
        "format": FORMAT, "engine": engine_stamp(), "signature": state.signature, "tables": state.tables,
        "config": state.config, "world_setup": state.world_setup, "walk_bounds": state.walk_bounds,
        "settings": state.settings, "files": state.files, "characters": state.characters,
        "character_files": state.character_files, "held_items": state.held_items,
        "held_rules": state.held_rules, "held_quests": state.held_quests, "held_props": state.held_props,
        "dropped_conditions": state.dropped_conditions, "dropped_rules": state.dropped_rules, "markers": state.markers,
    }


def _says_it_all(export: Path, pointer: Optional[Mapping[str, Any]], state: BuildState) -> bool:
    """Whether the current export holds this state to the last field and is whole."""
    if not _says_the_same(export, pointer, state) or not all(_has_blob(export / "blobs", i) for i in state.sources.values()):
        return False
    try:
        manifest = _manifest(export, int(pointer["number"]))
    except (OSError, ValueError):
        return False        # damaged: write it again
    content = json.loads(json.dumps(_content(state)))
    return content == {key: manifest.get(key) for key in content}


def _publish(root: Path, state: BuildState, hashes: HashCache) -> int:
    export = root / EXPORT_DIR
    exports = export / "exports"
    exports.mkdir(exist_ok=True)
    pointer = _pointer(export)
    present = _export_numbers(export)
    number = max([0, *present]) + 1
    manifest = {**_content(state), "world_id": _world_id(export), "number": number, "created_at": utc_now_iso()}
    work = exports / f".{number}.tmp"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    write_json(work / "manifest.json", manifest)
    os.replace(work, exports / str(number))
    sync_dir(exports)
    write_json(export / "current.json", {"number": number, "signature": state.signature})
    hashes.save(state.sources)
    try:
        _sweep(export, number, [n for n in present if pointer and n <= pointer["number"]])
    except (OSError, ValueError) as e:      # the new export is valid, the next one tries again
        logger.warning("Build export %d: old exports could not be cleaned up: %s", number, e)
    return number


def _refuse_open_run() -> None:
    from app.core import world_dev_runs
    if world_dev_runs.open_run():
        raise ExportBusy("A World Dev run is open. Accept or discard it first.")


def _refuse_variant() -> None:
    if is_variant():
        raise Refusal("This world is a variant. It follows the build export of its base and writes none itself.")


def write_export() -> Dict[str, Any]:
    """Write the build state of the active world unless the current export already says exactly the same. By hand every
    difference counts, also one the automatic does not follow (:func:`tick` compares signatures).

    Returns ``{number, written, files, bytes, seconds}`` (files and bytes of the whole export). ExportBusy while another
    export is written or a World Dev run is open, ExportUnstable when the world does not hold still, RecordUnreadable for a
    damaged record, a plain Refusal in a variant; all of them leave the current export valid."""
    return _write(_says_it_all)


def _write(holds: Callable[[Path, Optional[Mapping[str, Any]], BuildState], bool]) -> Dict[str, Any]:
    """:func:`write_export`; ``holds`` tells whether the current export is good enough."""
    _refuse_variant()
    if not _writer.acquire(blocking=False):
        raise ExportBusy("A build export is already being written.")
    try:
        started = time.monotonic()
        _refuse_open_run()
        root = get_storage_dir()
        export = root / EXPORT_DIR
        hashes = HashCache(root)

        def attempt() -> Tuple[BuildState, bool]:
            state = collect_round(root, hashes)
            pointer = _pointer(export)
            if holds(export, pointer, state):
                return state, False
            _store_blobs(root, state, hashes)
            return state, True

        state, changed = until_stable(attempt)
        if changed:
            _refuse_open_run()      # one that began meanwhile may already have written
            number = _publish(root, state, hashes)
        else:
            number = _pointer(export)["number"]
            if hashes.learned:
                hashes.save(state.sources)
        result = {"number": number, "written": changed, "files": len(state.sources),
                  "bytes": sum(info["size"] for info in state.sources.values()),
                  "seconds": round(time.monotonic() - started, 3)}
        if changed:
            logger.info("Build export %(number)d written: %(files)d files, %(bytes)d bytes, %(seconds).1f s", result)
        return result
    finally:
        _writer.release()


# --- following the build ------------------------------------------------------------------------------------------------

@dataclass
class _Watch:
    """What the ticks remember between two exports. Losing it costs one more tick, never a change."""
    root: Path
    number: int                     # of the export it is compared with
    hashes: HashCache               # so that a file is read once, not on every tick; with the records of characters
    settling: Optional[str] = None  # the signature the last tick saw, when it differs from the export


_watch: Optional[_Watch] = None
_ticking = threading.Lock()
_requested = threading.Event()
_told: Set[str] = set()


def _tell_once(cause: str, message: str, trace: Optional[Exception] = None) -> None:
    """Log what stands in the way; again only after a tick got through."""
    if cause not in _told:
        _told.add(cause)
        logger.warning("%s", message, exc_info=trace)


def enabled() -> bool:
    """True once world.json exists and is enabled; does not prove an export exists (the first one may have failed). Never in
    a variant, not even when its folder was copied from a world that writes exports."""
    if is_variant():
        return False
    path = get_storage_dir() / EXPORT_DIR / "world.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["enabled"] is True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError, TypeError) as e:
        _tell_once(f"world.json: {e}", f"Build export: {path} is not readable, no export follows the build: {e}")
        return False


def request() -> None:
    """Have the next tick write without waiting for the build to settle. From any thread; only sets a flag. A request a
    restart loses is no loss: the next ticks see that the build differs."""
    _requested.set()


def tick() -> str:
    """Let the export follow the build; once a minute from periodic_jobs. Says what it did:

    "off" (not :func:`enabled`, or no export was ever finished; a request is dropped), "run open", "unchanged", "settling"
    (differs, but not yet twice the same) or "written"; and when something stood in the way, tried again by the next tick
    with the request kept: "busy" (another export is being written), and told once "unstable", "unreadable" (a damaged
    record), "failed" (anything else)."""
    if not _ticking.acquire(blocking=False):
        return "busy"
    try:
        if not enabled():
            _requested.clear()
            return "off"
        try:
            said = _follow()
        except ExportBusy as e:
            logger.debug("Build export: the next tick tries again: %s", e)
            return "busy"
        except ExportUnstable as e:
            said, error = "unstable", e
        except RecordUnreadable as e:
            said, error = "unreadable", e
        except Exception as e:  # noqa: BLE001 — a full disk must not be a stack trace a minute
            said, error = "failed", e
        else:
            if said not in ("off", "run open"):
                _told.clear()
            return said
        # the file or the round it happened in changes with every attempt, what stands in the way does not
        cause = said if said == "unstable" else f"{said}: {error.errno if isinstance(error, OSError) else error}"
        _tell_once(cause, f"Build export: not written, tried again every minute ({said}): {error}",
                   error if said == "failed" else None)
        return said
    finally:
        _ticking.release()


def _follow() -> str:
    global _watch
    from app.core import world_dev_runs
    root = get_storage_dir()
    export = root / EXPORT_DIR
    pointer = _pointer(export)
    if pointer is None:         # world.json is written before the first export is finished, and that one may have failed
        _requested.clear()
        return "off"
    if world_dev_runs.open_run():
        return "run open"
    if _requested.is_set():
        _requested.clear()      # before the write: one that comes meanwhile counts for the next tick
        try:
            return _write_now()
        except BaseException:
            _requested.set()
            raise
    if _watch is None or (_watch.root, _watch.number) != (root, pointer["number"]):
        _watch = _Watch(root, pointer["number"], HashCache(root, records=Records()))
    watch = _watch
    # Always the whole comparison: besides world.db and the build files it depends on the shared item library, the
    # templates and the soul files, which no change counter covers.
    state = until_stable(lambda: collect_round(root, watch.hashes))
    if _says_the_same(export, pointer, state):
        watch.settling = None
        return "unchanged"
    if state.signature != watch.settling:
        watch.settling = state.signature
        return "settling"
    return _write_now()


def _write_now() -> str:
    return "written" if _write(_says_the_same)["written"] else "unchanged"


# --- reading -----------------------------------------------------------------------------------------------------------

def read_current(world_dir: Path) -> Optional[Dict[str, Any]]:
    """The manifest of the valid export of the world in ``world_dir``, None when it never wrote one. The bytes of a file
    are ``build_export/blobs/<sha256>``. ValueError for a format this code does not know, OlderFormat when that is an
    older one."""
    export = Path(world_dir) / EXPORT_DIR
    pointer = _pointer(export)
    while pointer is not None:
        try:
            manifest = _manifest(export, int(pointer["number"]))
        except FileNotFoundError:
            newer = _pointer(export)        # swept between the two reads: there is a newer one
            if newer == pointer:
                raise
            pointer = newer
            continue
        written = manifest.get("format")
        if written != FORMAT:
            kind = OlderFormat if type(written) is int and written < FORMAT else ValueError
            raise kind(f"build export format {written!r} is not {FORMAT}: write a new build export")
        return manifest
    return None
