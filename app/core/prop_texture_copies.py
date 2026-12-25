"""Delivery copies of the prop models whose opaque pictures are still PNG, made once in the background.

A new model is re-encoded when it is stored (``props._retexture_file``); models from before that, imported ones and
those Blender kept as PNG for an alpha nobody draws never were. The stored file is not exchanged for the copy: a variant
copy is recognised by its bytes, an area run and a world variant compare the file, exports and texture edits want the
original. So the copy lies in ``<storage>/.cache/textures/props-<n>/<sha256 of the stored file>.glb``, and only the
delivery takes it (``glb_delivery.stored_for_delivery``), as the source of its own lossless meshopt copy.

The address of a model carries the version of what is delivered (``glb_delivery.source_version``), so a published copy is a
new address. A pass publishes everything it made at once, in ``index.json``: every publication makes the clients read
the scenes again, and the terrain signature moves with the addresses of the scattered props.

One file at a time in one thread (``periodic_jobs``), not in the first minutes of the server.
"""
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Dict, NamedTuple, Optional, Set

from app.core import glb_textures
from app.core.log import get_logger

logger = get_logger(__name__)

#: Raise it when the conversion makes something else of a file: the copies are made anew.
VERSION = 1
START_DELAY_S = 300.0
#: How long a copy stays that no stored model has any more.
KEEP_S = 86400.0


class _Index(NamedTuple):
    root: Path
    copies: Dict[str, str]      # sha256 of a stored file -> version of its copy
    props: Dict[str, str]       # prop id -> what its copies are, for the scene fingerprints


_index: Optional[_Index] = None
_index_lock = threading.Lock()
_running = threading.Lock()
_stop = threading.Event()
_first_tick: Optional[float] = None
_failed: Set[str] = set()       # sources that could not be converted, until the next start


def _root() -> Path:
    from app.core import paths
    return paths.get_storage_dir() / ".cache" / "textures" / f"props-{VERSION}"


def _published() -> _Index:
    global _index
    root = _root()
    known = _index
    if known is not None and known.root == root:
        return known
    with _index_lock:
        if _index is None or _index.root != root:
            try:
                data = json.loads((root / "index.json").read_text(encoding="utf-8"))
                _index = _Index(root, dict(data["copies"]), dict(data["props"]))
            except (OSError, ValueError, KeyError, TypeError):
                _index = _Index(root, {}, {})
        return _index


def copy_of(sha: str) -> Optional[Path]:
    """The published copy of the stored file with this sha256, or None."""
    index = _published()
    if sha not in index.copies:
        return None
    path = index.root / f"{sha}.glb"
    return path if path.is_file() else None


def version_of(sha: str) -> str:
    """The version of that copy; "" without one."""
    return _published().copies[sha] if copy_of(sha) else ""


def prop_token(prop_id: str) -> str:
    """Moves when other bytes are delivered for the same stored files of this prop."""
    return _published().props.get(prop_id, "")


def library_token() -> str:
    """The same for the whole library."""
    return ",".join(f"{pid}={token}" for pid, token in sorted(_published().props.items()))


def _convert(source: Path, sha: str, glass: Set[str]) -> None:
    """Write ``<sha>.glb``, or ``<sha>.skip`` when a copy gains nothing. The source is only read."""
    from app.core import config
    from app.core.http_files import atomic_replace, sibling_stage
    from app.core.model_validate import validate_static_glb
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        return      # replaced meanwhile: the next pass takes the new one
    made = glb_textures.as_jpeg(data, quality=int(config.get("image_generation.blender_jpeg_quality", 85) or 85), glass=glass)
    if made is not None:
        verdict = validate_static_glb(made)
        if not verdict.get("ok"):
            raise ValueError("the copy failed validation: " + "; ".join(verdict.get("errors") or []))
    target = _root() / (f"{sha}.glb" if made is not None else f"{sha}.skip")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sibling_stage(target) as stage:
        stage.write_bytes(made or b"")
        atomic_replace(stage, target)


def _stored_models() -> Dict[str, Dict[Path, Set[str]]]:
    """``{prop: {model file: its slot names}}`` of every model the library delivers."""
    from app.core import props
    out: Dict[str, Dict[Path, Set[str]]] = {}
    for pid in props._all_prop_ids():
        meta = props.read_sidecar(pid, read_only=True)
        glass = {str(slot.get("name") or "") for slot in meta.get(props.SLOTS_KEY) or []}
        files = out.setdefault(pid, {})
        for index in range(len(props._variant_list(meta, pid))):
            gallery = props.model_gallery(pid, index)
            files.update({path: glass for path in (gallery.tiers() if gallery else {}).values()})
    return out


def _is_carried(prop_id: str, path: Path) -> bool:
    """Whether every variant of the prop that delivers this file is as the base of this world built it."""
    from app.core import props
    having = [index for index in range(len(props._variant_list(props.read_sidecar(prop_id, read_only=True), prop_id)))
              if (gallery := props.model_gallery(prop_id, index)) and path in gallery.tiers().values()]
    return bool(having) and all(props._variant_carried(prop_id, index) for index in having)


def run_pass() -> None:
    """Convert what lacks a copy, then publish all copies at once. Ends early, without publishing, at a stop."""
    from app.blender.refine import auto_retexture_enabled
    from app.core import props
    from app.core.glb_delivery import _sha
    if not auto_retexture_enabled() or not _running.acquire(blocking=False):
        return
    try:
        root = _root()
        copies: Dict[str, str] = {}
        tokens: Dict[str, str] = {}
        seen: Set[str] = set()
        made = 0
        for pid, files in _stored_models().items():
            mine = []
            for path, glass in files.items():
                if _stop.is_set() or _root() != root:
                    return
                try:
                    sha = _sha(path)
                    seen.add(sha)
                    copy = root / f"{sha}.glb"
                    if not copy.is_file() and not (root / f"{sha}.skip").is_file():
                        if sha in _failed or props.being_worked_on(pid) or _is_carried(pid, path):
                            continue
                        _convert(path, sha, glass)
                        made += copy.is_file()
                    if copy.is_file():
                        copies[sha] = _sha(copy)[:16]
                        mine.append(f"{path.name}:{copies[sha]}")
                except ValueError as e:
                    _failed.add(sha)
                    logger.warning("Prop %s: %s keeps its textures: %s", pid, path.name, e)
                except OSError as e:
                    logger.debug("Prop %s: %s not converted: %s", pid, path.name, e)
            if mine:
                tokens[pid] = hashlib.sha256("|".join(sorted(mine)).encode()).hexdigest()[:16]
        _publish(root, copies, tokens)
        _sweep(root, seen)
        if made:
            logger.info("Props: %d models get smaller textures", made)
    finally:
        _running.release()


def _publish(root: Path, copies: Dict[str, str], tokens: Dict[str, str]) -> None:
    global _index
    from app.core.http_files import atomic_replace, sibling_stage
    from app.core.scene_recipe import invalidate_prop_lib_token
    before = _published()
    if before.root != root or (before.copies, before.props) == (copies, tokens):
        return
    target = root / "index.json"
    root.mkdir(parents=True, exist_ok=True)
    with sibling_stage(target) as stage:
        stage.write_text(json.dumps({"copies": copies, "props": tokens}, sort_keys=True), encoding="utf-8")
        atomic_replace(stage, target)
    with _index_lock:
        _index = _Index(root, copies, tokens)
    if before.props != tokens:
        invalidate_prop_lib_token()


def _sweep(root: Path, seen: Set[str]) -> None:
    """Remove the copies and marks of files no prop has any more, a day after they were made."""
    if not root.is_dir():
        return
    cutoff = time.time() - KEEP_S
    for entry in root.iterdir():
        if entry.suffix in (".glb", ".skip") and entry.stem not in seen and entry.stat().st_mtime < cutoff:
            entry.unlink(missing_ok=True)


def tick() -> None:
    """The periodic sub-task: a pass, once the server has had its first minutes to itself."""
    global _first_tick
    if _first_tick is None:
        _first_tick = time.monotonic()
    if time.monotonic() - _first_tick >= START_DELAY_S:
        run_pass()


def start() -> None:
    _stop.clear()


def stop() -> None:
    """A running pass ends after the file in hand."""
    _stop.set()
