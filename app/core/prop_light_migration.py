"""Boot migration: a variant light's single ``at`` becomes its ``points`` list.

Until 2026-12-16 a prop light named ONE raw-box point (``light.at``), so a
chandelier could burn on one candle only. A light now carries ``points`` — one
per flame (``props.sanitize_light``) — and no reader looks at ``at`` any more.
The authored point is therefore moved once: ``at: [u, v, w]`` →
``points: [[u, v, w]]``, nothing moves on screen.

Idempotent by content (a light without ``at`` is left alone), so no
``world_kv`` flag. It reads and writes the sidecar FILES directly and runs
before every other prop migration: the store's normalizing read
(``props.read_sidecar``) must never be the first to see an unmigrated light.
The pure transform is shared with the pack import
(``prop_action_migration.normalize_import``).
"""

import json
from typing import Any, Dict

from app.core.boot_steps import step_failed
from app.core.log import get_logger

logger = get_logger("prop_light_migration")


def points_from_at(meta: Dict[str, Any]) -> bool:
    """Rewrite every variant light of ``meta`` IN PLACE; True when one changed."""
    if not isinstance(meta, dict):
        return False
    changed = False
    variants = meta.get("model_variants")
    for entry in variants if isinstance(variants, list) else []:
        light = entry.get("light") if isinstance(entry, dict) else None
        if not isinstance(light, dict) or "at" not in light:
            continue
        at = light.pop("at")
        if "points" not in light:
            light["points"] = [at]
        changed = True
    return changed


def migrate_prop_lights() -> Dict[str, int]:
    """Walk every prop sidecar of THIS world. Returns ``{"props", "moved"}``."""
    from app.core import props
    seen = moved = 0
    for pid in props._all_prop_ids():
        seen += 1
        path = props._prop_dir(pid) / props.SIDECAR_NAME
        try:
            with props._author_mutex(pid):
                meta = json.loads(path.read_text(encoding="utf-8"))
                if not points_from_at(meta):
                    continue
                path.write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                encoding="utf-8")
            moved += 1
        except (OSError, ValueError) as e:
            step_failed(f"prop light migration, prop {pid}", e)
    if moved:
        logger.info("Prop lights name a list of points now: %s of %s prop(s) "
                    "had their single light point moved into it.", moved, seen)
    return {"props": seen, "moved": moved}
