"""Boot migration (2026-12-15): the stored ``fit`` / ``sleeve_fit`` of a top, dress or jacket on the new scale.

Scale 2 (``garment_template.FIT_SCALE``): 0 lies on the skin, 1 is the old scale's 0.5. A template record without
``fit_scale`` 2 is converted once (``garment_template.fit_from_old_scale``) and marked; ``set_params`` writes the
mark on every new save, so a record is never converted twice. The record's parked field set (a top's other set,
``stored_params``) is converted with it — the values live in the same ``params`` dict."""
import logging
from typing import Any, Dict

from app.core.boot_steps import step_failed

logger = logging.getLogger(__name__)


def convert_record(record: Dict[str, Any]) -> Dict[str, Any] | None:
    """The record on scale 2, or None when it needs nothing (marked, or not a top / dress / jacket)."""
    from app.core import garment_template as gt
    params = record.get("params")
    if not isinstance(params, dict) or record.get("fit_scale") == gt.FIT_SCALE:
        return None
    if params.get("kind") not in gt.FIT_SCALE_KINDS:
        return None
    new = dict(params)
    for key, sleeve in (("fit", False), ("sleeve_fit", True)):
        if isinstance(new.get(key), (int, float)):
            new[key] = gt.fit_from_old_scale(new[key], sleeve=sleeve)
    return {**record, "params": new, "fit_scale": gt.FIT_SCALE}


def migrate_fit_scale_once() -> Dict[str, Any]:
    """Convert every unmarked top / dress / jacket template record (world and shared items); returns
    ``{"converted": [item ids], "failed": [item ids]}``."""
    from app.models.inventory import ItemNotSaved, list_items, outfit_piece_lock, get_item, update_item
    out: Dict[str, Any] = {"converted": [], "failed": []}
    for item in list_items(strict=True):
        if item.get("category") != "outfit_piece":
            continue
        rec = (item.get("outfit_piece") or {}).get("template")
        if not isinstance(rec, dict) or convert_record(rec) is None:
            continue
        item_id = item.get("id")
        with outfit_piece_lock(item_id):
            fresh = get_item(item_id) or {}
            piece = dict(fresh.get("outfit_piece") or {})
            new = convert_record(piece.get("template") or {})
            if new is None:
                continue
            piece["template"] = new
            try:
                saved = update_item(item_id, {"outfit_piece": piece})
            except ItemNotSaved:
                saved = None
            if saved is None:
                out["failed"].append(item_id)
                step_failed(f"fit scale migration, item {item_id}", "not saved")
                continue
            out["converted"].append(item_id)
    if out["converted"]:
        from app.core import figure
        figure.invalidate()
    return out
