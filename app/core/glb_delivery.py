"""Content-addressed GLB delivery copies built outside request/GPU queues.

Stored models are read only. A first request serves the source while the one
meshopt worker builds a cache entry. Only successful deterministic skips are
memoized on disk; crashes and timeouts may retry on a later request.

The meshopt copy is lossless. Two kinds of model go into it with smaller
textures (``glb_textures``): a stored model with a published JPEG copy
(``model_texture_copies``), and the distance tier of a figure, whose copy this
worker makes on the first request.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

from app.blender import runner
from app.core import config, paths
from app.core.log import get_logger

logger = get_logger(__name__)
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="glb-meshopt")
_lock = threading.Lock()
_pending: set[tuple[Path, str]] = set()
_hashes: OrderedDict[Path, tuple[int, int, int, int, str]] = OrderedDict()
_TEXTURE_FOLDER = re.compile(r"(far|models|props)-\d+")
_CACHE_NAME = re.compile(r"[0-9a-f]{64}\.(glb|skip)\Z")


def _sha(path: Path, source=None) -> str:
    resolved = path.resolve()
    stat = os.fstat(source.fileno()) if source is not None else resolved.stat()
    # Inode and ctime detect replacements/edits that preserve size and mtime.
    signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns)
    with _lock:
        memo = _hashes.get(resolved)
        if memo and memo[:4] == signature:
            _hashes.move_to_end(resolved)
            return memo[4]
    if source is not None:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        source.seek(0)
    else:
        with resolved.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = resolved.stat()
        if (after.st_mtime_ns, after.st_size, after.st_ino, after.st_ctime_ns) != signature:
            raise OSError("source changed while hashing")
    with _lock:
        _hashes[resolved] = (*signature, digest)
        _hashes.move_to_end(resolved)
        while len(_hashes) > 4096:
            _hashes.popitem(last=False)
    return digest


def _cache_dir() -> Path:
    return paths.get_storage_dir() / ".cache" / "meshopt"


#: Raise it when ``glb_textures.for_distance`` makes something else of a figure: every far copy is made anew.
FAR_VERSION = 1


def _far_dir() -> Path:
    return paths.get_storage_dir() / ".cache" / "textures" / f"far-{FAR_VERSION}"


def stored_for_delivery(path: Path) -> Path:
    """The file whose bytes a client gets for this stored model: its published texture copy, else itself."""
    from app.core.model_texture_copies import copy_of
    try:
        return copy_of(_sha(path)) or path
    except OSError:
        return path


def source_version(path: Path | None) -> str:
    """First sixteen SHA256 digits of the source or of its published texture copy, or empty when no stable read is possible."""
    from app.core.model_texture_copies import version_of
    try:
        if path is None:
            return ""
        sha = _sha(path)
        return version_of(sha) or sha[:16]
    except OSError:
        return ""


def delivery_is_final(path: Path, served: Path) -> bool:
    """A delivery copy or deterministic source choice, never a pending stand-in."""
    try:
        if served != path:
            # A replacement between delivery selection and versioning must
            # not make an old copy immutable under the new source's version.
            return served == _cache_dir() / f"{_sha(path)}.glb"
        if not config.get("image_generation.blender_meshopt_delivery", True):
            return True
        return (runner.status()["usable"]
                and (_cache_dir() / f"{_sha(path)}.skip").is_file())
    except OSError:
        return False


def _build(source: Path, cache: Path, sha: str) -> None:
    key = (cache, sha)
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".build-", dir=cache) as tmp:
            work = Path(tmp)
            copied = work / "source.glb"
            # Capture and verify the exact bytes named by the request's hash,
            # even if the stored model was replaced while waiting for the worker.
            with source.open("rb") as src, copied.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            with copied.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                    return
            result = runner.run("meshopt", inputs={"model": copied}, out_dir=work)
            if not result.get("ok"):
                logger.debug("Meshopt delivery failed: %s", result.get("error", "unknown error"))
                return
            skipped = result.get("data", {}).get("skipped")
            if skipped:
                marker = work / "result.skip"
                marker.write_text(str(skipped), encoding="utf-8")
                marker.replace(cache / f"{sha}.skip")
            elif result.get("outputs", {}).get("model"):
                output = Path(result["outputs"]["model"])
                output.replace(cache / f"{sha}.glb")
    except Exception:
        logger.exception("Meshopt delivery build failed")
    finally:
        with _lock:
            _pending.discard(key)


def _is_far_figure(path: Path) -> bool:
    """A figure's distance tier, bare (``model3d/low``) or dressed (``model3d/assembled/low``)."""
    from app.core.model3d import ASSEMBLED_DIR, LOW_TIER
    folders = path.parent.parts
    return (path.suffix.lower() == ".glb"
            and (folders[-2:] == ("model3d", LOW_TIER) or folders[-3:] == ("model3d", ASSEMBLED_DIR, LOW_TIER)))


def _build_far(source: Path, cache: Path, sha: str) -> None:
    """The far copy and, before it is published, its meshopt copy: so the figure's address changes once, not twice."""
    from app.core import glb_textures
    from app.core.http_files import atomic_replace, sibling_stage
    try:
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            return
        try:
            made = glb_textures.for_distance(data, quality=int(config.get("image_generation.blender_jpeg_quality", 85) or 85))
        except ValueError as e:
            logger.warning("Far figure %s keeps its textures: %s", source.name, e)
            made = None
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / (f"{sha}.glb" if made is not None else f"{sha}.skip")
        with sibling_stage(target) as stage:
            stage.write_bytes(made or b"")
            if (made is not None and config.get("image_generation.blender_meshopt_delivery", True)
                    and runner.status()["usable"]):
                _build(stage, _cache_dir(), hashlib.sha256(made).hexdigest())
            atomic_replace(stage, target)
    except Exception:
        logger.exception("Far textures of %s failed", source.name)
    finally:
        with _lock:
            _pending.discard((cache, sha))


def _far_copy(path: Path, source=None) -> Path | None:
    """The figure's far copy, ``path`` when it needs none, None while it is made."""
    sha, cache = _sha(path, source), _far_dir()
    with _lock:
        found = _cached(cache, sha)
        if found is not None:
            return found if found.suffix == ".glb" else path
        if (cache, sha) not in _pending:
            _pending.add((cache, sha))
            try:
                _worker.submit(_build_far, path.resolve(), cache, sha)
            except Exception:
                _pending.discard((cache, sha))
                raise
    return None


def _cached(cache: Path, sha: str) -> Path | None:
    """The copy or the skip marker of a source, marked as used. Under ``_lock``."""
    for suffix in ("glb", "skip"):
        entry = cache / f"{sha}.{suffix}"
        if entry.is_file():
            try:
                entry.with_name(entry.name + ".used").touch(exist_ok=True)
            except FileNotFoundError:
                continue
            return entry
    return None


def _ready_copy(path: Path, source=None) -> Path:
    """The meshopt copy this file already has, else the file; nothing is built."""
    if config.get("image_generation.blender_meshopt_delivery", True) and runner.status()["usable"]:
        sha = _sha(path, source)
        with _lock:
            entry = _cached(_cache_dir(), sha)
        if entry is not None and entry.suffix == ".glb":
            return entry
    return path


def delivery_path(path: Path, *, source=None) -> Path:
    """Serve a cached delivery copy, otherwise enqueue once and serve the source."""
    path = Path(path)
    if _is_far_figure(path):
        try:
            far = _far_copy(path, source)
            if far is None:
                return _ready_copy(path, source)
        except OSError:
            logger.debug("Far figure source/cache unavailable: %s", path)
            return path
        if far != path:
            path, source = far, None
    if path.suffix.lower() != ".glb" or not config.get("image_generation.blender_meshopt_delivery", True):
        return path
    try:
        if not runner.status()["usable"]:
            return path
        sha, cache = _sha(path, source), _cache_dir()
        key = (cache, sha)
        with _lock:
            # Recheck under the scheduling lock: a worker may have published
            # between hashing and reaching this block.
            entry = _cached(cache, sha)
            if entry is not None:
                return entry if entry.suffix == ".glb" else path
            if key not in _pending:
                _pending.add(key)
                try:
                    _worker.submit(_build, path.resolve(), cache, sha)
                except Exception:
                    _pending.discard(key)
                    raise
    except OSError:
        logger.debug("Meshopt delivery source/cache unavailable: %s", path)
    return path


def _sweep_texture_leftovers(now: float) -> int:
    """The folders of older versions, and stage files older than a day."""
    from app.core.model_texture_copies import _root
    root, current = _far_dir().parent, {_far_dir().name, _root().name}
    removed = 0
    for folder in list(root.iterdir()) if root.is_dir() else []:
        if folder.is_symlink() or not folder.is_dir() or not _TEXTURE_FOLDER.fullmatch(folder.name):
            continue
        if folder.name not in current:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
            continue
        for stage in folder.glob(".*.tmp"):     # ``http_files.sibling_stage``
            try:
                if stage.stat().st_mtime < now - 86400:
                    stage.unlink()
                    removed += 1
            except FileNotFoundError:
                pass
    return removed


def sweep_cache(*, now: float | None = None) -> int:
    """Remove only delivery GLBs/skip markers unused for more than 30 system days, the far figures' too, and what a
    killed server or an older version left under ``.cache/textures``."""
    cutoff = (time.time() if now is None else now) - 30*86400
    removed = 0
    # Serialize touches and deletion decisions so a just-used entry survives.
    with _lock:
        for entry in [e for cache in (_cache_dir(), _far_dir()) if cache.is_dir() for e in cache.iterdir()]:
            if not _CACHE_NAME.fullmatch(entry.name) or not entry.is_file():
                continue
            try:
                used = entry.with_name(entry.name + ".used")
                last_use = used.stat().st_mtime if used.exists() else entry.stat().st_mtime
                if last_use < cutoff:
                    entry.unlink()
                    used.unlink(missing_ok=True)
                    removed += 1
            except FileNotFoundError:
                pass
    removed += _sweep_texture_leftovers(time.time() if now is None else now)
    if removed:
        logger.info("Meshopt delivery: removed %d unused cache entries", removed)
    return removed
