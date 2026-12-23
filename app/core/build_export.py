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
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.core.build_names import RecordUnreadable
from app.core.build_state import (CHUNK, EXPORT_DIR, FORMAT, BuildState, ExportUnstable, HashCache, Moved,
                                  collect_round, collect_state, sync_dir, until_stable, write_json)
from app.core.engine_stamp import engine_stamp
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.timeutils import utc_now_iso

__all__ = ["EXPORT_DIR", "FORMAT", "KEEP", "BuildState", "ExportBusy", "ExportUnstable", "RecordUnreadable",
           "collect_state", "engine_stamp", "read_current", "write_export"]

logger = get_logger("build_export")

#: So many exports stay; a reader of an older one has that long to finish.
KEEP = 3


class ExportBusy(RuntimeError):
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


def _has_blob(blobs: Path, info: Mapping[str, Any]) -> bool:
    try:
        return (blobs / info["sha256"]).stat().st_size == info["size"]
    except FileNotFoundError:
        return False


def _store_blobs(root: Path, state: BuildState, hashes: HashCache) -> None:
    blobs = root / EXPORT_DIR / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    for path, info in state.files.items():
        if _has_blob(blobs, info):
            continue
        tmp = blobs / f".{uuid.uuid4().hex}.tmp"
        try:
            if _copy_file(root / path, tmp) != info["sha256"]:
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
    needed = {info["sha256"] for n in kept for info in _manifest(export, n)["files"].values()}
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


def _publish(root: Path, state: BuildState, hashes: HashCache) -> int:
    export = root / EXPORT_DIR
    exports = export / "exports"
    exports.mkdir(exist_ok=True)
    pointer = _pointer(export)
    present = _export_numbers(export)
    number = max([0, *present]) + 1
    manifest = {
        "format": FORMAT, "world_id": _world_id(export), "number": number, "created_at": utc_now_iso(),
        "engine": engine_stamp(), "signature": state.signature, "tables": state.tables, "config": state.config,
        "world_setup": state.world_setup, "walk_bounds": state.walk_bounds, "settings": state.settings,
        "files": state.files, "characters": state.characters, "held_items": state.held_items,
        "held_rules": state.held_rules, "held_quests": state.held_quests,
        "dropped_conditions": state.dropped_conditions,
    }
    work = exports / f".{number}.tmp"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    write_json(work / "manifest.json", manifest)
    os.replace(work, exports / str(number))
    sync_dir(exports)
    write_json(export / "current.json", {"number": number, "signature": state.signature})
    hashes.save(state.files)
    try:
        _sweep(export, number, [n for n in present if pointer and n <= pointer["number"]])
    except (OSError, ValueError) as e:      # the new export is valid, the next one tries again
        logger.warning("Build export %d: old exports could not be cleaned up: %s", number, e)
    return number


def _refuse_open_run() -> None:
    from app.core import world_dev_runs
    if world_dev_runs.open_run():
        raise ExportBusy("A World Dev run is open. Accept or discard it first.")


def write_export() -> Dict[str, Any]:
    """Write the build state of the active world unless the current export already says the same.

    Returns ``{number, written, files, bytes, seconds}`` (files and bytes of the whole export). ExportBusy while another
    export is written or a World Dev run is open, ExportUnstable when the world does not hold still, RecordUnreadable for a
    damaged record; all of them leave the current export valid."""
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
            if pointer and pointer["signature"] == state.signature and all(
                    _has_blob(export / "blobs", info) for info in state.files.values()):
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
                hashes.save(state.files)
        result = {"number": number, "written": changed, "files": len(state.files),
                  "bytes": sum(info["size"] for info in state.files.values()),
                  "seconds": round(time.monotonic() - started, 3)}
        if changed:
            logger.info("Build export %(number)d written: %(files)d files, %(bytes)d bytes, %(seconds).1f s", result)
        return result
    finally:
        _writer.release()


# --- reading -----------------------------------------------------------------------------------------------------------

def read_current(world_dir: Path) -> Optional[Dict[str, Any]]:
    """The manifest of the valid export of the world in ``world_dir``, None when it never wrote one. The bytes of a file
    are ``build_export/blobs/<sha256>``. ValueError for a format this code does not know."""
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
        if manifest.get("format") != FORMAT:
            raise ValueError(f"build export format {manifest.get('format')!r} is not {FORMAT}")
        return manifest
    return None
