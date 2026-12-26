"""The configured marketplace catalogs, their cached listings and the pack size cap (``content_marketplace``).

The routes fetch and install (app/routes/content_packs.py); what the core needs of a catalog is here."""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import config
from app.core.log import get_logger
from app.core.paths import get_storage_dir

logger = get_logger("content_packs")

# Download cap for a single pack. The schema default in
# `config_schema.SECTIONS["content_marketplace"]["fields"]["max_pack_mb"]`
# mirrors these three numbers — keep them in sync.
DEFAULT_MAX_PACK_MB = 500
MIN_MAX_PACK_MB = 1
MAX_MAX_PACK_MB = 4096


def settings() -> Dict[str, Any]:
    return config.get("content_marketplace", {}) or {}


def max_pack_mb() -> int:
    """Configured pack-size cap in MB (`content_marketplace.max_pack_mb`).

    Unset, empty or unparsable falls back to the schema default; anything
    else is clamped into [MIN_MAX_PACK_MB, MAX_MAX_PACK_MB] so a typo in the
    config can neither disable the cap nor make every install fail.
    """
    raw = settings().get("max_pack_mb")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_MAX_PACK_MB
    try:
        mb = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_MAX_PACK_MB
    return max(MIN_MAX_PACK_MB, min(MAX_MAX_PACK_MB, mb))


def slugify(name: str) -> str:
    """Stable on-disk slug derived from the catalog name."""
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip()).strip("_") or "default"
    return s.lower()[:60]


def list_catalogs() -> List[Dict[str, Any]]:
    """Return enabled catalog entries with `_id` (slug) added."""
    raw = settings().get("catalogs") or []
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
            "_id": slugify(name),
            "name": name,
            "url": url,
            "auth_token": entry.get("auth_token") or "",
        })
    return out


def resolve_catalog(catalog_id: Optional[str]) -> Optional[Dict[str, Any]]:
    catalogs = list_catalogs()
    if not catalogs:
        return None
    if not catalog_id:
        return catalogs[0]
    for c in catalogs:
        if c["_id"] == catalog_id:
            return c
    return None


def cache_dir() -> Path:
    """`worlds/<w>/.cache` — the catalog caches and the download temp files."""
    p = get_storage_dir() / ".cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_path(slug: str) -> Path:
    return cache_dir() / f"content_catalog_{slug}.json"


def read_cache(slug: str) -> Optional[Dict[str, Any]]:
    p = cache_path(slug)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("catalog cache parse failed (%s): %s", slug, e)
        return None


def write_cache(slug: str, data: Dict[str, Any]) -> None:
    try:
        cache_path(slug).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    except Exception as e:
        logger.warning("catalog cache write failed (%s): %s", slug, e)
