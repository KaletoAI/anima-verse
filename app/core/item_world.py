"""Per-viewer world-placeable items payload and ETag computation.

Pure read path for ``GET /play/locations/{location_id}/items``: never writes
discovery rows, notifications or anchors, and never composes room recipes.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from app.core.i18n import localized
from app.core.item_actions import actions_for
from app.core.item_mesh import mesh_meta
from app.core.item_placement import entry_anchors
from app.models.inventory import (
    discovered_by,
    get_item,
    item_world_size,
    placement_seen_by,
)


def _ready_mesh_version(item_id: str) -> Optional[str]:
    """Return the mesh version whenever a GLB exists.

    ``mesh_meta`` carries ``version`` only when ``model.glb`` is on disk; a
    regeneration in progress (or one that failed) keeps the previous GLB, which
    stays the one to draw instead of falling back to the image card.
    """
    meta = mesh_meta(item_id)
    if not meta:
        return None
    version = meta.get("version")
    return str(version) if version else None


def items_etag(location: Dict[str, Any], viewer: str, lang: str) -> str:
    """Compute a sha256 hex ETag over the location's room items and viewer visibility.

    Cheap input fingerprint: performs no recipe composition and no DB writes.
    """
    loc_id = str((location or {}).get("id") or "")
    rooms_fp: List[Dict[str, Any]] = []
    item_cache: Dict[str, Optional[Dict[str, Any]]] = {}

    for room in (location or {}).get("rooms") or []:
        if not isinstance(room, dict):
            continue
        room_id = str(room.get("id") or "")
        entries_fp: List[Dict[str, Any]] = []
        for entry in room.get("items") or []:
            if not isinstance(entry, dict):
                continue
            iid = str(entry.get("item_id") or "").strip()
            if not iid:
                continue
            if iid not in item_cache:
                item_cache[iid] = get_item(iid)
            item = item_cache[iid]
            hidden = bool(entry.get("hidden", False))
            discovered = (bool(viewer) and viewer in discovered_by(loc_id, room_id, iid)) if hidden else False
            entry_actions = None
            if (
                item
                and item.get("world_placeable")
                and entry_anchors(entry)
                and (not hidden or discovered)
            ):
                entry_actions = [
                    [a["id"], a["label"]]
                    for a in actions_for(viewer, item, entry, lang)
                ]
            entries_fp.append({
                "item_id": iid,
                "quantity": int(entry.get("quantity", 1) or 1),
                "anchors": entry_anchors(entry),
                "hidden": hidden,
                "discovered": discovered,
                "actions": entry_actions,
            })
        rooms_fp.append({"room_id": room_id, "entries": entries_fp})

    items_fp: Dict[str, Any] = {}
    for iid in sorted(item_cache):
        item = item_cache[iid]
        if not item:
            items_fp[iid] = None
            continue
        items_fp[iid] = {
            "name": localized(item, "name", lang) or item.get("name"),
            "world_size_m": item.get("world_size_m"),
            "world_placeable": bool(item.get("world_placeable")),
            "image": item.get("image") or None,
            "mesh_version": _ready_mesh_version(iid),
        }

    canonical = json.dumps(
        {
            "location_id": loc_id,
            "lang": lang,
            "rooms": rooms_fp,
            "items": items_fp,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_items_payload(location: Dict[str, Any], viewer: str, lang: str) -> Dict[str, Any]:
    """Build the per-viewer payload of visible, anchored, world-placeable items.

    One row per anchored UNIT: a stack of four cups is four rows with the same
    ``item_id`` and ``unit`` 0..3, each on its own spot. ``quantity`` stays the
    size of the whole stack. A unit without a spot (the room was full) has no
    row.
    """
    loc_id = str((location or {}).get("id") or "")
    item_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    mesh_cache: Dict[str, Optional[str]] = {}
    out_items: List[Dict[str, Any]] = []

    for room in (location or {}).get("rooms") or []:
        if not isinstance(room, dict):
            continue
        room_id = str(room.get("id") or "")
        for entry in room.get("items") or []:
            if not isinstance(entry, dict):
                continue
            anchors = entry_anchors(entry)
            if not anchors:
                continue
            iid = str(entry.get("item_id") or "").strip()
            if not iid:
                continue
            if iid not in item_cache:
                item_cache[iid] = get_item(iid)
            item = item_cache[iid]
            if not item or not item.get("world_placeable"):
                continue
            if not placement_seen_by(viewer, loc_id, room_id, entry):
                continue
            if iid not in mesh_cache:
                mesh_cache[iid] = _ready_mesh_version(iid)
            version = mesh_cache[iid]
            quoted_id = quote(iid, safe="")
            name = localized(item, "name", lang) or iid
            quantity = int(entry.get("quantity", 1) or 1)
            actions = actions_for(viewer, item, entry, lang)
            for unit, anchor in enumerate(anchors):
                out_items.append({
                    "item_id": iid,
                    "unit": unit,
                    "room_id": room_id,
                    "name": name,
                    "quantity": quantity,
                    "at": list(anchor["at"]),
                    "y": anchor.get("y"),
                    "yaw": anchor.get("yaw"),
                    "size_m": item_world_size(item),
                    "model_url": f"/inventory/items/{quoted_id}/model?v={version}" if version else None,
                    "model_version": version,
                    "image_url": f"/inventory/items/{quoted_id}/image" if item.get("image") else None,
                    "actions": actions,
                })

    return {"location_id": loc_id, "items": out_items}
