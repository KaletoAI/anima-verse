"""Body-template package registry — pure-data mesh/rig template discovery and loading.

Packages live in two locations returned by ``app.core.paths.get_body_templates_dirs()``:

1. ``shared/models/body_templates/<id>/`` (``source = "repo"``) — free,
   redistributable templates shipped with the repository (e.g. ``hm08_anny_frozen``).
2. ``<instance>/body_templates/<id>/`` (``source = "instance"``) — private,
   installation-local packages inside the gitignored instance directory (never
   committed to the repository). ``BODY_TEMPLATES_DIR`` overrides only this
   second location for tests.

When both directories contain a package with the same ``template_id``, the
repository package always wins and a warning is logged once.

Security / pure-data contract:
    A body-template package is strictly static data (``template.json``,
    ``template.npz``, optional ``LICENSE.md``). Python files inside a package
    directory are never imported or executed, and ``template.npz`` is always
    opened with ``allow_pickle=False``.
"""

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Literal, Mapping, Optional, Tuple

import numpy as np

from app.core.log import get_logger
from app.core import paths

logger = get_logger("body_templates")

TemplateSource = Literal["repo", "instance"]

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

REQUIRED_FIELDS = (
    "template_id",
    "template_version",
    "topology_id",
    "vertex_count",
    "joint_count",
    "rig",
    "license",
)
TOPOLOGY_KEYS = ("F", "FL", "UV", "W52")


@dataclass(frozen=True)
class BodyTemplate:
    """Metadata handle for a validated body-template package."""

    id: str
    version: str
    topology_id: str
    license: Dict[str, Any]
    dir: Path
    path_npz: Path
    source: TemplateSource
    vertex_count: int = 0
    joint_count: int = 0
    rig: str = ""
    capabilities: Any = field(default_factory=dict)
    files: Dict[str, str] = field(default_factory=dict)


class TemplateArrays(dict):
    """Read-only array mapping returned by ``load_arrays`` (dict + ``.files``)."""

    @property
    def files(self) -> List[str]:
        return list(self.keys())

    def __enter__(self) -> "TemplateArrays":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


_cache_lock = threading.Lock()
_array_cache: Dict[Tuple[str, int], TemplateArrays] = {}
_warned_duplicates: set = set()
_warned_invalid: set = set()


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def _warn_invalid_once(pkg_dir: Path, mtime_ns: int, reason: str) -> None:
    try:
        resolved = str(pkg_dir.resolve())
    except OSError:
        resolved = str(pkg_dir)
    key = (resolved, mtime_ns, reason)
    with _cache_lock:
        if key in _warned_invalid:
            return
        _warned_invalid.add(key)
    logger.warning("Skipping invalid body-template package %s: %s", pkg_dir, reason)


def _warn_duplicate_once(template_id: str, ignored_dir: Path, winner_dir: Path) -> None:
    try:
        resolved = str(ignored_dir.resolve())
    except OSError:
        resolved = str(ignored_dir)
    key = (template_id, resolved)
    with _cache_lock:
        if key in _warned_duplicates:
            return
        _warned_duplicates.add(key)
    logger.warning(
        "Body template %r in %s ignored: package at %s takes precedence",
        template_id,
        ignored_dir,
        winner_dir,
    )


def _validate_manifest(raw: Any, pkg_dir: Path, source: TemplateSource) -> Tuple[Optional[BodyTemplate], str]:
    """Validate parsed ``template.json`` and package files; returns ``(tpl, error_reason)``."""
    if not isinstance(raw, dict):
        return None, "template.json root must be a JSON object"

    missing = [k for k in REQUIRED_FIELDS if k not in raw]
    if missing:
        return None, f"missing required field(s): {', '.join(missing)}"

    tpl_id = raw["template_id"]
    if not _is_nonempty_str(tpl_id) or not _ID_RE.match(tpl_id) or ".." in tpl_id:
        return None, f"invalid template_id: {tpl_id!r}"

    version = raw["template_version"]
    if not _is_nonempty_str(version):
        return None, "template_version must be a non-empty string"

    topo_id = raw["topology_id"]
    if not isinstance(topo_id, str) or not _SHA256_RE.match(topo_id):
        return None, "topology_id must be a 64-character hex SHA-256 digest"

    vertex_count = raw["vertex_count"]
    if not _is_pos_int(vertex_count):
        return None, "vertex_count must be a positive integer"

    joint_count = raw["joint_count"]
    if not _is_pos_int(joint_count):
        return None, "joint_count must be a positive integer"

    rig = raw["rig"]
    if not _is_nonempty_str(rig):
        return None, "rig must be a non-empty string"

    lic = raw["license"]
    if not isinstance(lic, dict):
        return None, "license must be a JSON object"
    if not _is_nonempty_str(lic.get("spdx")):
        return None, "license.spdx must be a non-empty string"
    if not isinstance(lic.get("redistributable"), bool):
        return None, "license.redistributable must be a boolean"
    if "attribution" in lic and not isinstance(lic["attribution"], str):
        return None, "license.attribution must be a string"
    if "nsfw_allowed" in lic and not isinstance(lic["nsfw_allowed"], bool):
        return None, "license.nsfw_allowed must be a boolean"

    capabilities = raw.get("capabilities", {})
    if not isinstance(capabilities, (dict, list)):
        return None, "capabilities must be an object or array"

    files_raw = raw.get("files", {})
    if not isinstance(files_raw, dict):
        return None, "files must be a JSON object"
    validated_files: Dict[str, str] = {}
    for fname, digest in files_raw.items():
        if (
            not _is_nonempty_str(fname)
            or "/" in fname
            or "\\" in fname
            or ".." in fname
            or fname.startswith(".")
        ):
            return None, f"invalid file entry name in files: {fname!r}"
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            return None, f"files[{fname!r}] must be a 64-character hex SHA-256 digest"
        if not (pkg_dir / fname).is_file():
            return None, f"missing declared package file: {fname}"
        validated_files[fname] = digest.lower()

    path_npz = pkg_dir / "template.npz"
    if not path_npz.is_file():
        return None, "missing template.npz"

    return (
        BodyTemplate(
            id=tpl_id,
            version=version,
            topology_id=topo_id.lower(),
            license=dict(lic),
            dir=pkg_dir,
            path_npz=path_npz,
            source=source,
            vertex_count=vertex_count,
            joint_count=joint_count,
            rig=rig,
            capabilities=capabilities,
            files=validated_files,
        ),
        "",
    )


def _load_package(pkg_dir: Path, source: TemplateSource) -> Optional[BodyTemplate]:
    meta_path = pkg_dir / "template.json"
    try:
        st = meta_path.stat()
    except FileNotFoundError:
        _warn_invalid_once(pkg_dir, 0, "missing template.json")
        return None
    except OSError as err:
        _warn_invalid_once(pkg_dir, 0, f"cannot stat template.json: {err}")
        return None

    if not meta_path.is_file():
        _warn_invalid_once(pkg_dir, st.st_mtime_ns, "template.json is not a regular file")
        return None

    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        _warn_invalid_once(pkg_dir, st.st_mtime_ns, f"unreadable template.json: {err}")
        return None

    tpl, reason = _validate_manifest(raw, pkg_dir, source)
    if tpl is None:
        _warn_invalid_once(pkg_dir, st.st_mtime_ns, reason)
        return None
    return tpl


def _discover_templates() -> Dict[str, BodyTemplate]:
    """Scan ``[repo_dir, instance_dir]`` in priority order; repo wins on duplicate IDs."""
    by_id: Dict[str, BodyTemplate] = {}
    dirs = paths.get_body_templates_dirs()
    for idx, root in enumerate(dirs):
        source: TemplateSource = "repo" if idx == 0 else "instance"
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError as err:
            logger.warning("Cannot scan body-template directory %s: %s", root, err)
            continue
        for entry in entries:
            if entry.name.startswith(".") or not entry.is_dir():
                continue
            tpl = _load_package(entry, source)
            if tpl is None:
                continue
            existing = by_id.get(tpl.id)
            if existing is not None:
                _warn_duplicate_once(tpl.id, entry, existing.dir)
                continue
            by_id[tpl.id] = tpl
    return by_id


def list_templates() -> List[BodyTemplate]:
    """Return all valid body templates across repo and instance directories."""
    return sorted(_discover_templates().values(), key=lambda t: t.id)


def get_template(template_id: str) -> Optional[BodyTemplate]:
    """Look up a body template by ``template_id`` (repo takes precedence over instance)."""
    if not isinstance(template_id, str) or not template_id:
        return None
    return _discover_templates().get(template_id)


def _load_npz_cached(npz_path: Path, expected_sha256: str = "") -> TemplateArrays:
    """Lazily load a package ``*.npz`` archive (``allow_pickle=False``), cached by ``(path, mtime)``."""
    resolved = npz_path.resolve()
    resolved_str = str(resolved)
    mtime_ns = resolved.stat().st_mtime_ns
    cache_key = (resolved_str, mtime_ns)

    with _cache_lock:
        cached = _array_cache.get(cache_key)
        if cached is not None:
            return cached

    if expected_sha256:
        actual_sha256 = hashlib.sha256(resolved.read_bytes()).hexdigest().lower()
        if actual_sha256 != expected_sha256.lower():
            raise ValueError(
                f"SHA-256 mismatch for {npz_path.name}: expected {expected_sha256}, got {actual_sha256}"
            )

    with np.load(resolved, allow_pickle=False) as archive:
        loaded = TemplateArrays()
        for name in archive.files:
            arr = archive[name]
            arr.setflags(write=False)
            loaded[name] = arr

    with _cache_lock:
        stale_keys = [k for k in _array_cache if k[0] == resolved_str and k != cache_key]
        for k in stale_keys:
            _array_cache.pop(k, None)
        _array_cache[cache_key] = loaded
    return loaded


def load_arrays(tpl: BodyTemplate) -> TemplateArrays:
    """Lazily load ``template.npz`` arrays (``allow_pickle=False``), cached by ``(path, mtime)``."""
    expected = tpl.files.get("template.npz", "") if isinstance(tpl.files, dict) else ""
    return _load_npz_cached(tpl.path_npz, expected_sha256=expected)


def load_companion_arrays(tpl: BodyTemplate, filename: str) -> TemplateArrays:
    """Lazily load a registered companion ``*.npz`` archive (e.g. ``shape_basis.npz``, ``subdiv.npz``)."""
    if (
        not _is_nonempty_str(filename)
        or not filename.endswith(".npz")
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or filename.startswith(".")
    ):
        raise ValueError(f"invalid companion npz filename: {filename!r}")
    target = tpl.dir / filename
    if not target.is_file():
        raise FileNotFoundError(f"companion archive {filename!r} not found in {tpl.dir}")
    expected = tpl.files.get(filename, "") if isinstance(tpl.files, dict) else ""
    return _load_npz_cached(target, expected_sha256=expected)


def registered_npz_paths(tpl: BodyTemplate) -> List[Path]:
    """Return resolved paths of ``template.npz`` plus any companion ``*.npz`` declared in ``tpl.files``."""
    paths_out = [tpl.path_npz.resolve()]
    if isinstance(tpl.files, dict):
        for fname in sorted(tpl.files):
            if fname.endswith(".npz") and fname != "template.npz":
                candidate = (tpl.dir / fname).resolve()
                if candidate not in paths_out:
                    paths_out.append(candidate)
    return paths_out


def verify_files(tpl: BodyTemplate) -> bool:
    """Verify SHA-256 digests for all files declared in ``tpl.files``."""
    if not isinstance(tpl.files, dict):
        return False
    for fname, expected in tpl.files.items():
        if not isinstance(expected, str) or not _SHA256_RE.match(expected):
            return False
        fpath = tpl.dir / fname
        try:
            actual = hashlib.sha256(fpath.read_bytes()).hexdigest().lower()
        except OSError:
            return False
        if actual != expected.lower():
            return False
    return True


def compute_topology_id(arrays: Mapping[str, np.ndarray]) -> str:
    """Compute canonical SHA-256 ``topology_id`` over ``(F, FL, UV, W52)``.

    Canonical byte layout:
        - ``F``   : ``(T, 3)`` little-endian ``int32``  (``<i4``)
        - ``FL``  : ``(T, 3)`` little-endian ``int32``  (``<i4``)
        - ``UV``  : ``(L, 2)`` little-endian ``float32`` (``<f4``)
        - ``W52`` : ``(V, J)`` little-endian ``float32`` (``<f4``)
    """
    for key in TOPOLOGY_KEYS:
        if key not in arrays:
            raise KeyError(f"missing topology array {key!r}")

    f_raw = arrays["F"]
    fl_raw = arrays["FL"]
    uv_raw = arrays["UV"]
    w_raw = arrays["W52"]

    if f_raw.ndim != 2 or f_raw.shape[1] != 3 or f_raw.dtype.kind not in ("i", "u"):
        raise ValueError(f"F must have integer shape (T, 3), got {f_raw.shape} {f_raw.dtype}")
    if fl_raw.shape != f_raw.shape or fl_raw.dtype.kind not in ("i", "u"):
        raise ValueError(f"FL must match F integer shape {f_raw.shape}, got {fl_raw.shape} {fl_raw.dtype}")
    if uv_raw.ndim != 2 or uv_raw.shape[1] != 2 or uv_raw.dtype.kind != "f":
        raise ValueError(f"UV must have float shape (L, 2), got {uv_raw.shape} {uv_raw.dtype}")
    if w_raw.ndim != 2 or w_raw.dtype.kind != "f":
        raise ValueError(f"W52 must have 2-D float shape (V, J), got {w_raw.shape} {w_raw.dtype}")

    f32 = np.ascontiguousarray(f_raw, dtype="<i4")
    fl32 = np.ascontiguousarray(fl_raw, dtype="<i4")
    if not np.array_equal(f32, f_raw) or not np.array_equal(fl32, fl_raw):
        raise ValueError("F or FL index values exceed int32 range")

    uv32 = np.ascontiguousarray(uv_raw, dtype="<f4")
    w32 = np.ascontiguousarray(w_raw, dtype="<f4")

    digest = hashlib.sha256()
    digest.update(f32.tobytes())
    digest.update(fl32.tobytes())
    digest.update(uv32.tobytes())
    digest.update(w32.tobytes())
    return digest.hexdigest()


def verify_topology(tpl: BodyTemplate) -> bool:
    """Recompute the SHA-256 topology digest from ``template.npz`` and compare to ``tpl.topology_id``."""
    if not isinstance(tpl.topology_id, str) or not _SHA256_RE.match(tpl.topology_id):
        return False
    try:
        arrays = load_arrays(tpl)
        computed = compute_topology_id(arrays)
    except (OSError, KeyError, ValueError, TypeError):
        return False
    return computed == tpl.topology_id.lower()


def is_redistributable(tpl: BodyTemplate) -> bool:
    """Return True iff the package's license block explicitly declares ``redistributable: true``."""
    return bool(isinstance(tpl.license, dict) and tpl.license.get("redistributable") is True)
