"""Content Marketplace routes — catalog fetch, pack install, publish.

Multi-catalog: `content_marketplace.catalogs` is a list of
`{name, url, auth_token, enabled}` entries; `url` names a repository whose
RELEASES hold the packs (`app/core/marketplace_store.py` — no git). Each
catalog has its own on-disk cache under
`worlds/<w>/.cache/content_catalog_<slug>.json`.

A pack download streams into a temp file in that same `.cache` dir, capped at
`content_marketplace.max_pack_mb` — nothing is buffered in RAM.

Auth: if `auth_token` is set, it is sent as the `Authorization` header on
catalog and download requests. A bare token is prepended with `token `
(works for GitHub PATs and Forgejo); an already-prefixed value
(`Bearer xyz`, `token xyz`) is passed through 1:1.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import (APIRouter, Depends, File, Form, HTTPException, Query,
                     Request, Response, UploadFile)

from app.core import config, write_gate
from app.core.auth_dependency import require_admin
from app.core.log import get_logger
from app.core.marketplace_publish import (BulkJobRunning, build_upload, get_job,
                                          start_bulk)
from app.core.marketplace_store import CatalogRepo, MarketplaceError, fetch_catalog
from app.core.marketplace_store import publish as store_publish
from app.core.paths import get_storage_dir
from app.core.upload_limits import read_upload_capped
from app.core.variant_gate import AgeRefused

logger = get_logger("content_packs")

router = APIRouter(prefix="/api/content", tags=["marketplace"],
                   dependencies=[Depends(require_admin)])

SUPPORTED_TYPES = {"character", "item", "item_bundle", "rule", "states", "location", "prop",
                   "collection", "skill_package", "quest", "story"}

# Pack types that install EXECUTABLE CODE — the UI must show a trust
# confirmation and the install runs the package's Python on the next skill
# load. Content packs above are pure data and never enter this set.
CODE_PACK_TYPES = {"skill_package"}

_inflight_catalog: Dict[str, float] = {}

# Download cap for a single pack. The schema default in
# `config_schema.SECTIONS["content_marketplace"]["fields"]["max_pack_mb"]`
# mirrors these three numbers — keep them in sync.
DEFAULT_MAX_PACK_MB = 500
MIN_MAX_PACK_MB = 1
MAX_MAX_PACK_MB = 4096


# ── Config / catalog selection ────────────────────────────────────────────

def _cfg() -> Dict[str, Any]:
    return config.get("content_marketplace", {}) or {}


def _max_pack_mb() -> int:
    """Configured pack-size cap in MB (`content_marketplace.max_pack_mb`).

    Unset, empty or unparsable falls back to the schema default; anything
    else is clamped into [MIN_MAX_PACK_MB, MAX_MAX_PACK_MB] so a typo in the
    config can neither disable the cap nor make every install fail.
    """
    raw = _cfg().get("max_pack_mb")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_MAX_PACK_MB
    try:
        mb = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_MAX_PACK_MB
    return max(MIN_MAX_PACK_MB, min(MAX_MAX_PACK_MB, mb))


def _slugify(name: str) -> str:
    """Stable on-disk slug derived from the catalog name."""
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip()).strip("_") or "default"
    return s.lower()[:60]


def _list_catalogs() -> List[Dict[str, Any]]:
    """Return enabled catalog entries with `_id` (slug) added."""
    raw = _cfg().get("catalogs") or []
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        if entry.get("enabled") is False:
            continue
        url = (entry.get("url") or "").strip()
        if not url:
            continue
        name = (entry.get("name") or url).strip()
        out.append({
            "_id": _slugify(name),
            "name": name,
            "url": url,
            "auth_token": entry.get("auth_token") or "",
        })
    return out


def _resolve_catalog(catalog_id: Optional[str]) -> Optional[Dict[str, Any]]:
    catalogs = _list_catalogs()
    if not catalogs:
        return None
    if not catalog_id:
        return catalogs[0]
    for c in catalogs:
        if c["_id"] == catalog_id:
            return c
    return None


def _auth_header(token: str) -> Dict[str, str]:
    token = (token or "").strip()
    if not token:
        return {}
    lower = token.lower()
    if lower.startswith("bearer ") or lower.startswith("token "):
        value = token
    else:
        value = f"token {token}"
    return {"Authorization": value}


# ── Cache ────────────────────────────────────────────────────────────────

def _cache_dir() -> Path:
    """`worlds/<w>/.cache` — the catalog caches and the download temp files."""
    p = get_storage_dir() / ".cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _cache_path(slug: str) -> Path:
    return _cache_dir() / f"content_catalog_{slug}.json"


def _read_cache(slug: str) -> Optional[Dict[str, Any]]:
    p = _cache_path(slug)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("catalog cache parse failed (%s): %s", slug, e)
        return None


def _write_cache(slug: str, data: Dict[str, Any]) -> None:
    try:
        _cache_path(slug).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    except Exception as e:
        logger.warning("catalog cache write failed (%s): %s", slug, e)


# ── HTTP ─────────────────────────────────────────────────────────────────

def _catalog_repo(catalog: Dict[str, Any]) -> CatalogRepo:
    """The catalog's repository on its Git host (releases storage, see
    ``app/core/marketplace_store.py``). A URL that names no repository is a
    ``ValueError`` — the routes map it to a 400."""
    try:
        return CatalogRepo.from_url(catalog["url"], catalog["auth_token"])
    except MarketplaceError as e:
        raise ValueError(str(e))


def _mb_label(nbytes: int) -> str:
    """Render a byte cap as MB for an error message — whole numbers stay
    whole, a sub-MB test limit still prints something readable."""
    mb = nbytes / (1024 * 1024)
    return str(int(mb)) if mb >= 1 and float(mb).is_integer() else f"{mb:.3g}"


async def _download(url: str, headers: Dict[str, str], *,
                    max_bytes: Optional[int] = None) -> Path:
    """Stream-download a pack to DISK and return the temp file's path.

    The pack is never held in RAM: it goes chunk-by-chunk into a unique temp
    file under the world's `.cache` dir, and the size cap is checked while
    streaming, so an oversized download is aborted instead of being buffered
    first. The caller OWNS the returned path and must unlink it in a
    `finally`; every failure inside here cleans up its own partial file.

    `max_bytes` overrides the configured cap (`content_marketplace.max_pack_mb`).
    """
    limit = int(max_bytes) if max_bytes is not None else _max_pack_mb() * 1024 * 1024
    fd, tmp_name = tempfile.mkstemp(prefix="pack_", suffix=".zip.part",
                                    dir=str(_cache_dir()))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True,
                                         headers=headers) as client:
                async with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > limit:
                            raise ValueError(
                                f"pack exceeds the {_mb_label(limit)} MB limit "
                                "(content_marketplace.max_pack_mb)")
                        fh.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _is_fresh(cached: Dict[str, Any], ttl_minutes: int) -> bool:
    if ttl_minutes <= 0:
        return False
    fetched = cached.get("_fetched_at") or 0
    return (time.time() - float(fetched)) < (ttl_minutes * 60)


def _thumbnail_url(catalog_id: str, pack: Dict[str, Any]) -> str:
    """Where the browser loads a pack's thumbnail: through THIS server, which
    holds the catalog token (it never reaches the browser) and caches the file.
    The asset name rides along so the URL changes with the content — the
    browser may then keep it for a day without ever showing an old picture."""
    thumb = pack.get("thumbnail") or {}
    if not thumb.get("download_url"):
        return ""
    from urllib.parse import urlencode
    return "/api/content/thumbnail?" + urlencode(
        {"catalog_id": catalog_id, "pack_id": pack.get("id") or "",
         "asset": thumb.get("asset") or ""})


def _sweep_thumb_cache(catalog_id: str, packs: List[Dict[str, Any]]) -> None:
    """Drop cached thumbnails no pack of the freshly fetched catalog names —
    every republish with new content leaves one behind otherwise."""
    d = _cache_dir() / "content_thumbs" / catalog_id
    if not d.is_dir():
        return
    keep = {str((p.get("thumbnail") or {}).get("asset") or "") for p in packs}
    for f in d.iterdir():
        if f.is_file() and f.name not in keep:
            f.unlink(missing_ok=True)


def _annotate(cached: Dict[str, Any], stale: bool, catalog: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(cached)
    packs = []
    for pack in cached.get("packs") or []:
        pack = dict(pack)
        url = _thumbnail_url(catalog["_id"], pack)
        if url:
            pack["thumbnail_url"] = url
            pack["preview_image"] = url
        packs.append(pack)
    out["packs"] = packs
    out["stale"] = stale
    out["catalog_id"] = catalog["_id"]
    out["catalog_name"] = catalog["name"]
    return out


# ── Endpoints ────────────────────────────────────────────────────────────

@router.get("/catalogs")
def list_catalogs() -> Dict[str, Any]:
    """List configured catalogs (id, name, url, host_limit = the host's
    per-file limit in bytes, 0 when the URL names no repository) — no auth
    tokens leak out."""
    def limit(c: Dict[str, Any]) -> int:
        try:
            return _catalog_repo(c).host_limit
        except ValueError:
            return 0
    return {
        "catalogs": [
            {"id": c["_id"], "name": c["name"], "url": c["url"], "host_limit": limit(c)}
            for c in _list_catalogs()
        ],
    }


@router.get("/catalog")
async def get_catalog(
    catalog_id: str = Query("", description="catalog id from /catalogs; empty = first enabled"),
    force: bool = Query(False),
) -> Dict[str, Any]:
    """Return one catalog. Cached unless `force=true` or the TTL has expired."""
    catalog = _resolve_catalog(catalog_id)
    if not catalog:
        return {"packs": [], "configured": False, "stale": False, "catalog_id": "", "catalog_name": ""}

    slug = catalog["_id"]
    url = catalog["url"]
    ttl = int(_cfg().get("cache_ttl_minutes") or 60)

    cached = _read_cache(slug)
    if not force and cached and cached.get("source_url") == url and _is_fresh(cached, ttl):
        cached["configured"] = True
        return _annotate(cached, stale=False, catalog=catalog)

    try:
        if url in _inflight_catalog and (time.time() - _inflight_catalog[url]) < 5:
            if cached:
                cached["configured"] = True
                return _annotate(cached, stale=True, catalog=catalog)
        _inflight_catalog[url] = time.time()
        data = await asyncio.to_thread(fetch_catalog, _catalog_repo(catalog))
        data["_fetched_at"] = time.time()
        data["source_url"] = url
        data["configured"] = True
        _write_cache(slug, data)
        _sweep_thumb_cache(slug, data.get("packs") or [])
        return _annotate(data, stale=False, catalog=catalog)
    except Exception as e:
        logger.warning("catalog fetch failed (%s): %s", slug, e)
        if cached:
            cached["configured"] = True
            return _annotate(cached, stale=True, catalog=catalog)
        raise HTTPException(status_code=502, detail=f"catalog fetch failed: {e}")
    finally:
        _inflight_catalog.pop(url, None)


async def _refresh_catalog_cache(catalog: Dict[str, Any]) -> Dict[str, Any]:
    """Load the catalog fresh, write its cache and return it (raises MarketplaceError)."""
    fresh = await asyncio.to_thread(fetch_catalog, _catalog_repo(catalog))
    fresh.update({"_fetched_at": time.time(), "source_url": catalog["url"], "configured": True})
    _write_cache(catalog["_id"], fresh)
    return fresh


async def _download_catalog_pack(catalog: Dict[str, Any], pack_id: str,
                                 pack: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Path]:
    """(pack entry, downloaded temp file) of pack_id. A pack the cached catalog does not name, or whose file
    answers 404 (a replaced pack's old file is swept once no catalog cache can still name it), makes the catalog
    load fresh ONCE and the pack resolve again. The caller owns the temp file."""
    headers = _auth_header(catalog["auth_token"])
    if pack and (pack.get("download_url") or "").strip():
        try:
            return pack, await _download(pack["download_url"].strip(), headers)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise
    fresh = await _refresh_catalog_cache(catalog)
    pack = _find_pack(fresh, pack_id)
    if not pack or not (pack.get("download_url") or "").strip():
        raise HTTPException(status_code=404, detail=f"pack '{pack_id}' is not in the catalog")
    return pack, await _download(pack["download_url"].strip(), headers)


#: Packs fetch_pack_bytes downloaded lately: (catalog id, pack id) -> (monotonic time, pack entry, bytes). The quest
#: import dialog asks for the same pack up to three times (preview, suggestion, import) - one download serves them.
_PACK_BYTES_CACHE: "OrderedDict[Tuple[str, str], Tuple[float, Dict[str, Any], bytes]]" = OrderedDict()
_PACK_BYTES_TTL_S = 600.0
_PACK_BYTES_MAX = 3
_pack_bytes_lock = threading.Lock()


def _cached_pack_bytes(key: Tuple[str, str]) -> Optional[Tuple[Dict[str, Any], bytes]]:
    with _pack_bytes_lock:
        hit = _PACK_BYTES_CACHE.get(key)
        if hit is None:
            return None
        if time.monotonic() - hit[0] > _PACK_BYTES_TTL_S:
            _PACK_BYTES_CACHE.pop(key, None)
            return None
        _PACK_BYTES_CACHE.move_to_end(key)
        return hit[1], hit[2]


def _remember_pack_bytes(key: Tuple[str, str], pack: Dict[str, Any], blob: bytes) -> None:
    with _pack_bytes_lock:
        _PACK_BYTES_CACHE[key] = (time.monotonic(), pack, blob)
        _PACK_BYTES_CACHE.move_to_end(key)
        while len(_PACK_BYTES_CACHE) > _PACK_BYTES_MAX:
            _PACK_BYTES_CACHE.popitem(last=False)


async def fetch_pack_bytes(catalog_id: str, pack_id: str) -> Tuple[Dict[str, Any], bytes]:
    """(pack entry, ZIP bytes) of a pack of a loaded catalog - downloaded, checksum-verified and read back, for an
    importer that needs a decision before it installs (the quest/story binding dialog). A stale catalog cache is
    loaded fresh once (_download_catalog_pack); the bytes are kept _PACK_BYTES_TTL_S seconds for the dialog's next
    request, as long as the cached catalog names the same checksum. Raises HTTPException."""
    catalog = _resolve_catalog(catalog_id)
    if not catalog:
        raise HTTPException(status_code=400, detail="no catalog configured")
    cached = _read_cache(catalog["_id"])
    if not cached:
        raise HTTPException(status_code=409, detail="catalog not loaded — fetch /api/content/catalog first")
    key = (catalog["_id"], pack_id)
    pack = _find_pack(cached, pack_id)
    hit = _cached_pack_bytes(key)
    if hit is not None and (pack is None or pack.get("checksum_sha256") == hit[0].get("checksum_sha256")):
        return hit
    tmp: Optional[Path] = None
    try:
        pack, tmp = await _download_catalog_pack(catalog, pack_id, pack)
        _verify_checksum(tmp, (pack.get("checksum_sha256") or ""))
        _assert_readable_zip(tmp)
        blob = tmp.read_bytes()
        _remember_pack_bytes(key, pack, blob)
        return pack, blob
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"download failed: {e}")
    except MarketplaceError as e:
        raise HTTPException(status_code=502, detail=f"catalog refresh failed: {e}")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

def _find_pack(catalog_data: Dict[str, Any], pack_id: str) -> Optional[Dict[str, Any]]:
    for p in catalog_data.get("packs") or []:
        if p.get("id") == pack_id:
            return p
    return None


def _verify_checksum(path: Path, expected: str) -> None:
    """Hash a downloaded pack from disk, in chunks — the file is never read
    into RAM as a whole just to check it."""
    if not expected:
        return
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    actual = h.hexdigest()
    if actual.lower() != expected.strip().lower():
        raise ValueError(
            f"checksum mismatch: pack rejected (expected {expected[:12]}…, got {actual[:12]}…)"
        )


def _assert_readable_zip(path: Path) -> None:
    """A truncated or non-ZIP download must fail as a clean 400, not deep
    inside an importer. Only the central directory is read — from the file,
    not from a copy in memory."""
    import zipfile as _zip
    try:
        with _zip.ZipFile(path) as zf:
            if not zf.namelist():
                raise ValueError("pack ZIP is empty")
    except _zip.BadZipFile as e:
        raise ValueError(f"invalid pack ZIP: {e}")


def _install_downloaded(pack_type: str, path: Path, *, overwrite: bool = False,
                        mode: str = "full", intro: str = "") -> Dict[str, Any]:
    """Install a pack that was streamed to disk by `_download`.

    Every importer under `app.core.content_io` / `character_io` takes the ZIP
    as `bytes` — that is the shared contract with the upload/import routes,
    which hand them an `UploadFile` body — so the archive is read back here,
    at the last possible moment. Everything that can reject the pack (the
    size cap, the checksum, the ZIP structure) has already run against the
    FILE by then, so a bad or oversized download never reaches RAM.
    """
    _assert_readable_zip(path)
    return _dispatch_install(pack_type, path.read_bytes(), overwrite=overwrite,
                             mode=mode, intro=intro)


def _dispatch_install(pack_type: str, content: bytes,
                      *, overwrite: bool = False,
                      mode: str = "full", intro: str = "") -> Dict[str, Any]:
    """Route the ZIP to the matching importer based on `pack_type`.

    Marketplace installs always land in the active world, never in the
    shared/ baseline that ships with the repo — otherwise a `git pull` can
    collide with previously installed packs. Users can promote an item/rule
    to shared manually via the "Move to shared" button if they want to.

    `overwrite` reaches every importer that knows the concept. Two do not:
    `states` merges by id anyway (`replace_all=False`), and the LOCATION
    importer has no overwrite at all — it always creates a new location, so a
    second install duplicates it (see the note in `_install_collection_selected`).

    `mode`/`intro` are the character import's two modes ("full" clone vs
    "fresh" re-initialize) and are ignored by every other pack type. A
    marketplace character pack IS a character export ZIP — same manifest, same
    old-world history inside — so the marketplace path offers exactly the same
    choice the local ZIP import does.
    """
    if pack_type == "character":
        from app.core.character_io import import_character_from_zip
        return import_character_from_zip(content, overwrite=overwrite,
                                         mode=mode, intro_text=intro)
    if pack_type == "item":
        from app.core.content_io import import_item_from_zip
        return import_item_from_zip(content, target="world", overwrite=overwrite)
    if pack_type == "item_bundle":
        from app.core.content_io import import_bundle_from_zip
        return import_bundle_from_zip(content, target="world", overwrite=overwrite)
    if pack_type == "rule":
        from app.core.content_io import import_rule_from_zip
        return import_rule_from_zip(content, target="world", overwrite=overwrite)
    if pack_type == "states":
        from app.core.content_io import import_states_from_zip
        return import_states_from_zip(content, replace_all=False)
    if pack_type == "location":
        from app.core.content_io import import_location_from_zip
        return import_location_from_zip(content)
    if pack_type == "prop":
        from app.core.content_io import import_prop_from_zip
        return import_prop_from_zip(content, overwrite=overwrite)
    if pack_type in ("quest", "story"):
        # A one-click install only when nothing needs binding; otherwise the
        # refusal sends the admin to the binding dialog (quest stage 5).
        from app.core.quest_packs import ImportRefused, install_without_binding
        try:
            return install_without_binding(content)
        except ImportRefused as e:
            raise ValueError("; ".join(str(i.get("message")) for i in e.issues)) from e
    if pack_type == "collection":
        return _install_collection(content, overwrite=overwrite,
                                   mode=mode, intro=intro)
    if pack_type == "skill_package":
        from app.core.skill_package_io import install_skill_package_from_zip
        result = install_skill_package_from_zip(content, overwrite=True)
        # Activate immediately: rescan packages + rebuild the skill set so
        # the new verbs/templates/fragments are live without a restart.
        try:
            from app.core.dependencies import get_skill_manager
            get_skill_manager().reload_skills()
        except Exception as e:
            logger.warning("skill package installed but reload failed: %s", e)
            result["reload_error"] = str(e)
        return result
    raise ValueError(f"unsupported pack type: {pack_type!r}")


def _install_collection(content: bytes, *, overwrite: bool = False,
                        mode: str = "full", intro: str = "") -> Dict[str, Any]:
    """Install every sub-pack of a collection ZIP (marketplace path).

    Collection layout:
        manifest.json    {version:1, type:"collection", name, contents:[
                            {type, name, file:"packs/...zip"}, ...
                         ]}
        packs/<file>.zip — each is a regular pack of its declared type.

    The whole collection is one pack here, so there is no selection —
    otherwise identical to the generic import path below.

    `mode`/`intro` apply collection-wide to the CHARACTER sub-packs only; a
    collection may mix a character with items, and only the character importer
    knows the concept.
    """
    return _install_collection_selected(content, selected_ids=None,
                                        overwrite=overwrite,
                                        mode=mode, intro=intro)


@router.post("/install")
async def install_pack(request: Request) -> Dict[str, Any]:
    """Body: `{"pack_id": "...", "catalog_id": "..."}` — download from the
    catalog and install via the matching importer. Verifies checksum.

    Character packs accept the same two modes the local ZIP import offers
    (`mode`: "full" | "fresh", plus `intro` for fresh) and an `overwrite` flag
    — a marketplace character pack is a character export ZIP and carries the
    character's history in ITS world, so re-initializing has to be offered
    here too.
    """
    body = await request.json()
    pack_id = (body.get("pack_id") or "").strip()
    catalog_id = (body.get("catalog_id") or "").strip()
    overwrite = bool(body.get("overwrite"))
    mode = (body.get("mode") or "full").strip().lower()
    intro = (body.get("intro") or "").strip()
    if not pack_id:
        raise HTTPException(status_code=400, detail="pack_id required")

    catalog = _resolve_catalog(catalog_id)
    if not catalog:
        raise HTTPException(status_code=400, detail="no catalog configured")
    cached = _read_cache(catalog["_id"])
    if not cached:
        raise HTTPException(status_code=409, detail="catalog not loaded — fetch /api/content/catalog first")
    pack = _find_pack(cached, pack_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"pack '{pack_id}' not in catalog")
    pack_type = pack.get("type") or ""
    if pack_type not in SUPPORTED_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported pack type: {pack_type!r}")
    # Executable packages need an explicit trust confirmation from the admin
    # (the body must carry confirm_code=true) — installing runs their code.
    if pack_type in CODE_PACK_TYPES and not bool(body.get("confirm_code")):
        raise HTTPException(
            status_code=428,
            detail="skill_package installs executable code — resend with confirm_code=true")
    download_url = (pack.get("download_url") or "").strip()
    if not download_url:
        raise HTTPException(status_code=400, detail="pack has no download_url")

    tmp: Optional[Path] = None
    try:
        pack, tmp = await _download_catalog_pack(catalog, pack_id, pack)
        _verify_checksum(tmp, (pack.get("checksum_sha256") or ""))
        async with write_gate.writing_async():
            result = _install_downloaded(pack_type, tmp, overwrite=overwrite,
                                         mode=mode, intro=intro)
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except AgeRefused:
        raise       # 422 in the reader's language, app/server.py
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"download failed: {e}")
    except MarketplaceError as e:
        raise HTTPException(status_code=502, detail=f"catalog refresh failed: {e}")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

    return {
        "status": "success",
        "pack_id": pack_id,
        "pack_type": pack_type,
        "pack_name": pack.get("name") or pack_id,
        "catalog_id": catalog["_id"],
        "result": result,
    }


@router.post("/install_url")
async def install_pack_url(request: Request) -> Dict[str, Any]:
    """Install a one-off pack from any URL. Gated by `allow_install_url`.

    Body: `{"url", "sha256", "type", "auth_token"?}`. If `auth_token` is
    given, it overrides any per-catalog token. Character packs additionally
    accept `overwrite`, `mode` ("full" | "fresh") and `intro`.
    """
    if not bool(_cfg().get("allow_install_url")):
        raise HTTPException(
            status_code=403,
            detail="ad-hoc URL install disabled — enable in content_marketplace settings",
        )
    body = await request.json()
    url = (body.get("url") or "").strip()
    sha = (body.get("sha256") or "").strip()
    pack_type = (body.get("type") or "").strip()
    token = (body.get("auth_token") or "").strip()
    overwrite = bool(body.get("overwrite"))
    mode = (body.get("mode") or "full").strip().lower()
    intro = (body.get("intro") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url required")
    if pack_type not in SUPPORTED_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported pack type: {pack_type!r}")
    # Same trust confirmation the catalog path enforces — an ad-hoc URL is the
    # LEAST trustworthy source of the three, so it must not be the one entry
    # that installs executable code without being asked (SEC-9).
    if pack_type in CODE_PACK_TYPES and not bool(body.get("confirm_code")):
        raise HTTPException(
            status_code=428,
            detail="skill_package installs executable code — resend with confirm_code=true")

    headers = _auth_header(token)
    tmp: Optional[Path] = None
    try:
        tmp = await _download(url, headers)
        _verify_checksum(tmp, sha)
        async with write_gate.writing_async():
            result = _install_downloaded(pack_type, tmp, overwrite=overwrite,
                                         mode=mode, intro=intro)
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except AgeRefused:
        raise       # 422 in the reader's language, app/server.py
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"download failed: {e}")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

    return {"status": "success", "pack_type": pack_type, "result": result}


def _archive_declared_type(content: bytes) -> str:
    """The pack type the ARCHIVE itself declares, or "" when undecidable.

    Content packs carry `manifest.json` with a `type` (a character export has
    `character_name` instead); a skill package has no manifest.json at all but
    a `plugin.yaml` at its root (`skill_package_io._package_root`). Never
    raises — an unreadable archive simply declares nothing and the importer
    produces the real error.
    """
    import zipfile as _zip
    try:
        zf = _zip.ZipFile(io.BytesIO(content))
    except Exception:
        return ""
    try:
        names = zf.namelist()
        if "manifest.json" in names:
            try:
                m = json.loads(zf.read("manifest.json"))
            except Exception:
                return ""
            if not isinstance(m, dict):
                return ""
            return str(m.get("type")
                       or ("character" if m.get("character_name") else "") or "")
        tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
        if "plugin.yaml" in names:
            return "skill_package"
        if len(tops) == 1 and f"{next(iter(tops))}/plugin.yaml" in names:
            return "skill_package"
    except Exception:
        return ""
    finally:
        zf.close()
    return ""


@router.post("/install_upload")
async def install_pack_upload(
    file: UploadFile = File(...),
    pack_type: str = Query(..., description="character / item / item_bundle / rule / states / location / prop"),
    overwrite: bool = Query(False, description="Replace an existing entity"),
    mode: str = Query("full", description="character packs: full | fresh (re-initialize)"),
    intro: str = Query("", description="character packs, mode=fresh: intro memory"),
    confirm_code: bool = Query(False, description="skill_package only: confirm that installing runs its code"),
) -> Dict[str, Any]:
    """Offline path: upload a pack ZIP directly.

    A `skill_package` needs the SAME trust confirmation the catalog path
    enforces (`confirm_code` on /install): the first call answers 428 and
    names what would be installed, the second call repeats the upload with
    `confirm_code=true` and installs. The check looks at the ARCHIVE too, so a
    skill package uploaded under a data `pack_type` cannot slip past it.
    """
    if pack_type not in SUPPORTED_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported pack type: {pack_type!r}")
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=_max_pack_mb() * 1024 * 1024,
                                       what="pack")
    declared = _archive_declared_type(content)
    if declared and declared != pack_type and (declared in CODE_PACK_TYPES
                                               or pack_type in CODE_PACK_TYPES):
        raise HTTPException(
            status_code=400,
            detail=f"archive declares type {declared!r}, upload says {pack_type!r} — "
                   "an executable package must be installed as 'skill_package'")
    if pack_type in CODE_PACK_TYPES or declared in CODE_PACK_TYPES:
        if not confirm_code:
            raise HTTPException(
                status_code=428,
                detail=("skill_package installs executable code — "
                        f"{_describe_skill_package(content)}. "
                        "Resend the same upload with confirm_code=true to install it."))
    try:
        result = _dispatch_install(pack_type, content, overwrite=overwrite,
                                   mode=mode, intro=intro)
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except AgeRefused:
        raise       # 422 in the reader's language, app/server.py
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "pack_type": pack_type, "result": result}


def _describe_skill_package(content: bytes) -> str:
    """One English line naming what a skill-package upload would install, for
    the 428 body. Best effort — an unreadable manifest just says less."""
    import zipfile as _zip
    try:
        zf = _zip.ZipFile(io.BytesIO(content))
    except Exception:
        return "the archive could not be read"
    try:
        names = zf.namelist()
        member = "plugin.yaml"
        if member not in names:
            tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
            member = f"{tops.pop()}/plugin.yaml" if len(tops) == 1 else ""
        if not member or member not in names:
            return "the archive has no plugin.yaml"
        import yaml as _yaml
        manifest = _yaml.safe_load(zf.read(member).decode("utf-8")) or {}
    except Exception:
        return "the archive could not be read"
    finally:
        zf.close()
    if not isinstance(manifest, dict):
        return "the archive could not be read"
    pkg = str(manifest.get("name") or "?")
    verbs = [str((s.get("skill_id") if isinstance(s, dict) else s) or "")
             for s in (manifest.get("skills") or [])]
    verbs = [v for v in verbs if v]
    tail = f" with the verb(s) {', '.join(verbs)}" if verbs else " with no verbs"
    return f"it would install the package '{pkg}'{tail}"


def _manifest_type(content: bytes) -> str:
    import io as _io, json as _json, zipfile as _zip
    zf = _zip.ZipFile(_io.BytesIO(content))
    try:
        m = _json.loads(zf.read("manifest.json"))
        return m.get("type") or ("character" if m.get("character_name") else "")
    finally:
        zf.close()


def _dispatch_install_selected(content: bytes, *, selected_ids, overwrite: bool,
                               mode: str = "full", intro: str = "") -> Dict[str, Any]:
    """Generic import that honours a per-element selection + overwrite flag.
    Multi-element types (item_bundle, states) respect selected_ids; single-element
    types import as a whole. `mode`/`intro` only apply to character imports."""
    mtype = _manifest_type(content)
    if mtype == "character":
        from app.core.character_io import import_character_from_zip
        return import_character_from_zip(content, overwrite=overwrite, mode=mode, intro_text=intro)
    if mtype == "item":
        from app.core.content_io import import_item_from_zip
        return import_item_from_zip(content, target="world", overwrite=overwrite)
    if mtype == "item_bundle":
        from app.core.content_io import import_bundle_from_zip
        return import_bundle_from_zip(content, target="world", overwrite=overwrite,
                                      selected_ids=selected_ids)
    if mtype == "rule":
        from app.core.content_io import import_rule_from_zip
        return import_rule_from_zip(content, target="world", overwrite=overwrite)
    if mtype == "states":
        from app.core.content_io import import_states_from_zip
        return import_states_from_zip(content, replace_all=False, selected_ids=selected_ids)
    if mtype == "location":
        from app.core.content_io import import_location_from_zip
        return import_location_from_zip(content)
    if mtype == "prop":
        from app.core.content_io import import_prop_from_zip
        return import_prop_from_zip(content, overwrite=overwrite)
    if mtype == "map_layout":
        from app.core.content_io import import_map_layout_from_zip
        return import_map_layout_from_zip(content)
    if mtype in ("quest", "story"):
        from app.core.quest_packs import ImportRefused, install_without_binding
        try:
            return install_without_binding(content)
        except ImportRefused as e:
            raise ValueError("; ".join(str(i.get("message")) for i in e.issues)) from e
    if mtype == "collection":
        return _install_collection_selected(content, selected_ids=selected_ids,
                                            overwrite=overwrite,
                                            mode=mode, intro=intro)
    raise ValueError(f"unsupported export type: {mtype!r}")


def _install_collection_selected(content: bytes, *, selected_ids,
                                 overwrite: bool = False,
                                 mode: str = "full", intro: str = "") -> Dict[str, Any]:
    """Install the picked sub-packs of a collection ZIP.

    `selected_ids` holds the ZIP-internal file paths the preview listed
    (`contents[].file`); an empty/None selection means ALL of them.
    `overwrite` reaches each sub-pack importer, so re-installing a collection
    UPDATES its parts instead of reporting them as "exists". Exception:
    locations know no overwrite — the importer always creates a new one, so a
    collection containing a location duplicates that location on every
    install, with or without the flag. A failing entry never aborts the run —
    every sub-pack gets its own result row, in the same vocabulary
    `_install_collection` uses:

        success  installed
        exists   already there, nothing changed (some importers report this
                 as a status instead of raising — a prop keeps its id, so it
                 is never silently duplicated)
        skipped  unusable entry (bad type, file not in the ZIP)
        failed   the importer refused it
    """
    import zipfile as _zf
    try:
        zf = _zf.ZipFile(io.BytesIO(content))
    except _zf.BadZipFile as e:
        raise ValueError(f"invalid collection ZIP: {e}")
    try:
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except KeyError:
            raise ValueError("collection ZIP has no manifest.json")
        except json.JSONDecodeError as e:
            raise ValueError(f"collection manifest invalid JSON: {e}")
        if manifest.get("type") != "collection":
            raise ValueError(f"manifest type mismatch: got {manifest.get('type')!r}, "
                             "expected 'collection'")
        entries = manifest.get("contents") or []
        if not isinstance(entries, list) or not entries:
            raise ValueError("collection has no contents")

        wanted = {s for s in (selected_ids or []) if s}
        results: List[Dict[str, Any]] = []
        ok_count = 0
        fail_count = 0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            sub_type = (entry.get("type") or "").strip()
            sub_file = (entry.get("file") or "").strip()
            sub_name = entry.get("name") or sub_file or sub_type
            if wanted and sub_file not in wanted:
                continue
            reason = ""
            if not sub_file:
                reason = "entry has no file"
            elif sub_type not in SUPPORTED_TYPES or sub_type == "collection":
                reason = f"unsupported type {sub_type!r}"
            elif sub_type in CODE_PACK_TYPES:
                # A collection is installed with ONE click and has no trust
                # gate — executable packages must not ride along inside it.
                # They are installed on their own, where the admin confirms
                # the code explicitly (`confirm_code` on /install).
                reason = (f"{sub_type} installs executable code — install it on "
                          "its own, with the trust confirmation")
            if reason:
                results.append({"name": sub_name, "type": sub_type, "status": "skipped",
                                "error": reason})
                fail_count += 1
                continue
            try:
                sub_bytes = zf.read(sub_file)
            except KeyError:
                results.append({"name": sub_name, "type": sub_type, "status": "skipped",
                                "error": f"file {sub_file!r} not in ZIP"})
                fail_count += 1
                continue
            try:
                # `mode`/`intro` apply collection-wide but only bite on
                # character sub-packs — every other importer ignores them.
                sub_result = _dispatch_install(sub_type, sub_bytes,
                                               overwrite=overwrite,
                                               mode=mode, intro=intro)
            except FileExistsError as e:
                results.append({"name": sub_name, "type": sub_type, "status": "exists",
                                "error": str(e)})
                fail_count += 1
                continue
            except (ValueError, RuntimeError) as e:
                results.append({"name": sub_name, "type": sub_type, "status": "failed",
                                "error": str(e)})
                fail_count += 1
                continue
            status = "exists" if sub_result.get("status") == "exists" else "success"
            results.append({"name": sub_name, "type": sub_type, "status": status,
                            "result": sub_result})
            if status == "success":
                ok_count += 1
            else:
                fail_count += 1
    finally:
        zf.close()

    logger.info("collection import: %d ok, %d failed/skipped", ok_count, fail_count)
    return {
        "status": "success" if ok_count > 0 else "failed",
        "collection_name": manifest.get("name") or "(unnamed)",
        "installed": ok_count,
        "failed": fail_count,
        "results": results,
    }


@router.post("/preview")
async def preview_import(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Inspect an export ZIP and list its importable elements (with clash flags),
    without importing. Generic across all export types."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=_max_pack_mb() * 1024 * 1024,
                                       what="pack")
    from app.core.content_io import preview_import_zip
    try:
        return preview_import_zip(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import")
async def import_selected(
    file: UploadFile = File(...),
    selected_ids: str = Form("", description="comma-separated element ids; empty = all"),
    overwrite: bool = Form(False),
    mode: str = Form("full", description="character import: full | fresh"),
    intro: str = Form("", description="fresh-start intro memory text"),
) -> Dict[str, Any]:
    """Generic import for any export ZIP. `selected_ids` (multi-element types) and
    `overwrite` are honoured per element. `mode`/`intro` apply to character imports."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=_max_pack_mb() * 1024 * 1024,
                                       what="pack")
    sel = {s.strip() for s in selected_ids.split(",") if s.strip()} or None
    try:
        result = _dispatch_install_selected(content, selected_ids=sel, overwrite=overwrite,
                                            mode=mode, intro=intro)
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except AgeRefused:
        raise       # 422 in the reader's language, app/server.py
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "result": result}


@router.post("/character-intro-suggest")
async def character_intro_suggest(
    file: UploadFile = File(...),
    hint: str = Form(""),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Suggest one intro memory for a fresh-start character import. Reads the
    personality + name from the uploaded ZIP (the character isn't imported yet)
    and uses the per-world briefing (world_setup). Returns {character, intro}."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=_max_pack_mb() * 1024 * 1024,
                                       what="pack")

    char_name = ""
    personality = ""
    try:
        import zipfile as _zip
        z = _zip.ZipFile(io.BytesIO(content))
        try:
            try:
                m = json.loads(z.read("manifest.json"))
                char_name = (m.get("character_name") or "").strip()
            except Exception:
                pass
            if "files/soul/personality.md" in z.namelist():
                personality = z.read("files/soul/personality.md").decode("utf-8", "ignore").strip()
            if not personality and "db/characters.json" in z.namelist():
                try:
                    rows = json.loads(z.read("db/characters.json"))
                    prof = json.loads(rows[0].get("profile_json") or "{}") if rows else {}
                    personality = (prof.get("personality") or prof.get("character_personality") or "").strip()
                except Exception:
                    pass
        finally:
            z.close()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid ZIP: {e}")

    from app.core.prompt_templates import render_task
    from app.core.llm_router import llm_call
    from app.models.world_setup import get_world_setup_text
    from app.core.paths import get_storage_dir
    try:
        sys_p, user_p = await asyncio.to_thread(render_task,
            "intro_memory",
            character_name=char_name or "the character",
            character_personality=personality or "",
            world_name=get_storage_dir().name,
            world_setup=get_world_setup_text() or "",
            user_hint=(hint or "").strip(),
        )
        resp = llm_call("intro_memory", sys_p, user_p, agent_name=char_name, label="intro_memory")
        intro = (getattr(resp, "content", "") or "").strip()
    except Exception as e:
        # The suggestion is OPTIONAL — a temporarily unavailable LLM (e.g. the
        # gateway busy with a video job) must not read like a failed IMPORT.
        # Degrade gracefully: empty intro + warning, the user types their own.
        logger.warning("intro suggest failed (non-fatal): %s", e)
        return {"character": char_name, "intro": "",
                "warning": f"Intro suggestion unavailable ({e}) — enter one "
                           f"manually or press Regenerate later."}
    return {"character": char_name, "intro": intro}


@router.post("/collection/export")
async def export_collection_route(request: Request) -> Response:
    """Build ONE collection ZIP out of the picked entities and stream it back.

    Body: `{"name": "...", "entries": [{"type": ..., "id": ...}, ...]}`.
    Entries are exported through the same dispatcher the publish route uses;
    executable packages and nested collections are not exportable content.
    """
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_export_collection_route_sync, body)


def _export_collection_route_sync(body: Any) -> Response:
    """The blocking body of ``export_collection_route`` — runs in the
    threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    name = (body.get("name") or "").strip()
    raw_entries = body.get("entries")
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    if not isinstance(raw_entries, list) or not raw_entries:
        raise HTTPException(status_code=400, detail="entries required")

    exportable = SUPPORTED_TYPES - {"skill_package", "collection"}
    entries: List[Dict[str, str]] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="every entry must be an object")
        pack_type = (raw.get("type") or "").strip()
        entity_id = (raw.get("id") or "").strip()
        if pack_type not in exportable:
            raise HTTPException(status_code=400,
                                detail=f"unsupported pack type: {pack_type!r}")
        if pack_type != "states" and not entity_id:
            raise HTTPException(status_code=400,
                                detail=f"entry of type {pack_type!r} has no id")
        entries.append({"type": pack_type, "id": entity_id})

    from app.core.content_io import export_collection_to_zip
    try:
        blob = export_collection_to_zip(name, entries)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    filename = f"collection_{_slug_for_pack(name, 'collection')}.zip"
    logger.info("collection export: %s (%d entries, %d bytes)", name, len(entries), len(blob))
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/types")
def supported_types() -> Dict[str, Any]:
    return {"types": sorted(SUPPORTED_TYPES), "code_types": sorted(CODE_PACK_TYPES)}


@router.get("/skill-packages")
def list_skill_packages() -> Dict[str, Any]:
    """Marketplace-installed skill packages (plugins/installed/)."""
    from app.core.skill_package_io import list_installed_skill_packages
    return {"packages": list_installed_skill_packages()}


@router.post("/skill-packages/remove")
async def remove_skill_package_route(request: Request) -> Dict[str, Any]:
    """Body: {"package_id": "..."} — delete an installed skill package and
    reload skills (R7: folder removal is complete)."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_remove_skill_package_route_sync, body)


def _remove_skill_package_route_sync(body: Any) -> Dict[str, Any]:
    """The blocking body of ``remove_skill_package_route`` — runs in the
    threadpool."""
    pkg_id = (body.get("package_id") or "").strip()
    if not pkg_id:
        raise HTTPException(status_code=400, detail="package_id required")
    from app.core.skill_package_io import remove_skill_package
    try:
        result = remove_skill_package(pkg_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        from app.core.dependencies import get_skill_manager
        get_skill_manager().reload_skills()
    except Exception as e:
        result["reload_error"] = str(e)
    return result


# ── Publish ──────────────────────────────────────────────────────────────

# ── Slug helper ──────────────────────────────────────────────────────────

def _slug_for_pack(primary: str, fallback: str) -> str:
    """Filename-safe slug: ``primary``, or ``fallback`` when it is empty.

    Delegation only — the ONE slug rule lives in `content_io._pack_slug`, which
    the collection builder uses for its sub-pack names too, so a published pack
    and the same entity inside a collection carry the same slug.
    """
    from app.core.content_io import _pack_slug
    return _pack_slug(primary or fallback)


#: A cached thumbnail larger than this is not one we wrote.
THUMB_MAX_BYTES = 2 * 1024 * 1024
_THUMB_ASSET = re.compile(r"^[a-z0-9][a-z0-9._-]*\.webp$")


@router.get("/thumbnail")
async def pack_thumbnail(request: Request, catalog_id: str = Query(""),
                         pack_id: str = Query(""), asset: str = Query("")):
    """A pack's catalog thumbnail, fetched with the catalog's token once and
    then served from ``.cache/content_thumbs/<catalog>/``. The asset name is
    content-addressed, so a cached file never goes stale; ``asset`` in the
    query only makes the URL change with it (see :func:`_thumbnail_url`) — the
    file served is always the one the cached catalog names."""
    from app.core.http_files import etag_file_response
    catalog = _resolve_catalog(catalog_id)
    cached = _read_cache(catalog["_id"]) if catalog else None
    pack = _find_pack(cached or {}, pack_id) if cached else None
    thumb = (pack or {}).get("thumbnail") or {}
    name, url = str(thumb.get("asset") or ""), str(thumb.get("download_url") or "")
    if not catalog or not _THUMB_ASSET.match(name) or not url:
        raise HTTPException(status_code=404, detail="no thumbnail")
    base = (_cache_dir() / "content_thumbs").resolve()
    target = (base / catalog["_id"] / name).resolve()
    if base not in target.parents:
        raise HTTPException(status_code=404, detail="no thumbnail")
    if not target.is_file():
        try:
            tmp = await _download(url, _auth_header(catalog["auth_token"]),
                                  max_bytes=THUMB_MAX_BYTES)
        except httpx.HTTPStatusError as e:
            # Swept upstream while this server's catalog cache still names it.
            code = 404 if e.response.status_code == 404 else 502
            raise HTTPException(status_code=code, detail=f"thumbnail download failed: {e}")
        except (httpx.HTTPError, ValueError) as e:
            raise HTTPException(status_code=502, detail=f"thumbnail download failed: {e}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return etag_file_response(target, request, "image/webp",
                              cache_control="private, max-age=86400")


def _parse_tags(raw: Any) -> List[str]:
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(",") if t.strip()]
    return [str(t).strip() for t in (raw or []) if str(t).strip()]


def _publish_body(body: Dict[str, Any]) -> Tuple[str, str, str, str, List[str]]:
    pack_type = (body.get("pack_type") or "").strip()
    entity_id = (body.get("entity_id") or "").strip()
    name = (body.get("name") or "").strip()
    description = (body.get("description") or "").strip()
    if pack_type not in SUPPORTED_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported pack type: {pack_type!r}")
    if pack_type != "states" and not entity_id:
        raise HTTPException(status_code=400, detail="entity_id required")
    return pack_type, entity_id, name, description, _parse_tags(body.get("tags"))


def _publish_catalog(catalog_id: str) -> Tuple[Dict[str, Any], CatalogRepo]:
    catalog = _resolve_catalog(catalog_id)
    if not catalog:
        raise HTTPException(status_code=400, detail="catalog not found")
    if not (catalog.get("auth_token") or "").strip():
        raise HTTPException(
            status_code=400,
            detail="This catalog has no auth token — publishing needs one with "
                   "write access to the repository's releases.")
    try:
        return catalog, _catalog_repo(catalog)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/publish/inspect")
async def inspect_publish(request: Request) -> Dict[str, Any]:
    """What a publish WOULD upload — built exactly like the publish, nothing
    leaves the server. Body: ``{pack_type, entity_id, name?, catalog_id?}``.
    The dialog shows the slug, the size and the warnings before the click."""
    body = await request.json()
    pack_type, entity_id, name, description, tags = _publish_body(body)
    try:
        upload, warnings = await asyncio.to_thread(
            build_upload, pack_type, entity_id, name or entity_id, description, tags,
            max_pack_mb=_max_pack_mb())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    catalog = _resolve_catalog((body.get("catalog_id") or "").strip())
    if catalog:
        try:
            limit = _catalog_repo(catalog).host_limit
        except ValueError:
            limit = 0
        if limit and len(upload.zip_bytes) > limit:
            warnings.append(
                f"Over the host's per-file limit ({limit // (1024 * 1024)} MB) — "
                "the publish will be refused.")
    import base64
    return {
        "pack_id": upload.entry["id"],
        "slug": upload.entry["slug"],
        "size_bytes": len(upload.zip_bytes),
        "warnings": warnings,
        "facts": upload.entry["facts"],
        "fact_labels": upload.entry.get("fact_labels") or {},
        "thumbnail": ("data:image/webp;base64,"
                      + base64.b64encode(upload.thumb_bytes).decode("ascii")
                      if upload.thumb_bytes else ""),
    }


@router.post("/publish")
async def publish_pack(request: Request) -> Dict[str, Any]:
    """Publish an entity from the current world to one of the configured
    catalogs — as a release asset of the catalog repository plus a new line in
    that type's index (``app/core/marketplace_store.py``). No git involved.

    Body:
      catalog_id   – which catalog to publish to
      pack_type    – character | item | rule | states | location | prop
      entity_id    – id of the thing being exported (ignored for states)
      name         – display name in the catalog
      description  – optional
      tags         – optional comma-separated string or list
    """
    body = await request.json()
    pack_type, entity_id, name, description, tags = _publish_body(body)
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    catalog, repo = _publish_catalog((body.get("catalog_id") or "").strip())

    try:
        upload, warnings = await asyncio.to_thread(
            build_upload, pack_type, entity_id, name, description, tags,
            max_pack_mb=_max_pack_mb())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if len(upload.zip_bytes) > repo.host_limit:
        raise HTTPException(
            status_code=413,
            detail=f"Pack is {len(upload.zip_bytes) // (1024 * 1024)} MB — over the "
                   f"host's per-file limit of {repo.host_limit // (1024 * 1024)} MB.")

    ttl_s = int(_cfg().get("cache_ttl_minutes") or 60) * 60
    try:
        results = await asyncio.to_thread(
            store_publish, repo, pack_type, [upload], sweep_age_s=ttl_s)
    except (MarketplaceError, httpx.HTTPError) as e:
        raise HTTPException(status_code=502, detail=f"publish failed: {e}")
    result = results[0]
    warnings += result.get("warnings") or []
    if result["status"] == "error":
        raise HTTPException(status_code=502, detail=f"publish failed: {result['error']}")

    # The next /catalog fetch must see the new pack.
    _cache_path(catalog["_id"]).unlink(missing_ok=True)
    if result["status"] == "no_change":
        return {"status": "no_change", "pack_id": result["pack_id"],
                "message": "Pack content identical to what's already in the catalog.",
                "warnings": warnings}
    logger.info("publish: %s → %s (%d bytes)", result["pack_id"], catalog["name"],
                len(upload.zip_bytes))
    return {
        "status": "success",
        "pack_id": result["pack_id"],
        "pack_name": name,
        "catalog_id": catalog["_id"],
        "catalog_name": catalog["name"],
        "download_url": result.get("download_url"),
        "size_bytes": len(upload.zip_bytes),
        "warnings": warnings,
    }


#: Pack types the bulk publish offers — props, where whole libraries go up at
#: once (plan-marketplace-props.md Teil E).
BULK_TYPES = {"prop"}
_BULK_CACHE_BUSTED: set = set()


@router.post("/publish/bulk")
async def publish_bulk(request: Request) -> Dict[str, Any]:
    """Publish many entities of one type in the background — each its OWN pack
    (name = the entity's name, description = its own). Body:
    ``{catalog_id, pack_type, entity_ids: [...], tags?}``. Answers the job;
    ``GET /publish/jobs/{id}`` reports its progress."""
    body = await request.json()
    pack_type = (body.get("pack_type") or "").strip()
    if pack_type not in BULK_TYPES:
        raise HTTPException(status_code=400, detail=f"bulk publish supports: {sorted(BULK_TYPES)}")
    ids = [str(e).strip() for e in (body.get("entity_ids") or []) if str(e).strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="entity_ids required")
    catalog, repo = _publish_catalog((body.get("catalog_id") or "").strip())
    try:
        job = start_bulk(repo, catalog["_id"], pack_type, ids, _parse_tags(body.get("tags")),
                         max_pack_mb=_max_pack_mb(),
                         sweep_age_s=int(_cfg().get("cache_ttl_minutes") or 60) * 60)
    except BulkJobRunning as e:
        raise HTTPException(status_code=409, detail=str(e))
    # The next /catalog fetch must not answer from a cache that predates it.
    _cache_path(catalog["_id"]).unlink(missing_ok=True)
    return job


@router.get("/publish/jobs/{job_id}")
def publish_job(job_id: str) -> Dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="no such job")
    if job["status"] != "running" and job_id not in _BULK_CACHE_BUSTED:
        # Once, when the job has ended: the catalog changed under the cache.
        _BULK_CACHE_BUSTED.add(job_id)
        catalog = _resolve_catalog(job["catalog_id"])
        if catalog:
            _cache_path(catalog["_id"]).unlink(missing_ok=True)
    return job
