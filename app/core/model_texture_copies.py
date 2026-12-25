"""Delivery copies of stored models whose opaque pictures are still PNG, made once in the background: props, buildings,
rooms, doors and windows.

A new model is re-encoded when it is stored (``props._retexture_file``); models from before that, imported ones and
those Blender kept as PNG for an alpha nobody draws never were. The stored file is not exchanged for the copy: a variant
copy is recognised by its bytes, an area run and a world variant compare the file, exports and texture edits want the
original. So the copy lies in ``<storage>/.cache/textures/models-<n>/``, and only the delivery takes it
(``glb_delivery.stored_for_delivery``), as the source of its own lossless meshopt copy. It is a cache of this server like
that one, also in a world variant for what the variant only carries.

A copy is named ``<sha256 of the stored file>-<hash of the slot names>``: a surface that may be shown as glass keeps its
alpha, so a slot named later makes the copy anew. The same bytes stored twice share one copy and all their slot names.

The address of a model carries the version of what is delivered (``glb_delivery.source_version``), so a published copy is a
new address. A pass publishes everything it made at once, in ``index.json``: every publication makes the clients read
the scenes again, and the terrain signature moves with the addresses of the scattered props.

One file at a time in one thread (``periodic_jobs``), not in the first minutes of the server.
"""
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

from app.core import glb_textures
from app.core.log import get_logger

logger = get_logger(__name__)

#: Raise it when the conversion makes something else of a file: the copies are made anew.
VERSION = 1
START_DELAY_S = 300.0
#: How long a copy stays that no stored model has any more.
KEEP_S = 86400.0

PROP, PLACE, DOORS = "prop", "place", "doors"


class _Index(NamedTuple):
    root: Path
    copies: Dict[str, List[str]]    # sha256 of a stored file -> [name of its copy, version of the copy]
    tokens: Dict[str, str]          # "kind:id" -> what the copies of this subject are, for the scene fingerprints


class _Subject(NamedTuple):
    """What shares one fingerprint token: a prop, a place with its rooms, or all doors."""
    key: str
    files: Dict[Path, Set[str]]     # delivered GLB -> names of the surfaces that may be shown as glass
    busy: Callable[[Path], bool]    # whether a job works on the owner of this file


_index: Optional[_Index] = None
_index_lock = threading.Lock()
_running = threading.Lock()
_stop = threading.Event()
_first_tick: Optional[float] = None
_failed: Set[str] = set()       # copies that could not be made, until the next start


def _root() -> Path:
    from app.core import paths
    return paths.get_storage_dir() / ".cache" / "textures" / f"models-{VERSION}"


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
                _index = _Index(root, {sha: [str(name), str(version)] for sha, (name, version) in data["copies"].items()},
                                dict(data["tokens"]))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                _index = _Index(root, {}, {})
        return _index


def copy_of(sha: str) -> Optional[Path]:
    """The published copy of the stored file with this sha256, or None."""
    index = _published()
    if sha not in index.copies:
        return None
    path = index.root / f"{index.copies[sha][0]}.glb"
    return path if path.is_file() else None


def version_of(sha: str) -> str:
    """The version of that copy; "" without one."""
    return _published().copies[sha][1] if copy_of(sha) else ""


def token(kind: str, ident: str = "") -> str:
    """Moves when other bytes are delivered for the same stored files of this prop or place, or of any door."""
    return _published().tokens.get(f"{kind}:{ident}", "")


def library_token() -> str:
    """The same for the whole prop library."""
    return ",".join(f"{key}={value}" for key, value in sorted(_published().tokens.items()) if key.startswith(PROP + ":"))


def _name_of(sha: str, glass: Iterable[str]) -> str:
    return f"{sha}-{hashlib.sha256(json.dumps(sorted(glass)).encode()).hexdigest()[:8]}"


def _convert(source: Path, sha: str, name: str, glass: Set[str]) -> None:
    """Write ``<name>.glb``, or ``<name>.skip`` when a copy gains nothing. The source is only read."""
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
    target = _root() / (f"{name}.glb" if made is not None else f"{name}.skip")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sibling_stage(target) as stage:
        stage.write_bytes(made or b"")
        atomic_replace(stage, target)


def _prop(pid: str) -> _Subject:
    from app.core import props
    meta = props.read_sidecar(pid, read_only=True)
    glass = {str(slot.get("name") or "").strip().lower() for slot in meta.get(props.SLOTS_KEY) or []}
    files: Dict[Path, Set[str]] = {}
    for index in range(len(props._variant_list(meta, pid))):
        gallery = props.model_gallery(pid, index)
        # What a placement of this variant can fill (``scene_recipe._slot_spec``).
        filled = {*props.variant_slot_values(meta, index), *props.variant_area_defaults(meta, index)}
        for path in (gallery.tiers() if gallery else {}).values():
            files.setdefault(path, set()).update(glass | filled)
    return _Subject(f"{PROP}:{pid}", files, lambda path: props.being_worked_on(pid))


def _place(location_id: str, room_ids: List[str]) -> _Subject:
    from app.core import location_model3d as models
    rooms = {path: room_id for room_id in ("", *room_ids) for path in models._gallery(location_id, room_id).tiers().values()}
    return _Subject(f"{PLACE}:{location_id}", {path: set() for path in rooms},
                    lambda path: models.being_worked_on(location_id, rooms[path]))


def _doors() -> _Subject:
    from app.core import door_models
    return _Subject(f"{DOORS}:", {path: set() for path in door_models.stored_models()},
                    lambda path: door_models.being_built(path.parent.name))


def _subjects() -> Iterator[Tuple[str, Callable[[], _Subject]]]:
    from app.core import props
    from app.models.world import list_locations
    for pid in props._all_prop_ids():
        yield f"prop {pid}", lambda pid=pid: _prop(pid)
    for location in list_locations():
        ident, rooms = str(location.get("id") or ""), [str(room["id"]) for room in location.get("rooms") or [] if room.get("id")]
        if ident:
            yield f"place {ident}", lambda ident=ident, rooms=rooms: _place(ident, rooms)
    yield "doors", _doors


def run_pass() -> None:
    """Convert what lacks a copy, then publish all copies at once. Ends early, without publishing, at a stop.
    What goes wrong with one file or one subject leaves the others alone."""
    from app.blender.refine import auto_retexture_enabled
    from app.core.glb_delivery import _sha
    if not auto_retexture_enabled() or not _running.acquire(blocking=False):
        return
    try:
        root = _root()

        def ended() -> bool:
            return _stop.is_set() or _root() != root

        complete = True
        found: List[Tuple[_Subject, Dict[Path, str]]] = []
        glass: Dict[str, Set[str]] = {}
        for label, read in _subjects():
            if ended():
                return
            shas: Dict[Path, str] = {}
            try:
                subject = read()
            except Exception:  # noqa: BLE001 — one unreadable prop must not cost the others their copies
                logger.exception("Textures: %s could not be read", label)
                complete = False
                continue
            for path, names in subject.files.items():
                if path.suffix.lower() != ".glb":
                    continue
                try:
                    shas[path] = _sha(path)
                    glass.setdefault(shas[path], set()).update(names)
                except OSError as e:
                    logger.warning("Textures: %s could not be read: %s", path, e)
                    complete = False
            found.append((subject, shas))

        copies: Dict[str, List[str]] = {}
        tokens: Dict[str, str] = {}
        made = 0
        for subject, shas in found:
            mine = []
            for path, sha in shas.items():
                if ended():
                    return
                name = _name_of(sha, glass[sha])
                copy = root / f"{name}.glb"
                try:
                    if not copy.is_file() and not (root / f"{name}.skip").is_file():
                        if name in _failed or subject.busy(path):
                            continue
                        _convert(path, sha, name, glass[sha])
                        made += copy.is_file()
                    if copy.is_file():
                        copies[sha] = [name, _sha(copy)[:16]]
                        mine.append(f"{path.name}:{copies[sha][1]}")
                except ValueError as e:
                    _failed.add(name)
                    logger.warning("Textures: %s stays as it is: %s", path, e)
                except OSError as e:
                    logger.warning("Textures: %s not converted, tried again later: %s", path, e)
                except Exception:  # noqa: BLE001 — the other files get their copies
                    _failed.add(name)
                    logger.exception("Textures: %s stays as it is", path)
            if mine:
                tokens[subject.key] = hashlib.sha256("|".join(sorted(mine)).encode()).hexdigest()[:16]
        _publish(root, copies, tokens)
        if complete:
            _sweep(root, {_name_of(sha, names) for sha, names in glass.items()})
        if made:
            logger.info("Textures: %d models get smaller ones", made)
    finally:
        _running.release()


def _publish(root: Path, copies: Dict[str, List[str]], tokens: Dict[str, str]) -> None:
    global _index
    from app.core.http_files import atomic_replace, sibling_stage
    from app.core.scene_recipe import invalidate_prop_lib_token
    before = _published()
    if before.root != root or (before.copies, before.tokens) == (copies, tokens):
        return
    target = root / "index.json"
    root.mkdir(parents=True, exist_ok=True)
    with sibling_stage(target) as stage:
        stage.write_text(json.dumps({"copies": copies, "tokens": tokens}, sort_keys=True), encoding="utf-8")
        atomic_replace(stage, target)
    with _index_lock:
        _index = _Index(root, copies, tokens)
    if before.tokens != tokens:
        invalidate_prop_lib_token()     # tells the clients of the places' and doors' new addresses too


def _sweep(root: Path, wanted: Set[str]) -> None:
    """Remove the copies and marks no stored model asks for any more, a day after they were made."""
    if not root.is_dir():
        return
    cutoff = time.time() - KEEP_S
    for entry in root.iterdir():
        try:
            if entry.suffix in (".glb", ".skip") and entry.stem not in wanted and entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Textures: %s could not be removed: %s", entry, e)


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
