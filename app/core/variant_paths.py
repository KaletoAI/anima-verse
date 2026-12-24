"""Which paths a sync may write to, move or delete.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. The paths of a sync come from a file of another world and, after a crash, from
the database. Two questions, asked again wherever a file is written, moved or removed (core.variant_apply):

* :func:`checked`: does the text name a file below a build folder, and nothing else?
* :func:`way_is_open`: are the folders above it real ones? A link could lead anywhere, so nothing goes through one.

Light on purpose: recover() imports this before a server reads its config.
"""
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Set

from app.core import world_partition as partition
from app.core.log import get_logger

logger = get_logger("variant_paths")

_SHA256 = re.compile(r"[0-9a-f]{64}")
#: The files directly in the storage folder. A sync patches them (variant_apply.patched); an export never lists them as files.
_SINGLE = ("config.json", "world_setup.json")
CHARACTERS = "characters"


def is_name(value: Any) -> bool:
    """Whether this can be the name of one folder or file."""
    return isinstance(value, str) and value not in ("", ".", "..") and not any(sign in value for sign in "/\\\0")


def is_hash(value: Any) -> bool:
    """Whether this can be the name of a blob."""
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


#: Below a character's folder a sync writes into these only.
_OF_A_CHARACTER = {"soul"}.union(*partition.CHARACTER_FILE_GROUPS.values())


def is_of_a_character(path: str) -> bool:
    """Whether this is characters/<name>/<folder>/… with a folder that leaves a world."""
    first, *rest = path.split("/")
    return first == CHARACTERS and len(rest) > 2 and all(map(is_name, rest)) and rest[1] in _OF_A_CHARACTER


def is_safe(path: Any) -> bool:
    """Whether this is a file below a build folder or below a character's, or one of the two files beside them."""
    if not isinstance(path, str):
        return False
    if is_of_a_character(path):
        return True
    first, *rest = path.split("/")
    return all(map(is_name, (first, *rest))) and partition.side_of_entry(first) == partition.BUILD and bool(rest) != (first in _SINGLE)


def checked(path: Any) -> str:
    if not is_safe(path):
        raise ValueError(f"{path!r} is no path of a build file")
    return path


def _check_file(path: str, info: Mapping[str, Any]) -> None:
    if not is_hash(info["sha256"]):
        raise ValueError(f"the hash of {path!r} is none: {info['sha256']!r}")
    if type(info["size"]) is not int or info["size"] < 0:
        raise ValueError(f"the size of {path!r} is none: {info['size']!r}")


def check_characters(manifest: Mapping[str, Any]) -> None:
    """ValueError unless every entry says who it is, by a name that can be a folder, and whether it is accepted; an accepted one who leads it."""
    for entry in manifest.get("characters") or ():
        if not isinstance(entry, Mapping) or not is_name(entry.get("name")) or not isinstance(entry.get("refusal"), str):
            raise ValueError(f"an entry in characters is none: {str(entry)[:80]}")
        if not entry["refusal"] and not (isinstance(entry.get("profile"), Mapping) and isinstance(entry.get("linked_to"), str)):
            raise ValueError(f"the entry of {entry['name']!r} is not complete")


def _check_character_files(manifest: Mapping[str, Any]) -> None:
    """Their paths are below the folder of a character, so they have a rule of their own: an accepted character
    (:func:`check_characters`), and a file below a folder its group may name (partition.CHARACTER_FILE_GROUPS)."""
    accepted = {c["name"] for c in manifest["characters"] if not c["refusal"]} if manifest.get("character_files") else ()
    for name, groups in (manifest.get("character_files") or {}).items():
        if name not in accepted:
            raise ValueError(f"files of {name!r}, who is no accepted character of this export")
        for group, files in groups.items():
            for path, info in files.items():
                parts = path.split("/")
                if len(parts) < 2 or not all(map(is_name, parts)) or parts[0] not in partition.CHARACTER_FILE_GROUPS.get(group, ()):
                    raise ValueError(f"{path!r} is no path of a character's file ({group})")
                _check_file(path, info)


def check_manifest(manifest: Mapping[str, Any]) -> None:
    """ValueError when an export names anything that must not become a path here. All of it is refused, not the one entry."""
    for path, info in manifest["files"].items():
        if checked(path) in _SINGLE or is_of_a_character(path):
            raise ValueError(f"{path!r} is no file of an export")
        _check_file(path, info)
    check_characters(manifest)
    _check_character_files(manifest)
    ids = [(table, row[key]) for table, key in (("locations", "id"), ("rooms", "location_id"), ("items", "id"))
           for row in manifest["tables"].get(table) or ()]
    ids += [("world_props", row["prop_id"]) for row in manifest["tables"].get("world_props") or () if row.get("prop_id")]
    ids += [(key, ident) for key in ("held_items", "held_props") for ident in manifest[key]]
    for where, ident in ids:
        if not is_name(ident):
            raise ValueError(f"{ident!r} in {where} is no id")


def way_is_open(root: Path, path: str) -> bool:
    """Whether every folder between ``root`` and this file is a real folder, or not there yet."""
    folder = root
    for name in path.split("/")[:-1]:
        folder = folder / name
        try:
            if not stat.S_ISDIR(os.lstat(folder).st_mode):
                return False
        except FileNotFoundError:
            return True
    return True


def make_way(root: Path, path: str) -> Path:
    """The file, with the folders above it made. OSError when a link is in the way."""
    if not way_is_open(root, path):
        raise OSError(f"{root / path}: a folder above it is a link or no folder")
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def remove_tree(root: Path, folder: str) -> None:
    """Remove a folder with all in it, but never through a link."""
    if way_is_open(root, folder + "/x"):
        shutil.rmtree(root / folder, ignore_errors=True)
    else:
        logger.warning("%s stays: a folder above it is a link", root / folder)


def up_to(root: Path, folders: Iterable[Path]) -> List[Path]:
    """These folders and all above them up to ``root``, the inner ones first: what has to be flushed so that a new folder is still
    there after a power cut."""
    out: Set[Path] = set()
    for folder in folders:
        while folder not in out:
            out.add(folder)
            if folder == root:
                break
            folder = folder.parent
    return sorted((f for f in out if f.is_dir()), key=lambda f: -len(f.parts))
