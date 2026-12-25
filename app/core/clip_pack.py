"""All library clips in ONE file, for a client that has none of them yet.

The native client reads the whole clip library (solo clips, pair and group
halves, alt halves). One request per clip means hundreds of round trips on a
first start; the pack answers all of them with one. The single clip routes stay:
the admin pages use them, and a client that lacks only a few clips asks for those.

Layout (little endian)::

    8 bytes   magic ``ANIMAPK1``
    4 bytes   length of the index
    n bytes   index, UTF-8 JSON: {"clips": [{"url", "offset", "length"}, …]}
    …         the clip files one after the other; ``offset`` counts from here

``url`` is the very string of the listing (``animation_clips.clip_url``), its
content version included. So the index names every byte that follows, and the
pack's own version is the hash of the index: known to the listing without
reading a clip, new as soon as one clip is new, gone or renamed.

The file lies in ``<storage>/.cache/clip_pack/<version>.pack``, is written on the
first request for it, and replaces the pack of the library before.
"""
import hashlib
import json
import os
import struct
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

from app.core import paths
from app.core.animation_clips import alt_entries, clip_entries, clip_url
from app.core.http_files import atomic_replace, sibling_stage
from app.core.keyed_lock import keyed_lock
from app.core.log import get_logger

logger = get_logger(__name__)

MAGIC = b"ANIMAPK1"
#: A clip replaced while the pack is written starts the pack over, this often at most.
_TRIES = 3
_CHUNK = 1 << 20


class _LibraryChanged(OSError):
    """A clip is no longer the one the index names."""


def _plan() -> Tuple[bytes, List[Tuple[Path, int, str]]]:
    """The index bytes and per clip its file, length and content version, in the listing's order."""
    rows: List[Dict[str, Any]] = []
    files: List[Tuple[Path, int, str]] = []
    offset = 0
    for entry in clip_entries() + alt_entries():
        path: Path = entry["path"]
        url = clip_url(entry)
        length = path.stat().st_size
        rows.append({"url": url, "offset": offset, "length": length})
        files.append((path, length, url.rsplit("?v=", 1)[1]))
        offset += length
    return json.dumps({"clips": rows}, separators=(",", ":")).encode("utf-8"), files


def _version(index: bytes) -> str:
    return hashlib.sha256(MAGIC + index).hexdigest()[:16]


def pack_view() -> Optional[Dict[str, Any]]:
    """``{url, size}`` of the pack for the listing; None without clips, or while a clip file is being exchanged."""
    try:
        index, files = _plan()
    except OSError as exc:
        logger.warning("Clip pack: the library cannot be read right now: %s", exc)
        return None
    if not files:
        return None
    return {"url": f"/assets/animation-pack?v={_version(index)}",
            "size": len(MAGIC) + 4 + len(index) + sum(length for _path, length, _v in files)}


def _write(target: Path, index: bytes, files: List[Tuple[Path, int, str]]) -> None:
    with sibling_stage(target) as stage:
        with open(stage, "wb") as out:
            out.write(MAGIC + struct.pack("<I", len(index)) + index)
            for path, length, version in files:
                digest = hashlib.sha256()
                copied = 0
                with open(path, "rb") as src:
                    while chunk := src.read(_CHUNK):
                        digest.update(chunk)
                        copied += len(chunk)
                        out.write(chunk)
                if copied != length or digest.hexdigest()[:16] != version:
                    raise _LibraryChanged(f"{path.name} changed while the pack was written")
        os.chmod(stage, 0o644)
        atomic_replace(stage, target)


def open_pack() -> Tuple[Optional[BinaryIO], str]:
    """The pack of the library as it is now, opened for reading and written before when it is missing, and its version;
    (None, "") without clips. Opened under the lock: a later pack deletes this file, the open one stays readable."""
    folder = paths.get_storage_dir() / ".cache" / "clip_pack"
    with keyed_lock("clip_pack", str(folder)):
        for attempt in range(_TRIES):
            try:
                index, files = _plan()
                if not files:
                    return None, ""
                version = _version(index)
                target = folder / f"{version}.pack"
                if target.is_file():
                    return open(target, "rb"), version
                folder.mkdir(parents=True, exist_ok=True)
                _write(target, index, files)
            except (_LibraryChanged, FileNotFoundError):
                if attempt == _TRIES - 1:
                    raise
                continue
            for old in folder.glob("*.pack"):
                if old != target:
                    old.unlink(missing_ok=True)
            return open(target, "rb"), version
    raise AssertionError("unreachable")
