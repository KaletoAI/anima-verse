"""Own templates of the body sliders: named sets of every slider value and the skin, saved by the admin.

They belong to the installation, not to a world (``<instance>/body_presets.json``, gitignored with the instance), so a
body made in one world is a starting point in every other. Applying one fills the draft of a character's sliders —
nothing is stored on the character until its own Save. The five shipped starting points stay in ``shape_body.PRESETS``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
from typing import Any, Dict, List

from app.core.keyed_lock import keyed_lock
from app.core.log import get_logger
from app.core.template_fit import shape_body, skin as skin_mod

logger = get_logger("body_presets")

NAME_MAX, COUNT_MAX = 60, 200


def _path() -> Path:
    from app.core.paths import get_instance_dir
    return get_instance_dir() / "body_presets.json"


def _read() -> List[Dict[str, Any]]:
    path = _path()
    if not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("not a list")
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _write(rows: List[Dict[str, Any]]) -> None:
    path = _path()
    staged = path.with_name(f".{path.name}.tmp")
    staged.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(staged, path)


def _usable(row: Dict[str, Any]) -> Dict[str, Any]:
    phenotypes, details = shape_body.clean_values(row.get("phenotypes"), row.get("details"), saved=True)
    return {"id": str(row["id"]), "name": str(row.get("name") or ""), "phenotypes": phenotypes, "details": details,
            "skin": skin_mod.clean(row.get("skin"))}


def list_presets() -> List[Dict[str, Any]]:
    """The own templates by name; one whose values no longer fit the sliders is left out with a warning."""
    try:
        rows = _read()
    except (OSError, ValueError) as e:
        logger.warning("The saved body templates are not readable: %s", e)
        return []
    out = []
    for row in rows:
        try:
            out.append(_usable(row))
        except ValueError as e:
            logger.warning("Body template %s is not usable any more: %s", row.get("id"), e)
    return sorted(out, key=lambda r: r["name"].casefold())


def save_preset(name: str, phenotypes: Any, details: Any, skin: Any) -> Dict[str, Any]:
    """Store the values under ``name``; the template of the same name (upper and lower case alike) is replaced.
    ValueError for an empty or too long name, bad values or a full list."""
    name = " ".join(str(name or "").split())
    if not name or len(name) > NAME_MAX:
        raise ValueError(f"A template needs a name of 1 to {NAME_MAX} characters")
    with keyed_lock("body_presets", "instance"):
        rows = _read()   # an unreadable file is an error here, never overwritten
        same = next((r for r in rows if str(r.get("name") or "").casefold() == name.casefold()), None)
        if same is None and len(rows) >= COUNT_MAX:
            raise ValueError(f"No more than {COUNT_MAX} templates — delete one first")
        row = _usable({"id": same["id"] if same else secrets.token_hex(6), "name": name, "phenotypes": phenotypes,
                       "details": details, "skin": skin})
        _write([r for r in rows if r is not same] + [row])
    return row


def delete_preset(preset_id: str) -> bool:
    with keyed_lock("body_presets", "instance"):
        rows = _read()
        kept = [r for r in rows if r.get("id") != preset_id]
        if len(kept) == len(rows):
            return False
        _write(kept)
    return True
