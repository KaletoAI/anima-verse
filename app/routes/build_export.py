"""Game-Admin → Setup → Build export: write the build state of the open world, and what the last export says.

The work is core.build_export; this module maps it to HTTP. Admin-only (prefix /admin is on the auth gate's admin list, the
dependency is the second layer). Plain ``def`` routes: an export reads and copies files, which belongs into a worker thread.
"""
import errno
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core import build_export, play_origin, world_dev_runs
from app.core.auth_dependency import require_admin
from app.core.build_state import EXPORT_DIR
from app.core.db import get_connection
from app.core.i18n import t
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.variant import VariantDamaged

logger = get_logger("build_export_route")

router = APIRouter(prefix="/admin/build-export", tags=["build-export"], dependencies=[Depends(require_admin)])

#: What the page shows while there is no export. ``older``: there is one, but an older version of the program wrote it.
_NO_EXPORT: Dict[str, Any] = {"number": None, "created_at": "", "files": 0, "bytes": 0, "characters": [],
                              "dropped_conditions": [], "dropped_rules": 0, "older": False}
#: The last answer of :func:`_current` and the current.json it was read for: a manifest lists every file of the world.
_read: Optional[Tuple[Tuple[Path, int], Dict[str, Any]]] = None


def _summary(manifest: Dict[str, Any]) -> Dict[str, Any]:
    names = {row["id"]: row.get("name") for row in manifest["tables"].get("locations", [])}
    # a file in two groups (a profile image that hangs on a prop) counts once, as in the result of a write
    files = list(manifest["files"].values()) + [info for groups in manifest["character_files"].values()
                                                for info in {p: i for found in groups.values() for p, i in found.items()}.values()]
    return {
        "number": manifest["number"], "created_at": manifest["created_at"], "files": len(files),
        "bytes": sum(info["size"] for info in files),
        "characters": [{"name": c["name"], "refusal": c["refusal"]} for c in manifest["characters"]],
        "dropped_conditions": [{"id": d["location_id"], "name": names.get(d["location_id"]) or d["location_id"],
                                "conditions": d["conditions"]} for d in manifest["dropped_conditions"]],
        "dropped_rules": manifest["dropped_rules"], "older": False,
    }


def _current() -> Dict[str, Any]:
    """The current export in short; its manifest is read once per export."""
    global _read
    root = get_storage_dir()
    pointer = root / EXPORT_DIR / "current.json"      # replaced last: only with it an export exists
    try:
        key = (pointer, pointer.stat().st_mtime_ns)
    except FileNotFoundError:
        return _NO_EXPORT
    known = _read
    if known is None or known[0] != key:
        try:
            manifest = build_export.read_current(root)
        except build_export.OlderFormat:
            return {**_NO_EXPORT, "older": True}
        if manifest is None:
            return _NO_EXPORT
        known = _read = (key, _summary(manifest))
    return known[1]


@router.get("")
def get_build_export(lang: str = "en") -> Dict[str, Any]:
    try:
        follows = build_export.enabled()
        current = _current()
    except (OSError, ValueError, KeyError, TypeError, VariantDamaged) as e:
        logger.exception("The current build export cannot be read")
        raise HTTPException(500, t("The current build export cannot be read: {error}", lang).format(error=e)) from e
    return {**current, "enabled": current["number"] is not None and follows,
            "suspects": play_origin.suspects(get_connection()), "run_open": world_dev_runs.open_run() is not None}


#: Why there is no export -> the status of the answer.
_REFUSALS = {build_export.Refusal: 409, build_export.ExportBusy: 409, build_export.RecordUnreadable: 422,
             build_export.ExportUnstable: 503}


@router.post("")
def post_build_export(lang: str = "en") -> Dict[str, Any]:
    try:
        return build_export.write_export()
    except build_export.Refusal as e:
        raise HTTPException(_REFUSALS[type(e)], t(e.template, lang).format(**e.params)) from e
    except Exception as e:  # noqa: BLE001 — the page shows the reason, the log the trace
        logger.exception("The build export could not be written")
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(507, t("The build export could not be written: the disk is full.", lang)) from e
        raise HTTPException(500, t("The build export could not be written: {error}", lang).format(error=e)) from e


class PlayMade(BaseModel):
    ids: List[str]


@router.post("/play-made")
def post_play_made(body: PlayMade) -> Dict[str, int]:
    """Mark these items as made in play: they are no build state from now on. An id that is no suspect is left out."""
    return {"marked": play_origin.mark_items(body.ids)}
