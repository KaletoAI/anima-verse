"""Whether this world is a variant: a second world that follows the build export of a base world.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3. ``variant.json`` in the storage folder makes it one, and
nothing else does:

    {"base": absolute path of the base's storage folder, "base_id": id of the base (build_export/world.json),
     "name": name of the variant, "created_at": system time}

A world without that file is an ordinary world. A damaged one raises: a variant that ran as an ordinary world would run
without the age rule.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from app.core.paths import get_storage_dir

VARIANT_FILE = "variant.json"
#: Below the storage folder: what a sync stages and what its undo needs.
WORK_DIR = ".variant"
#: What the folder of a variant is called while it is being created (core.variant_create).
CREATING = ".creating"

_FIELDS = ("base", "base_id", "name", "created_at")


class VariantDamaged(RuntimeError):
    """variant.json is there, but does not say which world the variant follows."""


class VariantUnfinished(RuntimeError):
    """This folder is not a whole world yet."""


@dataclass(frozen=True)
class VariantLink:
    """What variant.json says."""
    base: Path
    base_id: str
    name: str
    created_at: str


#: Storage folder -> its link; read once, the file never changes while a server runs.
_links: Dict[Path, Optional[VariantLink]] = {}


def link() -> Optional[VariantLink]:
    """The base this world follows, None for an ordinary world. VariantDamaged when variant.json cannot be read."""
    root = get_storage_dir()
    if root not in _links:
        _links[root] = _read(root / VARIANT_FILE)
    return _links[root]


def refuse_unfinished() -> None:
    """For a server, before it touches the folder. VariantUnfinished while the variant is being created, or when that was broken off."""
    root = get_storage_dir().resolve()
    if root.name.endswith(CREATING):
        raise VariantUnfinished(f"{root} is a variant that is being created, or what a broken-off attempt left. No server may start there.")


def is_variant() -> bool:
    return link() is not None


def in_base(path: Path) -> bool:
    """Whether this lies in the world this one follows, where it never writes. For whatever goes through all worlds of the installation."""
    known = link()
    return known is not None and path.resolve().is_relative_to(known.base.resolve())


def _read(path: Path) -> Optional[VariantLink]:
    try:
        said: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise VariantDamaged(f"{path} is not readable: {e}") from e
    if not isinstance(said, dict):
        raise VariantDamaged(f"{path} is no JSON object")
    for key in _FIELDS:
        if not isinstance(said.get(key), str) or not said[key].strip():
            raise VariantDamaged(f"{path} does not say {key!r}")
    base = Path(said["base"])
    if not base.is_absolute():
        raise VariantDamaged(f"{path}: the base {said['base']!r} is no absolute path")
    return VariantLink(base, said["base_id"], said["name"], said["created_at"])
