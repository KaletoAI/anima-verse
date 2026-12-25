"""Global surface-texture library (AV3D-13).

Seamless tileable top-down ground textures for terrain tiles (road, water,
grass, …), delivered world-globally via ``GET /assets/surface-textures`` —
analogous to the animation-clip library. ``kind`` is an OPEN vocabulary
matching the location ``terrain`` field; the client gets ONE texture per
kind — the ACTIVE one. Like the image galleries and the building models,
SEVERAL versions per kind may be stored: every generation/upload adds a
timestamped file, one of them is selected. ``size_m`` = physical edge
length (default 3 m); an empty list is the normal state — the client
falls back to its built-in procedural materials.

Three fields, three jobs — never one field for two of them:

    ID   (``kind``)  the machine key: file names, the ``terrain`` field,
                     the client contract, level_floors / room floor kinds /
                     blend ``toward``. Lowercase, no spaces, IMMUTABLE once
                     created, and it NEVER reaches a prompt.
    Name             free text with spaces, the only thing pickers show.
    Description      the one text that goes into the image prompt.

The ID is derived from the Name (``slug_for_name``) unless one is given —
that rule lives HERE, so the admin UI cannot grow a second one.

Storage: ``shared/surface_textures/`` — ONE namespace for every world (E5
Task 4, 2026-08-12). A ground material is not world-specific: there is
nothing about "worn asphalt" that one world would have to hide from the
next, and a per-world copy only meant generating the same texture again.
Deliberately NOT the terrain-type pattern (shared seed + world override):
no override layer, no merge, one library. World folders left over from
before are moved here once, on boot (``migrate_world_dirs_once`` — EVERY
world's folder, not just the one that happens to be open).

Files in that directory:

    <kind>_<ts>.jpg          — one file per version (uploads may be PNG/WebP)
    <kind>_<ts>.json         — sidecar: created_at, source, backend, prompt,
                               negative, size_m
    <kind>.jpg / <kind>.json — the legacy single-version store, stays valid
    selection.json           — {"<kind>": "<active filename>"} or, once a
                               kind is seasonal, {"<kind>": {"": "<file>",
                               "<season>": "<file>"}}

SEASONS (E2c, 2026-08-20). A kind's versions may be SPLIT BY SEASON: the same
``forest`` shows leaf litter in summer and snow in winter, and a room keeps
storing nothing but the kind. The split lives in ``selection.json`` — that
file already answers "which version of this kind is active", and a season only
makes the question more precise. Season names come from the world's
``game_seasons`` (matched case-insensitively, stored lowercased), the ``""``
slot is the seasonless fallback, and a kind with no season slot keeps the bare
string it always had. The resolution happens HERE, in ``texture_file``, so
every consumer — the client list, the scene payload, the admin preview — gets
one finished URL and never learns that seasons exist.

Without a selection entry the NEWEST version is active. Generation runs
through the normal image pipeline — use case ``surface_texture``,
serialized on the backend GPU channel like every other render — and the
result is converted to JPEG ≤ 1024²; the sidecar records HOW the texture
was made (backend + final prompt).
"""

import json
import os
import random
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import thumbnails
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso

logger = get_logger(__name__)

DEFAULT_SIZE_M = 3.0
TEXTURE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
PBR_MAP_NAMES: Tuple[str, ...] = ("basecolor", "normal", "orm", "height")
_MAPS_DIR = "maps"
_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
# Version-timestamp suffix: unix seconds (≥ 9 digits) — kinds themselves may
# contain digits/underscores, the length keeps the split unambiguous.
_TS_RE = re.compile(r"^(.+)_(\d{9,})$")
_SEL_FILE = "selection.json"
_BLENDS_FILE = "blends.json"
# Per-kind metadata: {kind: {name?, description?}} — see the module doc.
_KINDS_FILE = "kinds.json"

_lock = threading.Lock()
# Guards read-modify-write cycles on the library JSON files (kinds.json,
# blends.json, selection.json). Separate from ``_lock`` so metadata updates
# never contend with generation bookkeeping or directory swaps.
_meta_lock = threading.RLock()
_corrupt_log_lock = threading.Lock()
_corrupt_logged: Dict[Path, Any] = {}
# Running job keys "<kind>|<backend glob>" — generations of the SAME kind on
# DIFFERENT backends may run/queue concurrently (each serializes on its own
# GPU channel); only a double-click of the same kind+backend is rejected.
_generating: set = set()
# Version filenames currently estimating PBR maps (one slot per version file).
_generating_maps: set = set()


class SurfaceLibraryCorrupt(RuntimeError):
    """Raised when a surface-library JSON file exists on disk but cannot be
    parsed as a JSON object, blocking read-modify-write callers from
    overwriting it."""

    def __init__(self, path: Path, reason: str = "") -> None:
        self.path = Path(path)
        self.filename = self.path.name
        self.reason = reason
        super().__init__(
            f"surface library file is corrupt: {self.filename}; fix or restore it from git"
        )


def _dir(*, create: bool = False) -> Path:
    """THE one path source of this module — every reader and writer goes
    through it. Shared, not per-world (see the module doc). Read paths must
    not create it: a missing directory is the normal empty-library state."""
    from app.core.paths import get_shared_dir
    d = get_shared_dir() / "surface_textures"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def safe_kind(kind: str) -> str:
    """Normalized kind ('' = invalid) — lowercase, url/file-safe."""
    kind = (kind or "").strip().lower()
    return kind if _KIND_RE.match(kind) else ""


def slug_for_name(name: str) -> str:
    """The ID a name gets: lowercase, spaces → ``_``, everything the ID
    grammar does not allow dropped, ≤ 40 characters ('' = nothing usable
    left). THE one slugify of this feature — the admin UI sends the name and
    reads the resulting id back rather than deriving its own."""
    s = (name or "").strip().lower()
    # Accents first so "Fluß-Kies" keeps its letters instead of losing them.
    import unicodedata
    s = s.replace("ß", "ss")
    s = "".join(c for c in unicodedata.normalize("NFKD", s)
                if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40].rstrip("_")
    # The grammar wants a letter or digit up front.
    s = re.sub(r"^[^a-z0-9]+", "", s)
    return s if _KIND_RE.match(s) else ""


def unslug(kind: str) -> str:
    """An ID read back as words — ``dark_stone`` → ``dark stone``. Used
    wherever an ID would otherwise leak into human-facing text: a default
    name, and the last link of the prompt chain (a prompt must never carry
    an underscore from the ID)."""
    return re.sub(r"[_-]+", " ", (kind or "").strip()).strip()


def _stem_kind(stem: str) -> str:
    """Kind of a file stem: ``<kind>_<ts>`` (versioned) or ``<kind>``
    (legacy). '' when the stem is no valid kind."""
    m = _TS_RE.match(stem)
    return safe_kind(m.group(1) if m else stem)


def _sidecar_path(p: Path) -> Path:
    return p.with_suffix(".json")


def _read_meta(p: Path) -> Dict[str, Any]:
    sp = _sidecar_path(p)
    if sp.exists():
        try:
            meta = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                return meta
        except (OSError, ValueError):
            pass
    return {}


def _write_meta(p: Path, meta: Dict[str, Any]) -> None:
    target = _sidecar_path(p)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, indent=2, ensure_ascii=False)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _created_key(p: Path) -> float:
    meta = _read_meta(p)
    ts = meta.get("created_at") or ""
    if ts:
        from app.core.timeutils import parse_iso
        try:
            return parse_iso(ts).timestamp()
        except (TypeError, ValueError):
            pass
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _files_by_kind() -> Dict[str, List[Path]]:
    """All stored texture files grouped by kind, newest first per kind."""
    d = _dir()
    if not d.is_dir():
        return {}
    out: Dict[str, List[Path]] = {}
    for p in d.iterdir():
        if not p.is_file() or p.suffix.lower() not in TEXTURE_EXTS:
            continue
        kind = _stem_kind(p.stem)
        if kind:
            out.setdefault(kind, []).append(p)
    for kind in out:
        out[kind].sort(key=_created_key, reverse=True)
    return out


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write ``data`` as UTF-8 JSON via a same-directory temp file, fsync and atomic replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _log_corrupt_once(path: Path, reason: str) -> None:
    """Emit one ``logger.error`` per file and mtime so pure readers never spam."""
    try:
        st = path.stat()
        stamp: Any = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    key = path.resolve()
    with _corrupt_log_lock:
        if _corrupt_logged.get(key) == stamp:
            return
        _corrupt_logged[key] = stamp
    logger.error(
        "Corrupt surface library file %s (%s) — treating as empty for read",
        path,
        reason,
    )


def _clear_corrupt_log(path: Path) -> None:
    with _corrupt_log_lock:
        if _corrupt_logged:
            _corrupt_logged.pop(path.resolve(), None)


def _read_library_json(path: Path, *, strict: bool = False) -> Dict[str, Any]:
    """Read a surface-library JSON object from ``path``.

    A missing file is the normal empty state and returns ``{}``. When the file
    exists on disk but cannot be read or is not a JSON object, ``strict=True``
    raises ``SurfaceLibraryCorrupt`` so writers never overwrite it, while
    ``strict=False`` logs once per file+mtime and returns ``{}``."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        _clear_corrupt_log(path)
        return {}
    except (OSError, ValueError) as exc:
        if strict:
            raise SurfaceLibraryCorrupt(path, str(exc)) from exc
        _log_corrupt_once(path, str(exc))
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        if strict:
            raise SurfaceLibraryCorrupt(path, str(exc)) from exc
        _log_corrupt_once(path, str(exc))
        return {}
    if not isinstance(data, dict):
        reason = f"expected JSON object, got {type(data).__name__}"
        if strict:
            raise SurfaceLibraryCorrupt(path, reason)
        _log_corrupt_once(path, reason)
        return {}
    _clear_corrupt_log(path)
    return data


def _read_selection(*, strict: bool = False) -> Dict[str, Any]:
    return _read_library_json(_dir() / _SEL_FILE, strict=strict)


def _write_selection(sel: Dict[str, Any]) -> None:
    with _meta_lock:
        _atomic_write_json(_dir(create=True) / _SEL_FILE, sel)
    _surface_changed()


def _selection_slots(value: Any) -> Dict[str, str]:
    """ONE kind's selection as ``{season key: filename}`` with ``""`` = the
    seasonless default.

    Two stored shapes, one reading (E2c, 2026-08-20). A plain string is what
    every world holds today and stays the default pick::

        "grass": "grass_1784407246.jpg"

    A dict adds season slots beside it — the season NAMES come from the
    world's ``game_seasons``, and the ``""`` entry is the fallback the
    resolution drops back to::

        "deep_forest": {"": "deep_forest_1786831378.jpg",
                        "winter": "deep_forest_1786831520.jpg"}

    The file gallery per kind is unchanged; this only says which of its
    versions is active WHEN. Nothing is written in the dict shape until a
    season slot is set, so a library nobody tagged is byte-identical.
    """
    if isinstance(value, str):
        return {"": value} if value.strip() else {}
    if not isinstance(value, dict):
        return {}
    out: Dict[str, str] = {}
    for season, filename in value.items():
        if not isinstance(filename, str) or not filename.strip():
            continue
        out[str(season).strip().lower()] = filename.strip()
    return out


def _store_slots(slots: Dict[str, str]) -> Any:
    """The storage shape of one kind's slots — a bare string while only the
    seasonless default is set, so the file keeps looking exactly as it did."""
    clean = {k: v for k, v in slots.items() if v}
    if not clean:
        return ""
    if set(clean) == {""}:
        return clean[""]
    return dict(sorted(clean.items()))


def _pick_file(kind: str, filename: str) -> Optional[Path]:
    """A selected file name as a path — path-escape safe and of THIS kind."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    p = _dir() / filename
    return p if p.is_file() and p.suffix.lower() in TEXTURE_EXTS and _stem_kind(p.stem) == kind else None


def texture_file(kind: str) -> Optional[Path]:
    """The ACTIVE version of a kind: the selection entry when it points at an
    existing file, else the newest stored version (legacy files need no
    migration this way).

    SEASONS (E2c): when the kind has season slots, the one naming the world's
    current season wins and the seasonless entry is the fallback — so a room
    keeps storing nothing but the ``kind`` and still gets snow on the forest
    floor in winter. A library without season slots never reads the clock.
    """
    kind = safe_kind(kind)
    if not kind:
        return None
    slots = _selection_slots(_read_selection().get(kind))
    seasonal = [s for s in slots if s]
    if seasonal:
        from app.core.game_time import current_season_tokens
        now = current_season_tokens()
        for season in sorted(seasonal):
            if season in now:
                p = _pick_file(kind, slots[season])
                if p:
                    return p
    p = _pick_file(kind, slots.get("", ""))
    if p:
        return p
    files = _files_by_kind().get(kind) or []
    return files[0] if files else None


def base_texture_file(kind: str) -> Optional[Path]:
    """Resolve the seasonless selection or newest version without reading game time."""
    kind = safe_kind(kind)
    if not kind:
        return None
    slots = _selection_slots(_read_selection().get(kind))
    selected = _pick_file(kind, slots.get("", ""))
    if selected:
        return selected
    files = _files_by_kind().get(kind) or []
    return files[0] if files else None


def file_by_name(filename: str) -> Optional[Path]:
    """Resolve a served filename (path-escape safe, known extensions only)."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    p = _dir() / filename
    if not p.is_file() or p.suffix.lower() not in TEXTURE_EXTS:
        return None
    return p if _stem_kind(p.stem) else None


def _version_by_stem(stem: str) -> Optional[Path]:
    """Resolve an existing version file from its stem (path-escape safe)."""
    if not isinstance(stem, str) or not stem or "/" in stem or "\\" in stem or ".." in stem:
        return None
    if not _stem_kind(stem):
        return None
    d = _dir()
    if not d.is_dir():
        return None
    for ext in (".jpg", ".png", ".webp", ".jpeg"):
        candidate = d / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    for p in d.iterdir():
        if p.is_file() and p.suffix.lower() in TEXTURE_EXTS and p.stem == stem:
            return p
    return None


def version_maps(filename: str) -> Dict[str, Path]:
    """Existing PBR map files for a stored version filename, in contract order."""
    fname = filename.name if isinstance(filename, Path) else str(filename or "")
    p = file_by_name(fname)
    if p is None:
        return {}
    mdir = _dir() / _MAPS_DIR / p.stem
    if not mdir.is_dir():
        return {}
    return {m: mdir / f"{m}.png" for m in PBR_MAP_NAMES if (mdir / f"{m}.png").is_file()}


def maps_file(stem: str, name: str) -> Optional[Path]:
    """Safe resolver for ``GET /assets/surface-textures/maps/{stem}/{name}``.

    ``stem`` must match an existing version file in the library and ``name``
    must be one of ``PBR_MAP_NAMES``."""
    if not isinstance(stem, str) or not isinstance(name, str):
        return None
    if "/" in stem or "\\" in stem or ".." in stem:
        return None
    if "/" in name or "\\" in name or ".." in name:
        return None
    if name not in PBR_MAP_NAMES:
        return None
    ver = _version_by_stem(stem)
    if ver is None:
        return None
    maps_root = (_dir() / _MAPS_DIR).resolve()
    target = (maps_root / ver.stem / f"{name}.png").resolve()
    if not target.is_relative_to(maps_root) or not target.is_file():
        return None
    return target


def _store_version_maps(stem: str, normalized: Dict[str, bytes]) -> None:
    """Write ``{basecolor,normal,orm,height}.png`` into a temp dir and rename atomically."""
    maps_root = _dir(create=True) / _MAPS_DIR
    maps_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(dir=str(maps_root), prefix=f".{stem}.", suffix=".tmp"))
    try:
        for m in PBR_MAP_NAMES:
            (tmp_dir / f"{m}.png").write_bytes(normalized[m])
        target_dir = maps_root / stem
        with _lock:
            if not target_dir.exists():
                os.replace(tmp_dir, target_dir)
            else:
                old_dir = Path(tempfile.mkdtemp(dir=str(maps_root), prefix=f".{stem}.old.", suffix=".tmp"))
                old_dir.rmdir()
                os.replace(target_dir, old_dir)
                try:
                    os.replace(tmp_dir, target_dir)
                except BaseException:
                    if not target_dir.exists() and old_dir.exists():
                        os.replace(old_dir, target_dir)
                    raise
                finally:
                    shutil.rmtree(old_dir, ignore_errors=True)
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _remove_maps_dir(stem: str) -> None:
    mdir = _dir() / _MAPS_DIR / stem
    if mdir.is_dir():
        shutil.rmtree(mdir, ignore_errors=True)


def texture_size_m(path: Path) -> float:
    """Return the physical edge length from a sidecar, or the library default."""
    try:
        v = float(_read_meta(path).get("size_m"))
        return v if v > 0 else DEFAULT_SIZE_M
    except (TypeError, ValueError):
        return DEFAULT_SIZE_M


def set_size_m(kind: str, size_m: float, filename: str = "") -> bool:
    """Persist the physical edge length on ONE version's sidecar (default:
    the active one) — a property of the image (what area it depicts)."""
    kind = safe_kind(kind)
    if not kind:
        return False
    p = (file_by_name(filename) if filename else texture_file(kind))
    if not p or _stem_kind(p.stem) != kind:
        return False
    try:
        size_m = float(size_m)
    except (TypeError, ValueError):
        return False
    if size_m <= 0 or size_m > 100:
        return False
    meta = _read_meta(p)
    if abs(size_m - DEFAULT_SIZE_M) < 1e-9:
        meta.pop("size_m", None)
    else:
        meta["size_m"] = round(size_m, 2)
    if meta:
        _write_meta(p, meta)
    else:
        _sidecar_path(p).unlink(missing_ok=True)
    _surface_changed()
    return True


def select_texture(kind: str, filename: str, season: str = "") -> bool:
    """Make ``filename`` the active version of its kind.

    ``season`` targets ONE season slot instead of the seasonless default
    (E2c) — the name as the world spells it, stored lowercased and matched
    case-insensitively against the current season. Passing an EMPTY
    ``filename`` with a season clears that slot, which is how a kind stops
    being seasonal; the seasonless slot cannot be cleared this way, because a
    kind without one falls back to its newest version and that is a different
    statement.
    """
    kind = safe_kind(kind)
    if not kind:
        return False
    slot = str(season or "").strip().lower()
    with _meta_lock:
        sel = _read_selection(strict=True)
        slots = _selection_slots(sel.get(kind))
        if not str(filename or "").strip() and slot:
            if slot not in slots:
                return False
            slots.pop(slot)
        else:
            p = file_by_name(filename)
            if not p or _stem_kind(p.stem) != kind:
                return False
            slots[slot] = p.name
        stored = _store_slots(slots)
        if stored:
            sel[kind] = stored
        else:
            sel.pop(kind, None)
        _write_selection(sel)
    return True


def selection_slots(kind: str) -> Dict[str, str]:
    """One kind's active files by season slot (``""`` = the seasonless
    default) — what the admin strip marks its versions with."""
    return _selection_slots(_read_selection().get(safe_kind(kind)))


# ── Blend compositions (AV3D-13 v2) ─────────────────────────────────────
# A library entry may be a COMPOSITION instead of a texture: a zone
# gradient toward a neighbor kind ("coast" = water → sand → whatever the
# other neighbors are). The client mixes generically — a new ground look
# is a new entry, never a client change. One JSON file holds all blends;
# a blend WINS over texture files of the same kind in the client list.

def _read_blends(*, strict: bool = False) -> Dict[str, Dict[str, Any]]:
    data = _read_library_json(_dir() / _BLENDS_FILE, strict=strict)
    return {k: v for k, v in data.items()
            if safe_kind(k) and isinstance(v, dict)}


def _write_blends(blends: Dict[str, Dict[str, Any]]) -> None:
    with _meta_lock:
        _atomic_write_json(_dir(create=True) / _BLENDS_FILE, blends)
    _surface_changed()


def sanitize_blend(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist + coerce a blend definition (contract → schnittstellen-3d
    „Oberflächen-Bibliothek"): ``toward`` = the neighbor kind the gradient
    runs to, ``zones`` from the toward edge (each {kind, until 0..1};
    ascending; the last zone may omit ``until`` = rest; kind "neighbor" =
    the dominant non-toward neighbor), ``noise`` = border fraying."""
    if not isinstance(raw, dict):
        return None
    toward = safe_kind(str(raw.get("toward") or ""))
    if not toward:
        return None
    zones_in = raw.get("zones")
    if not isinstance(zones_in, list) or not zones_in or len(zones_in) > 8:
        return None
    zones: List[Dict[str, Any]] = []
    last_until = 0.0
    for i, z in enumerate(zones_in):
        if not isinstance(z, dict):
            return None
        zk = str(z.get("kind") or "").strip().lower()
        if zk != "neighbor":
            zk = safe_kind(zk)
        if not zk:
            return None
        entry: Dict[str, Any] = {"kind": zk}
        if "until" in z and z.get("until") is not None:
            try:
                u = round(float(z["until"]), 3)
            except (TypeError, ValueError):
                return None
            if not (last_until < u <= 1.0):
                return None
            last_until = u
            entry["until"] = u
        elif i != len(zones_in) - 1:
            return None  # only the LAST zone may omit until
        zones.append(entry)
    out: Dict[str, Any] = {"toward": toward, "zones": zones}
    noise = raw.get("noise")
    if noise is not None:
        try:
            n = round(float(noise), 3)
        except (TypeError, ValueError):
            return None
        if 0 <= n <= 0.5:
            out["noise"] = n
    return out


def get_blends() -> Dict[str, Dict[str, Any]]:
    return _read_blends()


def set_blend(kind: str, blend: Any) -> Optional[Dict[str, Any]]:
    """Create/replace a composition entry. None on invalid input."""
    kind = safe_kind(kind)
    clean = sanitize_blend(blend)
    if not kind or clean is None:
        return None
    with _meta_lock:
        blends = _read_blends(strict=True)
        blends[kind] = clean
        _write_blends(blends)
    return clean


def delete_blend(kind: str) -> bool:
    kind = safe_kind(kind)
    if not kind:
        return False
    with _meta_lock:
        blends = _read_blends(strict=True)
        if kind not in blends:
            return False
        blends.pop(kind)
        _write_blends(blends)
    return True


def list_textures() -> List[Dict[str, Any]]:
    """CLIENT list — one entry per kind, the ACTIVE version:
    {kind, name, filename, url, size_m, size}.

    ``name`` travels with it so every picker in the admin and both renderers
    can show words instead of an id; what they STORE is still the id."""
    blends = _read_blends()
    meta = _read_kind_meta()
    out: List[Dict[str, Any]] = []

    def _name(kind: str) -> str:
        return ((meta.get(kind) or {}).get("name") or "").strip() or unslug(kind)

    def _material(kind: str) -> Optional[Dict[str, Any]]:
        return (meta.get(kind) or {}).get("material") or None

    for kind in sorted(set(_files_by_kind()) | set(blends)):
        entry: Dict[str, Any]
        if kind in blends:
            # A composition wins over texture files of the same kind.
            entry = {"kind": kind, "name": _name(kind), "blend": blends[kind]}
        else:
            p = texture_file(kind)
            if not p:
                continue
            vmaps = version_maps(p.name)
            has_full_maps = all(m in vmaps for m in PBR_MAP_NAMES)
            mode = effective_pbr_mode(kind, has_full_maps)
            entry = {
                "kind": kind,
                "name": _name(kind),
                "filename": p.name,
                "url": (f"/assets/surface-textures/maps/{p.stem}/basecolor"
                        if mode == "full" else f"/assets/surface-textures/{p.name}"),
                "size_m": texture_size_m(p),
                "size": p.stat().st_size,
            }
            if mode in ("relief", "full"):
                entry["maps"] = {
                    m: f"/assets/surface-textures/maps/{p.stem}/{m}"
                    for m in ("normal", "orm", "height")
                }
                entry["pbr"] = mode
        mat = _material(kind)
        if mat:
            entry["material"] = mat
        out.append(entry)
    return out


def library_kinds() -> set:
    """Every kind the library knows — texture files and compositions alike.

    The disk-reading half of the terrain resolution; the deciding half is
    ``resolve_terrain_kind`` and stays pure. Callers that compose a payload
    read this ONCE and hand the set down (the composer computes, the route
    loads — same split as the model metas).

    Deliberately NOT ``_files_by_kind()``: that sorts every version of every
    kind by created_at and therefore opens one sidecar per file. The ids alone
    need one directory scan, and this runs on the worldmap poll."""
    kinds = set(_read_blends())
    d = _dir()
    if d.is_dir():
        for p in d.iterdir():
            if not p.is_file() or p.suffix.lower() not in TEXTURE_EXTS:
                continue
            kind = _stem_kind(p.stem)
            if kind:
                kinds.add(kind)
    return kinds


_surface_sig_lock = threading.Lock()
_surface_sig_cache = None


def surface_lib_sig() -> str:
    """Hash recognised kinds, including blends, on every 5-second TTL expiry."""
    import hashlib
    global _surface_sig_cache
    with _surface_sig_lock:
        now = time.monotonic()
        directory = _dir()
        cached = _surface_sig_cache
        if cached is not None and cached[0] == directory and now < cached[1]:
            return cached[2]
        signature = hashlib.sha1(
            json.dumps(sorted(library_kinds())).encode("utf-8")).hexdigest()
        _surface_sig_cache = (directory, now + 5, signature)
        return signature


def resolve_terrain_kind(terrain: Any, known) -> str:
    """The library kind a location's ``terrain`` field names — '' when it
    names none.

    THE one place this mapping happens (plan-grundflaeche.md § 5). It used to
    live in the 3D client (``tiles.ts surfaceKindOf``) and therefore only
    reached the world map, while the detail scene got its plate kind from the
    server — two ways, two results. The rule itself is unchanged: lowercase
    and trim, then ask the library. A miss is '' and never a guess: the
    renderers keep their procedural ground for it, and the editor marks it.
    """
    raw = str(terrain or "").strip().lower()
    return raw if raw and raw in set(known or ()) else ""


def admin_list() -> List[Dict[str, Any]]:
    """Admin listing — ALL versions per kind (newest first) incl. HOW each
    was made: [{kind, name, description, versions: [{filename, url, size_m,
    created_at, source, backend, prompt, negative, active, seasons}]}].

    ``active`` is the version that renders RIGHT NOW (season resolved);
    ``seasons`` are the season slots this version is selected for, ``[""]``
    being the seasonless default (E2c). The two together are what the strip
    draws: which file the world is showing, and which slots each file holds."""
    out = []
    by_kind = _files_by_kind()
    kmeta = _read_kind_meta()
    sel = _read_selection()
    for kind in sorted(by_kind):
        active = texture_file(kind)
        slots = _selection_slots(sel.get(kind))
        versions = []
        for p in by_kind[kind]:
            meta = _read_meta(p)
            vmaps = version_maps(p.name)
            versions.append({
                "filename": p.name,
                "url": f"/assets/surface-textures/{p.name}",
                "size_m": texture_size_m(p),
                "created_at": meta.get("created_at", ""),
                "source": meta.get("source", ""),
                "backend": meta.get("backend", ""),
                "prompt": meta.get("prompt", ""),
                "negative": meta.get("negative", ""),
                "active": bool(active and p.name == active.name),
                "seasons": sorted(s for s, f in slots.items() if f == p.name),
                "maps": list(vmaps.keys()),
                "pbr": meta.get("pbr") or None,
                "pbr_error": meta.get("pbr_error", ""),
            })
        entry = kmeta.get(kind) or {}
        clean_mat = sanitize_material(entry.get("material"))
        cls = (clean_mat or {}).get("class") or "matte"
        raw_pbr = str(entry.get("pbr") or "").strip().lower()
        out.append({"kind": kind, "name": entry.get("name", ""),
                    "description": entry.get("description", ""),
                    "material": entry.get("material") or None,
                    "pbr_mode": raw_pbr if raw_pbr in PBR_MODES else DEFAULT_PBR_MODE,
                    "pbr_forced_off": cls in PBR_OFF_CLASSES,
                    "versions": versions})
    return out


def delete_texture(kind: str, filename: str = "") -> bool:
    """Remove ONE version (+ sidecar) by filename, or ALL versions of the
    kind when ``filename`` is empty. Deleting the active version moves the
    selection to the newest remaining one."""
    kind = safe_kind(kind)
    if not kind:
        return False
    with _meta_lock:
        if filename:
            p = file_by_name(filename)
            if not p or _stem_kind(p.stem) != kind:
                return False
            targets = [p]
        else:
            targets = _files_by_kind().get(kind) or []
            if not targets:
                return False
        # Validate selection.json before unlinking any version files so a
        # corrupt registry blocks the delete cleanly without partial loss.
        sel = _read_selection(strict=True)
        thumbnails.forget_sources(targets)
        for p in targets:
            p.unlink()
            _sidecar_path(p).unlink(missing_ok=True)
            _remove_maps_dir(p.stem)
        # Every slot that pointed at a deleted file goes with it (E2c: a kind may
        # hold one pick per season, so this is a sweep, not one key) — what is left
        # falls back to the newest remaining version.
        if kind in sel:
            slots = {s: f for s, f in _selection_slots(sel[kind]).items()
                     if (_dir() / f).exists()}
            stored = _store_slots(slots)
            if stored != sel[kind]:
                if stored:
                    sel[kind] = stored
                else:
                    sel.pop(kind)
                _write_selection(sel)
    _surface_changed()
    return True


def _new_path(kind: str, ext: str) -> Path:
    """Fresh timestamped target file; bumps the timestamp on a collision."""
    d = _dir(create=True)
    ts = int(time.time())
    while True:
        p = d / f"{kind}_{ts}{ext}"
        if not p.exists():
            return p
        ts += 1


def save_uploaded(kind: str = "", contents: bytes = b"", *,
                  name: str = "") -> Dict[str, Any]:
    """Store an uploaded texture as a NEW version (magic-byte sniffed) and
    select it — existing versions stay. Like a generation, an upload may
    create the kind: without an id one is derived from the name, and name +
    description are seeded."""
    kind = safe_kind(kind) or slug_for_name(name)
    if not kind:
        return {"ok": False, "error": "bad_kind"}
    if len(contents) > 10 * 1024 * 1024:
        return {"ok": False, "error": "too_large"}
    if contents[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif contents[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif contents[:4] == b"RIFF" and contents[8:12] == b"WEBP":
        ext = ".webp"
    else:
        return {"ok": False, "error": "not_an_image"}
    with _meta_lock:
        _read_kind_meta(strict=True)
        _read_selection(strict=True)
        ensure_kind_meta(kind, name=name)
        p = _new_path(kind, ext)
        p.write_bytes(contents)
        _write_meta(p, {"created_at": utc_now_iso(), "source": "uploaded"})
        select_texture(kind, p.name)
    _surface_changed()
    return {"ok": True, "kind": kind, "filename": p.name}


# Subject phrases per kind — the visual character of the material, which the
# generic "<kind> ground material" wording completely failed to convey (gray
# swatches on every backend). The vocabulary stays OPEN: unknown kinds get
# the generic fallback and the phrase is editable in the tab anyway.
SURFACE_SUBJECTS: Dict[str, str] = {
    "water": "calm water surface with gentle ripples and small waves, natural blue-green tones",
    "road": "worn gray asphalt with fine grain, subtle cracks and faint tire marks",
    "grass": "dense short lawn grass, natural fresh green blades",
    "sand": "fine beach sand with slight wind ripples, warm beige tones",
    "rock": "rough natural stone with fissures and mineral speckles",
    "gravel": "small mixed gravel pebbles densely packed, varied gray-brown tones",
    "dirt": "dry brown earth with small stones, cracks and fine soil texture",
    "snow": "fresh untouched snow with fine sparkling crystals",
    "forest": "forest floor of brown leaf litter, moss patches and small twigs",
    # Indoor level-plate floor (the 3D client tiles storey plates with the
    # active "floor" texture; floor_source was withdrawn 2026-07-19).
    "floor": "smooth wooden plank flooring with natural grain and subtle wear",
    # Interior wall surface for the room shell (plan-room-props.md): the
    # client skins walls derived from the room geometry with this kind.
    "wall": "smooth plastered interior wall with fine even texture, neutral warm off-white tone",
}


def _read_kind_meta(*, strict: bool = False) -> Dict[str, Dict[str, Any]]:
    data = _read_library_json(_dir() / _KINDS_FILE, strict=strict)
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def get_kind_meta() -> Dict[str, Dict[str, Any]]:
    """Per-kind display metadata (see _KINDS_FILE)."""
    return _read_kind_meta()


# ── Material class (plan-water-rendering.md, Teil A) ────────────────────
# A kind may say HOW it is lit, not just what it looks like. Water is not
# recognised by its colour but by what it reflects and how it moves, and a
# colour map on a matte material delivers neither. The class rides with the
# kind (kinds.json) and goes to BOTH renderers via /assets/surface-textures.
#
# Only WATER needed a shader, and only because it MOVES. Everything else the
# standard material can already do — a class is then just the right numbers
# under a name somebody can pick:
#
#   water   moving ripples, low roughness, sky reflection   (shader)
#   ice     the same surface standing still                 (shader, speed 0)
#   gloss   polished floor, wet cobbles, tiles, metal        (plain material)
#   glow    neon, lava, crystals — the texture EMITS         (plain material)
#
# No separate "metal" class: gloss carries `metalness`, and a metal floor is a
# gloss with that dial up. One class fewer to maintain, the same reach.
SURFACE_CLASSES = ("matte", "water", "ice", "gloss", "glow")
PBR_MODES = ("off", "relief", "full")
DEFAULT_PBR_MODE = "relief"
PBR_OFF_CLASSES = ("water", "ice", "glow")
# name -> (min, max, default). The default is the generic one; a class may
# override it below.
_MATERIAL_RANGES: Dict[str, Any] = {
    "map_strength": (0.0, 1.0, 0.75),
    "wave_m": (0.2, 20.0, 1.6),
    "speed": (0.0, 2.0, 0.25),
    # Two speeds, not one (user finding 2026-08-23: "the water flows too fast
    # and the flow direction is not clearly recognisable"). A lake
    # counter-scrolls its two ripple layers, so they cancel and the net motion
    # reads slow; a river sends both downstream, where the very same number
    # reads several times faster. `speed` stays the STILL-water metres per
    # second, `flow_speed` is what a surface with a flow direction uses — the
    # shader picks between them per pixel (scene-render materials.ts).
    #
    # 0.08 -> 0.15 on the follow-up finding 2026-08-23 ("the river now moves too
    # slowly"): 0.08 read as a standing river once the ripple was pointed the
    # right way. 0.15 -> 0.5 by user decision 2026-08-25, which drops the older
    # premise that the flowing dial must stay under the still 0.25: the two
    # downstream layers now add ON TOP of a number already twice the lake's.
    # It stays the KIND's number — a single area may override it
    # (``terrain._sanitize_water`` ``flow_speed_m_s``), which the renderer
    # carries as the LENGTH of its flow attribute.
    "flow_speed": (0.0, 2.0, 0.5),
    "sky_mix": (0.0, 1.0, 0.55),
    "roughness": (0.0, 1.0, 0.08),
    "metalness": (0.0, 1.0, 0.05),
    "glow": (0.0, 5.0, 1.0),
}
# Which numbers a class actually carries — everything else is dropped, so a
# spec never claims a dial its class ignores.
_CLASS_FIELDS: Dict[str, tuple] = {
    "water": ("map_strength", "wave_m", "speed", "flow_speed", "sky_mix",
              "roughness"),
    "ice": ("map_strength", "wave_m", "speed", "flow_speed", "sky_mix",
            "roughness"),
    "gloss": ("map_strength", "roughness", "metalness"),
    "glow": ("map_strength", "glow"),
}
# Where a class wants something other than the generic default. Ice is water
# standing still: no flow, a longer swell, more sky and a fainter texture.
_CLASS_DEFAULTS: Dict[str, Dict[str, float]] = {
    "ice": {"speed": 0.0, "flow_speed": 0.0, "wave_m": 4.0, "sky_mix": 0.7,
            "roughness": 0.05, "map_strength": 0.6},
    "gloss": {"roughness": 0.25, "metalness": 0.05, "map_strength": 1.0},
    "glow": {"map_strength": 1.0, "glow": 1.0},
}
_HEX_RE = re.compile(r"^#[0-9a-f]{6}$")


def sanitize_material(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist + clamp a material declaration. None = no declaration (the
    kind renders matte, exactly as before). An unknown class falls back to
    matte rather than failing — a client must never meet a class it cannot
    draw."""
    if not isinstance(raw, dict):
        return None
    cls = str(raw.get("class") or "").strip().lower()
    if cls not in SURFACE_CLASSES:
        cls = "matte"
    if cls == "matte":
        return None      # the default needs no entry
    out: Dict[str, Any] = {"class": cls}
    tint = str(raw.get("tint") or "").strip().lower()
    if _HEX_RE.match(tint):
        out["tint"] = tint
    overrides = _CLASS_DEFAULTS.get(cls) or {}
    for key in _CLASS_FIELDS.get(cls) or ():
        lo, hi, generic = _MATERIAL_RANGES[key]
        default = overrides.get(key, generic)
        try:
            v = float(raw.get(key, default))
        except (TypeError, ValueError):
            v = default
        out[key] = round(min(max(v, lo), hi), 4)
    return out


def _write_kind_meta(data: Dict[str, Dict[str, Any]]) -> None:
    with _meta_lock:
        _atomic_write_json(_dir(create=True) / _KINDS_FILE, data)
    _surface_changed()


def _kind_metalness(kind: str) -> float:
    """Return the kind's sanitized material metalness (0.0 when matte/unset)."""
    mat = (_read_kind_meta().get(safe_kind(kind)) or {}).get("material")
    clean = sanitize_material(mat)
    if clean and "metalness" in clean:
        return float(clean["metalness"])
    return 0.0


def _repack_kind_metalness(kind: str, metalness: float) -> bool:
    """Rewrite ORM blue channel for every stored version of ``kind`` that has maps."""
    from app.core.pbr_maps import repack_orm_metalness
    touched = False
    for p in _files_by_kind().get(kind) or ():
        orm_path = version_maps(p.name).get("orm")
        if orm_path is None or not orm_path.is_file():
            continue
        repacked = repack_orm_metalness(orm_path.read_bytes(), metalness)
        fd, tmp_name = tempfile.mkstemp(dir=str(orm_path.parent), prefix=".orm.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(repacked)
            os.replace(tmp, orm_path)
            touched = True
        finally:
            tmp.unlink(missing_ok=True)
    return touched


def pbr_mode(kind: str) -> str:
    """Return the stored PBR mode of ``kind`` (missing or invalid -> ``DEFAULT_PBR_MODE``)."""
    k = safe_kind(kind)
    if not k:
        return DEFAULT_PBR_MODE
    raw = str((_read_kind_meta().get(k) or {}).get("pbr") or "").strip().lower()
    return raw if raw in PBR_MODES else DEFAULT_PBR_MODE


def effective_pbr_mode(kind: str, has_maps: bool) -> str:
    """Return the effective PBR mode delivered to clients ('off' without maps or for water/ice/glow)."""
    if not has_maps:
        return "off"
    k = safe_kind(kind)
    entry = (_read_kind_meta().get(k) or {}) if k else {}
    clean_mat = sanitize_material(entry.get("material"))
    cls = (clean_mat or {}).get("class") or "matte"
    if cls in PBR_OFF_CLASSES:
        return "off"
    raw = str(entry.get("pbr") or "").strip().lower()
    return raw if raw in PBR_MODES else DEFAULT_PBR_MODE


def set_kind_meta(kind: str, *, name: Any = None, description: Any = None,
                  material: Any = None, pbr: Any = None) -> Optional[Dict[str, Any]]:
    """Set a kind's name (free text, spaces welcome), its description, its
    material class and/or its PBR mode. None leaves a field untouched, '' clears
    it. None result = invalid kind; invalid pbr raises ValueError.

    The ID is not settable here — it is in file names and in world data, so
    renaming it would be a data migration, not an edit."""
    k = safe_kind(kind)
    if not k:
        return None
    pbr_clean: Optional[str] = None
    if pbr is not None:
        if not isinstance(pbr, str):
            raise ValueError(f"invalid pbr mode: {pbr!r}")
        raw_pbr = pbr.strip().lower()
        if raw_pbr and raw_pbr not in PBR_MODES:
            raise ValueError(f"invalid pbr mode: {pbr!r}")
        pbr_clean = "" if (not raw_pbr or raw_pbr == DEFAULT_PBR_MODE) else raw_pbr
    with _meta_lock:
        data = _read_kind_meta(strict=True)
        entry = dict(data.get(k) or {})
        prev_material = sanitize_material(entry.get("material"))
        material_changed = False
        new_metalness = 0.0
        if material is not None:
            clean = sanitize_material(material)
            material_changed = clean != prev_material
            new_metalness = float((clean or {}).get("metalness", 0.0))
            if clean:
                entry["material"] = clean
            else:
                entry.pop("material", None)   # matte = no entry
        if pbr_clean is not None:
            if pbr_clean:
                entry["pbr"] = pbr_clean
            else:
                entry.pop("pbr", None)        # relief = no entry
        for key, val in (("name", name), ("description", description)):
            if val is None:
                continue
            v = str(val).strip()
            if v:
                entry[key] = v[:400]
            else:
                entry.pop(key, None)
        if entry:
            data[k] = entry
        else:
            data.pop(k, None)
        _write_kind_meta(data)
        repacked = material_changed and _repack_kind_metalness(k, new_metalness)
    if repacked:
        _surface_changed()
    return {"kind": k, **entry}


def ensure_kind_meta(kind: str, *, name: str = "",
                     description: str = "") -> Dict[str, str]:
    """Seed name and description when a kind is created, and return them.

    This is where the curated wording lands: in the FIELD, not in a runtime
    fallback that silently outranks what the admin typed. What stands in the
    description is what gets sent — that is the whole point of the split.
    Existing entries are never overwritten."""
    k = safe_kind(kind)
    if not k:
        return {}
    with _meta_lock:
        data = _read_kind_meta(strict=True)
        entry = dict(data.get(k) or {})
        if not entry.get("name"):
            entry["name"] = (name or "").strip()[:400] or unslug(k)
        if not entry.get("description"):
            seed = (description or "").strip() or SURFACE_SUBJECTS.get(k, "")
            entry["description"] = (seed or entry["name"])[:400]
        if entry != (data.get(k) or {}):
            data[k] = entry
            _write_kind_meta(data)
    return entry


def _handover_dir(src: Path) -> Dict[str, Any]:
    """Hand ONE leftover ``<world>/surface_textures/`` folder to the shared
    library (E5 Task 4, 2026-08-12). Returns {} when there is nothing to do.

    Textures stopped being per-world, so the world folder hands its contents
    over — images, sidecars, ``kinds.json``, ``selection.json`` and
    ``blends.json`` alike, each by its file name.

    Collision rule: the SHARED file wins. A name the library already has is
    NOT overwritten — it may be the version another world already handed
    over, and replacing it would silently swap a texture that world data
    points at. The world copy stays where it is and gets a warning, which
    also keeps the old directory around as the evidence. An emptied
    directory is removed.

    The three registry files travel as FILES too, they are not merged. So a
    world that migrates SECOND keeps its ``kinds.json``/``selection.json``/
    ``blends.json`` — its texture files still arrive, and ``migrate_kind_meta_once``
    re-seeds names and descriptions for them from the curated map. Merging
    two libraries' metadata is a manual job, not something a boot hook should
    decide behind the user's back; the warning names the folder to look at.
    """
    if not src.is_dir():
        return {}
    entries = sorted(p for p in src.iterdir() if p.is_file())
    if not entries:
        if not any(src.iterdir()):
            src.rmdir()   # nothing but an empty leftover directory
        return {}
    with _meta_lock:
        dst = _dir(create=True)
        moved = kept = 0
        for p in entries:
            target = dst / p.name
            if target.exists():
                logger.warning(
                    "Surface texture %s already exists in the shared library — "
                    "the world copy in %s stays put and is ignored", p.name, src)
                kept += 1
                continue
            shutil.move(str(p), str(target))
            moved += 1
    if not any(src.iterdir()):
        src.rmdir()
    if not moved and not kept:
        return {}
    return {"moved": moved, "kept_in_world": kept, "from": str(src)}


def migrate_world_dirs_once() -> Dict[str, Any]:
    """Sweep EVERY world folder for a leftover ``surface_textures/`` and hand
    it to the shared library. Returns {} when there was nothing to do.

    The boot hook used to look at the ACTIVE world only, and that stranded
    the others (finding B9): booting a world that never had a folder migrated
    nothing at all, while ``worlds/<other>/surface_textures/`` kept all its
    files and the shared library stayed empty — the 3D client then drew
    untextured ground in a world whose textures were sitting right there on
    disk. A handover is a one-time repair of a storage layout, so it has to
    cover the storage, not the session.

    The worlds root is the PARENT of the active world's storage dir —
    ``paths`` exposes no root of its own, and ``--storage /somewhere`` is a
    legal way to open a world, so it is derived and never hardcoded. Every
    direct subdirectory is a candidate; the active world is always among
    them, even when the parent cannot be listed. Only FILES move, and only
    out of ``<candidate>/surface_textures/`` — nothing else in a world folder
    is touched (``world.db`` above all).

    A variant looks at itself only: its base may lie beside it, and a variant
    never writes there.
    """
    from app.core import variant
    from app.core.paths import get_storage_dir
    active = get_storage_dir().resolve()
    shared = _dir().resolve()
    worlds = [active]
    try:
        for p in [] if variant.is_variant() else sorted(active.parent.iterdir()):
            if not p.is_dir():
                continue          # stray files in the worlds root
            rp = p.resolve()
            if rp != active and rp not in worlds:
                worlds.append(rp)
    except OSError as e:
        logger.warning("worlds root %s not readable: %s", active.parent, e)

    moved = kept = 0
    touched: List[str] = []
    for world in worlds:
        src = world / "surface_textures"
        if src.resolve() == shared:
            continue              # the library itself is not a leftover
        stats = _handover_dir(src)
        if not stats:
            continue
        moved += int(stats.get("moved") or 0)
        kept += int(stats.get("kept_in_world") or 0)
        touched.append(str(src))
    if not touched:
        return {}
    return {"moved": moved, "kept_in_world": kept, "worlds": touched}


def migrate_kind_meta_once() -> Dict[str, int]:
    """Carry ``kinds.json`` over to name + description (2026-07-28).

    ``subject`` becomes ``description``, and every kind that had none gets
    one written out — curated wording, else the name, else the id as words.
    That is the point of the migration: the curated map stops being a
    RUNTIME fallback (which silently outranked the field), so a kind that
    relied on it must carry the text itself or its generation result would
    change. Names are filled the same way, so the pickers read as words at
    once.

    Idempotent BY CONTENT, not by a flag: a kind whose entry already carries
    name and description and no ``subject`` is left alone, and a run that
    changes nothing writes nothing and returns {}. It used to be guarded by
    the world setting ``world.migration.surface_kind_meta_v2``, which stopped
    working the moment the library became shared — a per-world flag would let
    every world re-run the migration over the same file (E5 Task 4). The
    stats count the kinds actually touched.
    """
    with _meta_lock:
        try:
            data = _read_kind_meta(strict=True)
        except SurfaceLibraryCorrupt as exc:
            logger.error(
                "Surface kind-meta migration skipped — corrupt library file %s (%s)",
                exc.path,
                exc.reason or exc,
            )
            return {}
        # Kinds with files or blends but no meta entry at all also need seeding —
        # they used to live entirely off the curated map.
        known = set(data) | set(_files_by_kind()) | set(_read_blends())
        renamed = seeded_desc = seeded_name = touched = 0
        for kind in sorted(known):
            if not safe_kind(kind):
                continue
            before = data.get(kind) or {}
            entry = dict(before)
            subject = str(entry.pop("subject", "") or "").strip()
            if subject and not entry.get("description"):
                entry["description"] = subject
                renamed += 1
            if not entry.get("name"):
                entry["name"] = unslug(kind)
                seeded_name += 1
            if not entry.get("description"):
                # Deliberately NOT the name — this writes out what the kind
                # produced BEFORE, and the old runtime chain never looked at the
                # name. A kind whose text was poor keeps its poor text, now
                # visible in an editable field instead of hidden in a fallback.
                # (`ensure_kind_meta` does use the name: a NEW kind has no
                # previous result to preserve.)
                entry["description"] = (SURFACE_SUBJECTS.get(kind)
                                        or f"the surface of {unslug(kind)} seen straight from above")
                seeded_desc += 1
            if entry != before:
                touched += 1
            data[kind] = entry
        if not touched:
            return {}
        _write_kind_meta(data)
    return {"kinds": touched, "subject_renamed": renamed,
            "description_seeded": seeded_desc, "name_seeded": seeded_name}


def kind_name(kind: str) -> str:
    """What a picker shows for an ID — the name, else the ID as words."""
    k = (kind or "").strip().lower()
    return ((_read_kind_meta().get(k) or {}).get("name") or "").strip() or unslug(k)


def surface_description(kind: str) -> str:
    """The text that goes into the image prompt: description → name → the ID
    read back as words. The ID itself never reaches a prompt — an underscore
    in a subject phrase is a defect, not a wording choice."""
    k = (kind or "").strip().lower()
    if not k:
        return "a natural ground surface"
    entry = _read_kind_meta().get(k) or {}
    return ((entry.get("description") or "").strip()
            or (entry.get("name") or "").strip()
            or f"the surface of {unslug(k)} seen straight from above")


def compose_prompt(kind: str, backend) -> Dict[str, str]:
    """Final prompt + negative for a kind on a backend — use-case style
    (``surface_texture``, per image family) plus the per-kind subject
    phrase. The dialog shows exactly this and may edit it (final-prompt
    rule); ``style`` is returned separately so the UI can recompose per
    kind."""
    from app.core import config as _cfg
    from app.core.prompt_compose import compose as _compose
    ucp = _cfg.resolve_use_case_style(
        "surface_texture",
        backend_model=getattr(backend, "model", "") or "",
        backend_family=getattr(backend, "image_family", ""))
    subject = surface_description(kind)
    # Composition (slot/append, negation guard, negative merge) belongs to
    # prompt_compose; the return SHAPE stays, the dialog recomposes per kind
    # from `style` + its own subject field.
    composed = _compose(use_case="surface_texture", subject=subject,
                        backend=backend)
    return {
        "style": (ucp.get("prompt_style") or "").strip(),
        "prompt": composed.prompt,
        "negative": composed.negative,
    }


def _gen_key(kind: str, backend_glob: str) -> str:
    return f"{kind}|{(backend_glob or '').strip().lower()}"


def is_pending(kind: str = "") -> List[str]:
    """KINDS with at least one running generation (any backend)."""
    with _lock:
        kinds = sorted({k.split("|", 1)[0] for k in _generating})
    return kinds if not kind else ([kind] if kind in kinds else [])


def maps_pending(kind: str = "") -> List[str]:
    """Version filenames currently estimating PBR maps (optionally filtered by kind)."""
    with _lock:
        files = sorted(_generating_maps)
    if not kind:
        return files
    k = safe_kind(kind)
    if not k:
        return []
    return [f for f in files if _stem_kind(Path(f).stem) == k]


def _error_text(exc: BaseException) -> str:
    """Prefer the underlying BackendFailedError text (preserving GatewayJobFailed)
    when run_routed ends in a follow-up NoRouteError."""
    from app.imagegen.base import BackendFailedError
    cur: Optional[BaseException] = exc
    seen: set = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, BackendFailedError):
            return str(cur) or type(cur).__name__
        cur = cur.__cause__ or cur.__context__
    return str(exc) or type(exc).__name__


def _generate_maps(kind: str, p: Path, backend_glob: str = "") -> Dict[str, Any]:
    """Estimate and store PBR maps for one version file ``p``."""
    from app.core.pbr_maps import normalize_set
    from app.core.task_queue import get_task_queue
    from app.imagegen.service import get_image_service

    task_id = ""
    try:
        task_id = get_task_queue().track_start(
            "surface_material", f"Surface PBR maps: {kind} ({p.name})", start_running=True)
    except Exception:
        task_id = ""

    error = ""
    try:
        if not p.is_file():
            raise FileNotFoundError(f"Texture version not found: {p.name}")
        raw_image = p.read_bytes()
        raw_maps, used_backend = get_image_service().estimate_material(
            raw_image, backend_glob=backend_glob
        )
        normal_conv = str(getattr(used_backend, "normal_convention", "opengl") or "opengl").strip().lower()
        target_size = int(getattr(used_backend, "material_resolution", 1024) or 1024)
        metalness = _kind_metalness(kind)
        normalized = normalize_set(
            raw_maps,
            normal_convention=normal_conv,
            metalness=metalness,
            size=target_size,
        )
        _store_version_maps(p.stem, normalized)
        meta = _read_meta(p)
        meta.pop("pbr_error", None)
        meta["pbr"] = {
            "backend": used_backend.name,
            "created_at": utc_now_iso(),
            "source_normal_convention": normal_conv,
            "maps": list(PBR_MAP_NAMES),
        }
        _write_meta(p, meta)
        _surface_changed()
        logger.info("Surface PBR maps %s (%s): stored via %s", kind, p.name, used_backend.name)
        return {"ok": True, "filename": p.name, "backend": used_backend.name}
    except Exception as exc:
        error = _error_text(exc)
        logger.error("Surface PBR maps %s (%s) failed: %s", kind, p.name, error)
        if p.is_file():
            meta = _read_meta(p)
            meta["pbr_error"] = error
            _write_meta(p, meta)
            _surface_changed()
        return {"ok": False, "error": error}
    finally:
        if task_id:
            try:
                get_task_queue().track_finish(task_id, error=error)
            except Exception:
                pass


def trigger_maps(kind: str, filename: str = "", backend_glob: str = "") -> str:
    """Start PBR map estimation in a background thread for one version of ``kind``.

    Returns ``""`` when ``kind`` or ``filename`` is invalid, ``"busy"`` when
    already running for that version, else the normalized ``kind``."""
    k = safe_kind(kind)
    if not k:
        return ""
    fname = (filename or "").strip()
    if fname:
        p = file_by_name(fname)
        if p is None or _stem_kind(p.stem) != k:
            return ""
    else:
        try:
            p = texture_file(k)
        except Exception:
            p = None
        if p is None:
            p = base_texture_file(k)
        if p is None:
            return ""
    target_name = p.name
    with _lock:
        if target_name in _generating_maps:
            return "busy"
        _generating_maps.add(target_name)

    def _run() -> None:
        try:
            _generate_maps(k, p, backend_glob)
        finally:
            with _lock:
                _generating_maps.discard(target_name)

    threading.Thread(target=_run, daemon=True).start()
    return k


def _generate(kind: str, backend_glob: str, prompt: str, negative: str) -> Dict[str, Any]:
    """Blocking generation on a worker thread — routed through ``surface_texture``
    (or ``resolve_spec`` with no fallback for an explicit ``backend_glob``) and
    serialized on the backend queue channel. Adds a NEW version and selects it;
    when ``surface_material`` has a configured routing chain, estimates PBR maps
    inline afterwards."""
    from app.imagegen.routing import chain_for, resolve_spec, route_meta, run_routed
    from app.imagegen.service import get_image_service

    svc = get_image_service()
    primary = None
    if backend_glob.strip():
        _, primary = resolve_spec("surface_texture", backend_glob, pool=svc.pool)
        if primary is None:
            logger.warning("Surface texture %s: backend '%s' unavailable — no automatic fallback",
                           kind, backend_glob)
            return {"ok": False, "error": f"backend '{backend_glob}' is unavailable"}

    from app.core.task_queue import get_task_queue
    task_id = ""
    try:
        task_id = get_task_queue().track_start(
            "surface_texture", f"Surface texture: {kind}", start_running=True)
    except Exception:
        task_id = ""

    custom_prompt = (prompt or "").strip()
    custom_negative = (negative or "").strip()
    seed = random.randint(1, 2**31 - 1)
    used_prompts: Dict[str, str] = {"prompt": custom_prompt, "negative": custom_negative}

    def _render(b):
        if custom_prompt:
            p_text = custom_prompt
            n_text = custom_negative or compose_prompt(kind, b)["negative"]
        else:
            composed = compose_prompt(kind, b)
            p_text = composed["prompt"]
            n_text = custom_negative or composed["negative"]
        used_prompts["prompt"] = p_text
        used_prompts["negative"] = n_text
        params: Dict[str, Any] = {
            "width": 1024, "height": 1024,
            "seed": seed,
            "occasion": "surface_texture",
        }
        _log_meta = {"agent_name": f"Surface {kind}", "original_prompt": p_text,
                     "auto_enhance": False,
                     "compose": {"use_case": "surface_texture",
                                 "settings_applied": True}}

        def _op(bb):
            return svc.run_on_backend_channel(
                bb,
                lambda: bb.generate(p_text, n_text, params, log_meta=_log_meta),
                task_type="surface_texture", agent_name="system",
                label=f"Surface texture: {kind}")

        return svc.run_on_backend(b, _op)

    error = ""
    out: Optional[Path] = None
    try:
        if primary is not None:
            (images, used_backend), route = _render(primary), None
        else:
            (images, used_backend), route = run_routed("surface_texture", _render, pool=svc.pool)
        if not images:
            error = "empty backend result"
            return {"ok": False, "error": error}

        # Contract: JPEG preferred, ≤ 1024² — convert whatever came back.
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(images[0])).convert("RGB")
        if max(img.size) > 1024:
            img.thumbnail((1024, 1024))
        out = _new_path(kind, ".jpg")
        img.save(out, "JPEG", quality=90)
        _write_meta(out, {
            "created_at": utc_now_iso(),
            "source": "generated",
            "backend": used_backend.name,
            "prompt": used_prompts["prompt"],
            "negative": used_prompts["negative"],
            **route_meta(route),
        })
        select_texture(kind, out.name)
        logger.info("Surface texture %s: %s (%d bytes, backend %s)",
                    kind, out.name, out.stat().st_size, used_backend.name)
    except Exception as e:
        error = _error_text(e)
        logger.error("Surface texture %s failed: %s", kind, error)
        return {"ok": False, "error": error}
    finally:
        if task_id:
            try:
                get_task_queue().track_finish(task_id, error=error)
            except Exception:
                pass

    if out is not None and chain_for("surface_material"):
        with _lock:
            already = out.name in _generating_maps
            if not already:
                _generating_maps.add(out.name)
        if not already:
            try:
                _generate_maps(kind, out)
            finally:
                with _lock:
                    _generating_maps.discard(out.name)
    return {"ok": True, "filename": out.name if out is not None else ""}


def trigger_generation(kind: str = "", *, name: str = "",
                       description: str = "", backend_glob: str = "",
                       prompt: str = "", negative: str = "") -> str:
    """Start a texture generation in the background and return the ID it runs
    for ('' = nothing usable, 'busy' = already running).

    The ID comes from ``kind`` when one is given, else from the name — the
    caller may send just a name and read the id back. Name and description
    are seeded on first use, so a fresh kind carries its own prompt text
    instead of leaning on a runtime fallback.

    Different backends for the same kind run concurrently (each queues on its
    own GPU channel); only THIS kind+backend combination is refused while it
    is still running (double-click guard)."""
    kind = safe_kind(kind) or slug_for_name(name)
    if not kind:
        return ""
    with _meta_lock:
        _read_kind_meta(strict=True)
        _read_selection(strict=True)
        ensure_kind_meta(kind, name=name, description=description)
    key = _gen_key(kind, backend_glob)
    with _lock:
        if key in _generating:
            return "busy"
        _generating.add(key)

    def _run() -> None:
        try:
            _generate(kind, backend_glob, prompt, negative)
        finally:
            with _lock:
                _generating.discard(key)

    threading.Thread(target=_run, daemon=True).start()
    return kind


def _surface_changed() -> None:
    """Announce a completed surface library write."""
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())
