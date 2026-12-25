"""Content Export / Import — ZIP bundles for items, locations, rules, etc.

Mirrors the pattern from `character_io.py` (manifest + db/ + files/), but
covers content types that are not character-owned:

    Item / item bundle  — DB row(s) + image file(s)
    Location            — DB row + rooms + gallery (TBD, phase 5)
    Map layout          — grid snapshot (TBD, phase 6)
    Rule                — DB row (TBD, phase 3)
    State block         — prompt-filters block (TBD, phase 4)

Each export carries a `manifest.json` at the root. The `type` field switches
the importer; the `version` field is the only forward-compat anchor.
"""
from __future__ import annotations

import copy
import io
import json
import re
import shutil
import zipfile
import zlib
from datetime import datetime

from app.core.timeutils import utc_now_iso
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.core.log import get_logger
from app.core.play_origin import ORIGIN_KEY, without_marks

logger = get_logger("content_io")

MANIFEST_VERSION = 1


def _safe_relpath(rel: str) -> Optional[str]:
    """Reject absolute / traversal paths; return normalized POSIX rel or None."""
    if not rel or rel.endswith("/"):
        return None
    if rel.startswith("/") or rel.startswith("\\"):
        return None
    if ".." in Path(rel).parts:
        return None
    return rel


def _prop_payload_path(relative: str) -> Optional[str]:
    """Canonical destination for a guarded prop member, before indexing it."""
    safe = _safe_relpath(relative)
    if not safe:
        return None
    canonical = PurePosixPath(safe).as_posix()
    return canonical if canonical != "." else None


def _read_manifest(zf: zipfile.ZipFile, expected_type: str) -> Dict[str, Any]:
    if "manifest.json" not in zf.namelist():
        raise ValueError("manifest.json missing — not a content pack")
    manifest = json.loads(zf.read("manifest.json"))
    if manifest.get("version") != MANIFEST_VERSION:
        raise ValueError(
            f"unsupported manifest version: {manifest.get('version')!r} "
            f"(expected {MANIFEST_VERSION})"
        )
    mtype = manifest.get("type", "")
    if mtype != expected_type:
        raise ValueError(
            f"manifest type mismatch: got {mtype!r}, expected {expected_type!r}"
        )
    return manifest


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

def _strip_runtime_keys(item: Dict[str, Any]) -> Dict[str, Any]:
    """Remove keys that are runtime-only or derived (not persisted)."""
    cleaned = dict(item)
    cleaned.pop("_shared", None)
    return cleaned


def _item_dir_for(item_id: str, *, shared: bool, create: bool = False) -> Path:
    """The item's file directory. Both helpers run the id through
    ``inventory.require_item_id`` — an id out of a ZIP is attacker-controlled
    and must never become a path component of its own choosing. Created only
    with ``create=True`` (the import paths); an export reads."""
    from app.models.inventory import _get_item_dir, _get_shared_item_dir
    if shared:
        return _get_shared_item_dir(item_id, create=create)
    return _get_item_dir(item_id, create=create)


def _write_item_files(
    zf: zipfile.ZipFile, item: Dict[str, Any]
) -> List[str]:
    """Write the item's image (and any sibling files) into files/<item_id>/.

    Returns the relative file list for the manifest.
    """
    item_id = item["id"]
    is_shared = bool(item.get("_shared"))
    src_dir = _item_dir_for(item_id, shared=is_shared)
    written: List[str] = []
    if not src_dir.exists():
        return written
    for fp in sorted(src_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(src_dir).as_posix()
        arcname = f"files/{item_id}/{rel}"
        zf.write(fp, arcname)
        written.append(f"{item_id}/{rel}")
    return written


# --- part items (design G): a host brings its parts and their accepted meshes ------------------------------------

#: The files of an accepted part mesh that travel (``accessory_pendant``'s store); record.json is written last.
_PART_MESH_FILES = ("raw.glb", "cutout.png", "record.json")


def _linked_part_ids(items: Iterable[Dict[str, Any]]) -> List[str]:
    """Every part id the given items link, in item then link order, without repeats."""
    from app.core.accessory_parts import part_ids_of
    out: List[str] = []
    for it in items:
        for pid in part_ids_of(it):
            if pid not in out:
                out.append(pid)
    return out


def _world_part_rows(host_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The world-local part items the hosts link and do not list themselves (shared parts ship with the game)."""
    from app.models.inventory import get_item
    have = {it.get("id") for it in host_items}
    rows = []
    for pid in _linked_part_ids(host_items):
        part = get_item(pid)
        if part and not part.get("_shared") and pid not in have:
            rows.append(part)
    return rows


def _write_part_meshes(zf: zipfile.ZipFile, part_ids: Iterable[str]) -> List[str]:
    """``jewellery_files/<part>/<psig>/…`` of every part whose mesh is accepted for its current image."""
    from app.core import accessory_pendant as ap
    written: List[str] = []
    for pid in part_ids:
        try:
            st = ap.pendant_state(pid)
        except ValueError:
            continue
        if st["state"] != "ready":
            continue
        d = ap.pendant_dir(pid, st["psig"])
        for name in _PART_MESH_FILES:
            fp = d / name
            if fp.is_file():
                arc = f"jewellery_files/{pid}/{st['psig']}/{name}"
                zf.write(fp, arc)
                written.append(arc)
    return written


def _restore_part_meshes(zf: zipfile.ZipFile, mapping: Dict[str, str]) -> int:
    """Store the pack's part meshes under the parts' FINAL ids — only when the psig in the path is the one of the
    part's image as imported (``current_psig``) and no accepted mesh is there yet. The path goes through
    ``pendant_dir`` (``safe_item_id`` + the psig pattern). That saves the hub job."""
    from app.core import accessory_pendant as ap
    found: Dict[Tuple[str, str], Dict[str, bytes]] = {}
    for member in zf.namelist():
        parts = member.split("/")
        if len(parts) != 4 or parts[0] != "jewellery_files" or parts[3] not in _PART_MESH_FILES:
            continue
        found.setdefault((parts[1], parts[2]), {})[parts[3]] = zf.read(member)
    count = 0
    for (orig, psig), files in sorted(found.items()):
        final = mapping.get(orig)
        if not final or "raw.glb" not in files or "record.json" not in files:
            continue
        try:
            if ap.current_psig(final) != psig or ap.pendant_state(final)["state"] == "ready":
                continue
            d = ap.pendant_dir(final, psig)
        except ValueError:
            continue
        for name in _PART_MESH_FILES:
            if name in files:
                ap._write(d / name, files[name])
        count += 1
    return count


def _sha256(data: Optional[bytes]) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest() if data else ""


def _zip_image_sha(zf: zipfile.ZipFile, prefix: str, row: Dict[str, Any]) -> str:
    member = f"{prefix}{row.get('id')}/{(row.get('image') or '').strip() or 'image.png'}"
    return _sha256(zf.read(member)) if member in zf.namelist() else ""


def _same_part_exists(row: Dict[str, Any], zip_sha: str) -> bool:
    """An item with the row's id is a part with byte-identical image — it is reused, nothing is written."""
    from app.core.accessory_parts import is_part
    from app.models.inventory import get_item, get_item_image_path
    existing = get_item(row.get("id") or "")
    if not existing or not is_part(existing) or not zip_sha:
        return False
    path = get_item_image_path(existing["id"])
    return bool(path) and _sha256(Path(path).read_bytes()) == zip_sha


def _remap_row(row: Dict[str, Any], mapping: Dict[str, str]) -> Dict[str, Any]:
    """The host row with its link ids renamed (``accessory_parts.remap_links``); unchanged without a rename."""
    from app.core.accessory_parts import remap_links
    renames = {k: v for k, v in mapping.items() if k != v}
    piece = row.get("outfit_piece")
    if not renames or not isinstance(piece, dict) or not isinstance(piece.get("jewellery"), dict):
        return row
    return {**row, "outfit_piece": {**piece, "jewellery": remap_links(piece["jewellery"], renames)}}


def _check_part_rows(rows: List[Dict[str, Any]], named: Iterable[str]) -> None:
    """Every row past the host must be named in ``manifest.parts`` and be a part item — else ValueError (400)."""
    from app.core.accessory_parts import is_part
    named = set(named or [])
    for row in rows:
        rid = (row.get("id") or "") if isinstance(row, dict) else ""
        if rid not in named:
            raise ValueError(f"db/items.json: {rid!r} is not one of the pack's parts")
        if not is_part(row):
            raise ValueError(f"db/items.json: {rid!r} is not a part item")


def _extract_item_files(zf: zipfile.ZipFile, prefix: str, dest: Path) -> int:
    count = 0
    for member in zf.namelist():
        if not member.startswith(prefix):
            continue
        safe = _safe_relpath(member[len(prefix):])
        if not safe:
            continue
        fp = dest / safe
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(zf.read(member))
        count += 1
    return count


def embed_world_items(
    zf: zipfile.ZipFile, item_ids: Iterable[str]
) -> List[str]:
    """Write db/items.json + item_files/<id>/ for the given world items.

    Shared-library items are skipped (they ship with every world). Returns
    the embedded ids. Inverse: restore_embedded_items().
    """
    from app.core.accessory_parts import expand_with_parts
    from app.models.inventory import get_item

    # A host brings its parts (design G) — every caller (character, outfit, location) goes through here.
    wanted = expand_with_parts({(iid or "").strip() for iid in item_ids} - {""})
    item_rows: List[Dict[str, Any]] = []
    for iid in wanted:
        it = get_item(iid)
        if not it or it.get("_shared"):
            continue  # shared-library items ship with every world
        item_rows.append(_strip_runtime_keys(it))
        src = _item_dir_for(iid, shared=False)
        if src.exists():
            for fp in sorted(src.rglob("*")):
                if fp.is_file():
                    zf.write(fp, f"item_files/{iid}/{fp.relative_to(src).as_posix()}")
    if item_rows:
        zf.writestr(
            "db/items.json",
            json.dumps(item_rows, ensure_ascii=False, indent=2),
        )
    _write_part_meshes(zf, _linked_part_ids(get_item(i) or {} for i in wanted))
    return [it["id"] for it in item_rows]


def restore_embedded_items(zf: zipfile.ZipFile) -> List[str]:
    """Create every item from db/items.json that is missing in this world
    (existing items are never overwritten — references stay valid) and
    extract its item_files/. Returns the newly created ids.
    """
    from app.models.inventory import _save_items

    if "db/items.json" not in zf.namelist():
        return []
    try:
        item_rows = json.loads(zf.read("db/items.json"))
    except Exception as e:
        logger.warning("import: items.json invalid JSON: %s", e)
        return []
    if not isinstance(item_rows, list) or not item_rows:
        return []

    # EVERY id from the ZIP through the filter BEFORE anything is written:
    # these ids become DB keys and directory names below. A pack that carries
    # one the filter would change is rejected as a whole (ValueError -> 400),
    # never silently renamed — a renamed item would break the outfit/room
    # references that travel with it.
    from app.models.inventory import require_item_id
    for row in item_rows:
        if isinstance(row, dict) and (row.get("id") or "").strip():
            require_item_id(row.get("id"))

    from app.core.accessory_parts import is_part
    existing = _existing_item_ids()
    # Part items first (design G): a part whose id is taken by the SAME part (byte-identical image) is reused; a
    # different item under that id makes the part arrive under a suffixed id, and the new hosts link that one.
    mapping: Dict[str, str] = {}
    new_ids: List[str] = []
    for row in item_rows:
        rid = (row.get("id") or "").strip() if isinstance(row, dict) else ""
        if not rid or not is_part(row):
            continue
        if rid in existing and _same_part_exists(row, _zip_image_sha(zf, "item_files/", row)):
            mapping[rid] = rid
            continue
        if rid in existing:
            final, _renamed = _persist_imported_item(row, target="world", overwrite=False)
        else:
            _save_items([row])
            final = rid
        _extract_item_files(zf, f"item_files/{rid}/", _item_dir_for(final, shared=False, create=True))
        new_ids.append(final)
        existing.add(final)
        mapping[rid] = final
    # items.json holds the flattened get_item() shape (meta spread to top
    # level, pieces -> outfit_piece, no updated_at). _save_items is the
    # inverse writer that rebuilds the meta/pieces/slots columns and stamps
    # created_at/updated_at — the generic _restore_table would drop those
    # columns and fail the updated_at NOT NULL constraint.
    # Keep original ids so outfit/inventory/room references stay valid.
    new_items = [
        _remap_row(it, mapping) for it in item_rows
        if (it.get("id") or "").strip()
        and (it.get("id") or "").strip() not in existing
        and not is_part(it)
    ]
    if new_items:
        _save_items(new_items)
    for it in new_items:
        iid = (it.get("id") or "").strip()
        _extract_item_files(zf, f"item_files/{iid}/", _item_dir_for(iid, shared=False, create=True))
        new_ids.append(iid)
    _restore_part_meshes(zf, mapping)
    return new_ids


def export_item_to_zip(item_id: str) -> bytes:
    """Export a single item from the active world as a ZIP.

    Shared-library items (`shared/items/`) ship with the game repo and are
    not exportable — they're already part of any checkout, distributing
    them again would just cause merge collisions.
    """
    from app.models.inventory import get_item

    item = get_item(item_id)
    if not item:
        raise ValueError(f"item not found: {item_id!r}")
    if item.get("_shared"):
        raise ValueError(
            f"item {item_id!r} is in the shared library — shared items "
            "are distributed with the game, not via export/marketplace"
        )

    item_clean = _strip_runtime_keys(item)
    scope = "world"
    # A chain or belt brings its world-local part items and their accepted meshes (design G): the rows follow the
    # host, ``manifest.parts`` names them, the importer accepts no other extra row.
    part_rows = _world_part_rows([item])

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        files = _write_item_files(zf, item)
        for part in part_rows:
            files.extend(_write_item_files(zf, part))
        files.extend(_write_part_meshes(zf, _linked_part_ids([item])))
        zf.writestr(
            "db/items.json",
            json.dumps([item_clean] + [_strip_runtime_keys(p) for p in part_rows], ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "item",
            "item_id": item_id,
            "parts": [p["id"] for p in part_rows],
            "exported_at": utc_now_iso(),
            "scope": scope,
            "files": sorted(files),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def export_items_to_bundle_zip(item_ids: List[str]) -> bytes:
    """Export multiple items as a single bundle ZIP.

    Shared-library items are rejected — they ship with the game repo.
    """
    from app.models.inventory import get_item

    if not item_ids:
        raise ValueError("no item ids given")

    items: List[Dict[str, Any]] = []
    scopes: Dict[str, str] = {}
    for iid in item_ids:
        it = get_item(iid)
        if not it:
            raise ValueError(f"item not found: {iid!r}")
        if it.get("_shared"):
            raise ValueError(
                f"item {iid!r} is in the shared library — drop it from the bundle"
            )
        items.append(it)
        scopes[iid] = "world"
    # The hosts' world-local part items come along (design G).
    part_rows = _world_part_rows(items)
    for part in part_rows:
        scopes[part["id"]] = "world"
    linked = _linked_part_ids(items)
    items.extend(part_rows)
    from app.core.accessory_parts import is_part

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        all_files: List[str] = []
        for it in items:
            all_files.extend(_write_item_files(zf, it))
        all_files.extend(_write_part_meshes(zf, linked))
        cleaned = [_strip_runtime_keys(it) for it in items]
        zf.writestr(
            "db/items.json",
            json.dumps(cleaned, ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "item_bundle",
            "items": [it["id"] for it in items],
            "parts": [it["id"] for it in items if is_part(it)],
            "scopes": scopes,
            "exported_at": utc_now_iso(),
            "files": sorted(all_files),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _next_free_item_id(base: str, taken: set) -> str:
    """Append a numeric suffix until the id is free."""
    if base not in taken:
        return base
    suffix = 2
    while f"{base}_{suffix}" in taken:
        suffix += 1
    return f"{base}_{suffix}"


def _existing_item_ids() -> set:
    from app.models.inventory import list_items, list_shared_items
    ids = {it.get("id") for it in list_items() if it.get("id")}
    ids.update(it.get("id") for it in list_shared_items() if it.get("id"))
    return ids


def _persist_imported_item(
    item: Dict[str, Any],
    *,
    target: str,
    overwrite: bool,
) -> Tuple[str, bool]:
    """Insert/replace an item row. Returns (final_id, renamed).

    `target` is 'world' or 'shared'. On overwrite=True an existing id is kept
    and its data replaced; on overwrite=False a new id with suffix is used.
    """
    from app.models.inventory import (
        _save_items,
        _load_shared_items,
        _save_shared_items,
        delete_item,
    )

    from app.models.inventory import require_item_id

    item = _strip_runtime_keys(item)
    # The id becomes a DB key AND the name of the directory the ZIP's files
    # are written into — it is checked here, before either happens.
    original_id = require_item_id(item.get("id") or "")

    taken = _existing_item_ids()
    renamed = False
    final_id = original_id
    if original_id in taken:
        if overwrite:
            delete_item(original_id)
        else:
            final_id = _next_free_item_id(original_id, taken)
            renamed = final_id != original_id

    item["id"] = final_id
    item.setdefault("created_at", utc_now_iso())

    if target == "shared":
        from app.models.inventory import item_write_lock
        with item_write_lock():  # the library is one file, rewritten whole
            shared = _load_shared_items()
            shared.append(item)
            _save_shared_items(shared)
    else:
        # Single-item UPSERT — _save_items iterates rows and upserts each.
        _save_items([item])
    return final_id, renamed


def _restore_item_files(
    zf: zipfile.ZipFile, original_id: str, final_id: str, *, shared: bool
) -> int:
    """Copy ZIP files for one item into its (possibly renamed) target dir."""
    from app.core.paths import get_shared_dir, get_storage_dir
    from app.models.inventory import require_item_id

    # Belt and braces around an `rmtree` on a path built from ZIP content:
    # the id is filtered (require_item_id, also inside _item_dir_for) AND the
    # resolved directory has to sit under the items directory it belongs to.
    # A rmtree one directory too high would take the whole storage with it.
    require_item_id(final_id)
    require_item_id(original_id)
    dst_dir = _item_dir_for(final_id, shared=shared, create=True)
    base = ((get_shared_dir() if shared else get_storage_dir()) / "items")
    try:
        resolved = dst_dir.resolve()
        inside = resolved.is_relative_to(base.resolve()) and resolved != base.resolve()
    except (OSError, ValueError):
        inside = False
    if not inside:
        raise ValueError(f"item file target outside the items directory: {dst_dir}")
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"files/{original_id}/"
    count = 0
    for member in zf.namelist():
        if not member.startswith(prefix):
            continue
        rel = member[len(prefix):]
        safe = _safe_relpath(rel)
        if not safe:
            continue
        target = dst_dir / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(member))
        count += 1
    return count


def import_item_from_zip(
    content: bytes,
    *,
    target: str = "auto",
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Import a single-item ZIP. `target` ∈ {'auto', 'world', 'shared'}."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    manifest = _read_manifest(zf, "item")
    rows = json.loads(zf.read("db/items.json"))
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("db/items.json must contain the item (and its part items)")
    item = rows[0]
    from app.models.inventory import require_item_id
    original_id = require_item_id(item.get("id") or manifest.get("item_id") or "")
    if manifest.get("item_id") and original_id != manifest.get("item_id"):
        raise ValueError("db/items.json: the first row must be the manifest's item")
    # Rows past the host: only the part items the manifest names (design G) — checked before anything is written.
    part_rows = rows[1:]
    _check_part_rows(part_rows, manifest.get("parts") or [])
    for row in part_rows:
        require_item_id(row.get("id") or "")

    if overwrite is False and original_id in _existing_item_ids():
        raise FileExistsError(
            f"Item '{original_id}' already exists. "
            f"Re-import with overwrite=true to replace, "
            f"or it will be imported under a suffixed id."
        )

    effective_target = target
    if effective_target == "auto":
        effective_target = manifest.get("scope") or "world"
    if effective_target not in ("world", "shared"):
        effective_target = "world"

    # Parts first: a part whose id is taken by the same part (byte-identical image) is reused; otherwise it arrives
    # under a suffixed id and the host links that one. A part is never overwritten — other hosts may use it.
    mapping: Dict[str, str] = {}
    for row in part_rows:
        rid = row["id"]
        if _same_part_exists(row, _zip_image_sha(zf, "files/", row)):
            mapping[rid] = rid
            continue
        part_final, _renamed = _persist_imported_item(row, target=effective_target, overwrite=False)
        _restore_item_files(zf, rid, part_final, shared=(effective_target == "shared"))
        mapping[rid] = part_final
    final_id, renamed = _persist_imported_item(
        _remap_row(item, mapping), target=effective_target, overwrite=overwrite,
    )
    file_count = _restore_item_files(
        zf, original_id, final_id, shared=(effective_target == "shared"),
    )
    meshes = _restore_part_meshes(zf, mapping)
    zf.close()
    logger.info(
        "Item import: %s → %s (%s, files=%d, renamed=%s)",
        original_id, final_id, effective_target, file_count, renamed,
    )
    return {
        "status": "success",
        "item_id": final_id,
        "original_id": original_id,
        "scope": effective_target,
        "renamed": renamed,
        "files_imported": file_count,
        "parts": mapping,
        "part_meshes_imported": meshes,
    }


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

def export_rule_to_zip(rule_id: str) -> bytes:
    """Export a single rule as a ZIP. Rules carry no files — manifest only.

    Shared baseline rules (origin=shared, lives in shared/rules/rules.json)
    ship with the repo and cannot be exported.
    """
    from app.models.rules import get_rule
    rule = get_rule(rule_id)
    if not rule:
        raise ValueError(f"rule not found: {rule_id!r}")
    return export_rule_snapshot_to_zip(rule)


def export_rule_snapshot_to_zip(rule: Dict[str, Any]) -> bytes:
    """Serialize exactly the server-resolved snapshot authorized by the caller.

    No by-ID reload may occur between authorization and serialization. The
    snapshot is a core argument, never an accepted HTTP request payload.
    """
    rule_id = rule["id"]
    if rule.get("_origin") == "shared":
        raise ValueError(
            f"rule {rule_id!r} is part of the shared baseline — shared rules "
            "are distributed with the game, not via export/marketplace"
        )
    rule_clean = {k: v for k, v in rule.items() if not k.startswith("_")}
    scope = "world"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "db/rules.json",
            json.dumps([rule_clean], ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "rule",
            "rule_id": rule_id,
            "scope": scope,
            "exported_at": utc_now_iso(),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _existing_rule_ids() -> set:
    from app.models.rules import load_rules
    return {r.get("id") for r in load_rules() if r.get("id")}


def import_rule_from_zip(
    content: bytes,
    *,
    target: str = "auto",
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Import a validated rule, preserving old rows until the replacement commits.

    Influence cannot overwrite an ID owned only by the other layer: that is a
    deliberate layer move, not an atomic single-layer import.
    """
    from app.models.rules import (
        add_rule, delete_rule, validate_rule_write, _load_shared_rules, _load_world_rules,
    )

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            manifest = _read_manifest(zf, "rule")
            rows = json.loads(zf.read("db/rules.json"))
    except (zipfile.BadZipFile, KeyError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError) as e:
        raise ValueError(f"Invalid rule ZIP: {e}") from e
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("db/rules.json must contain exactly one rule object")
    rule = {k: v for k, v in rows[0].items() if not k.startswith("_")}
    if "id" not in rule:
        rule["id"] = manifest.get("rule_id")
    validate_rule_write(rule)
    original_id = rule.get("id")
    if not isinstance(original_id, str) or not original_id.strip():
        raise ValueError("Rule ID must be a nonempty string")
    effective_target = target if target != "auto" else manifest.get("scope", "world")
    if effective_target not in ("world", "shared"):
        effective_target = "world"

    layers = {"world": _load_world_rules(strict=True), "shared": _load_shared_rules(strict=True)}
    entries = {layer: next((r for r in values if r.get("id") == original_id), None)
               for layer, values in layers.items()}
    exists = any(entry is not None for entry in entries.values())
    other = "shared" if effective_target == "world" else "world"
    cross_layer = entries[effective_target] is None and entries[other] is not None
    if exists and not overwrite:
        raise FileExistsError(
            f"Rule '{original_id}' already exists. Re-import with overwrite=true to replace.")
    if cross_layer and (rule.get("type") == "influence" or entries[other].get("type") == "influence"):
        raise FileExistsError(
            f"Rule '{original_id}' exists in the {other} layer. "
            "Use the Rules editor layer move instead of cross-layer import overwrite.")
    # Same-layer writes are a single transactional upsert, with no pre-delete.
    created = add_rule(rule, target_dir=effective_target)
    if cross_layer:
        delete_rule(original_id, target_dir=other)
    logger.info("Rule import: %s (%s, overwrite=%s)", original_id, effective_target, overwrite)
    return {"status": "success", "rule_id": created["id"],
            "scope": effective_target, "overwritten": exists and overwrite}


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------

def _referenced_prop_ids(loc: Dict[str, Any]) -> List[str]:
    """Every prop id the location NAMES, sorted.

    Three places store one: a furnishing placement (``layout.props[].prop_id``),
    the optional frame/leaf prop of a wall opening
    (``layout.openings[].prop_id``, world_ops._sanitize_opening) and the
    location's own ``default_door_prop_id``, which fills every door that names
    none (2026-08-27). All three are stored references, so all three are a
    DEPENDENCY of the pack — a prop that does not travel renders as "missing"
    forever on the far side.

    The GROUND room is an ordinary member of ``rooms`` and its reduced layout
    (§ A13a) carries ``props`` like any other, so it is covered by walking the
    room list; there is no second place to look.
    """
    out: Set[str] = set()
    default_door = str(loc.get("default_door_prop_id") or "").strip()
    if default_door:
        out.add(default_door)
    for room in (loc.get("rooms") or []):
        if not isinstance(room, dict):
            continue
        layout = room.get("layout")
        if not isinstance(layout, dict):
            continue
        for key in ("props", "openings"):
            for entry in (layout.get(key) or []):
                if not isinstance(entry, dict):
                    continue
                pid = (entry.get("prop_id") or "").strip()
                if pid:
                    out.add(pid)
    return sorted(out)


def export_location_to_zip(location_id: str) -> bytes:
    """Export a location as a ZIP: DB row + rooms + gallery, plus everything
    the rooms reference — 3D models, placed props and room items."""
    from app.models.world import (
        get_location_by_id, resolve_location, get_gallery_dir,
    )
    loc = get_location_by_id(location_id) or resolve_location(location_id)
    if not loc:
        raise ValueError(f"location not found: {location_id!r}")
    canonical_id = loc.get("id") or location_id

    gallery_dir = get_gallery_dir(canonical_id)
    file_entries: List[str] = []

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if gallery_dir.exists():
            for fp in sorted(gallery_dir.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(gallery_dir).as_posix()
                arcname = f"files/gallery/{rel}"
                zf.write(fp, arcname)
                file_entries.append(f"gallery/{rel}")

        # 3D models: what the stores RESOLVE for the building and every room
        # (selected tiers + sidecars + lattices + selection.json), never the
        # gallery history. The stems come from the rooms, not from the file
        # names — a purely numeric room id makes "room_<id>.glb" and
        # "room_<id>_<ts>.glb" ambiguous. Clones redirect to their template's
        # store, same as the gallery does.
        from app.core.location_model3d import _model_dir, _owner_id, _stem
        from app.core.model_store import export_files as model_export_files
        model_dir = _model_dir(_owner_id(canonical_id))
        model3d_count = 0
        if model_dir.exists():
            stems = [_stem()] + [
                _stem(str(room.get("id") or ""))
                for room in (loc.get("rooms") or [])
                if isinstance(room, dict) and room.get("id")]
            sel_path = model_dir / "selection.json"
            try:
                sel = json.loads(sel_path.read_text(encoding="utf-8")) if sel_path.exists() else {}
            except (OSError, ValueError):
                sel = {}
            if isinstance(sel, dict):
                stems += [str(k) for k in sel]
            for fp in model_export_files(model_dir, stems):
                zf.write(fp, f"files/model3d/{fp.relative_to(model_dir).as_posix()}")
                model3d_count += 1

        # Referenced props travel as a dependency — a placement without its prop
        # renders as "missing" forever (room_recipe.py:395).
        # Same file set as a single prop export (props.export_files).
        from app.core.props import _prop_dir, read_sidecar
        from app.core.props import export_files as prop_export_files
        loc = without_marks(copy.deepcopy(loc))
        tagged_props: Set[str] = set()
        for room in (loc.get("rooms") or []):
            if not isinstance(room, dict):
                continue
            layout = room.get("layout")
            if not isinstance(layout, dict) or not isinstance(layout.get("props"), list):
                continue
            kept_props = []
            for p in layout["props"]:
                pid = (p.get("prop_id") or "").strip() if isinstance(p, dict) else ""
                if pid and (pid in tagged_props or read_sidecar(pid, read_only=True).get("quest_run")):
                    tagged_props.add(pid)
                    continue
                kept_props.append(p)
            layout["props"] = kept_props
        prop_ids = _referenced_prop_ids(loc)
        bundled_props: List[str] = []
        for pid in prop_ids:
            if read_sidecar(pid, read_only=True).get("quest_run"):
                continue
            d = _prop_dir(pid)
            files = prop_export_files(pid) if d else []
            if not files:
                continue
            for fp in files:
                _write_prop_file(zf, fp, f"props/{pid}/{fp.relative_to(d).as_posix()}")
            bundled_props.append(pid)

        # Room items (rooms[].items[].item_id) — same embed shape as character ZIPs.
        item_ids = sorted({
            (it.get("item_id") or "").strip()
            for room in (loc.get("rooms") or [])
            for it in (room.get("items") or [])
            if isinstance(it, dict) and (it.get("item_id") or "").strip()
        })
        embedded_items = embed_world_items(zf, item_ids)

        zf.writestr(
            "db/location.json",
            json.dumps(loc, ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "location",
            "discovery_scale": "stat",
            "location_id": canonical_id,
            "location_name": loc.get("name", ""),
            "room_count": len(loc.get("rooms") or []),
            "image_count": sum(
                1 for f in file_entries
                if f.startswith("gallery/") and any(
                    f.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp")
                )
            ),
            "model3d_file_count": model3d_count,
            "prop_ids": bundled_props,
            "embedded_items": embedded_items,
            "exported_at": utc_now_iso(),
            "files": sorted(file_entries),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _free_location_name(name: str) -> str:
    """If `name` is taken, append `(2)`, `(3)`, …"""
    from app.models.world import list_locations
    taken = {(l.get("name") or "").strip() for l in list_locations()}
    if name not in taken:
        return name
    suffix = 2
    while f"{name} ({suffix})" in taken:
        suffix += 1
    return f"{name} ({suffix})"


def _remap_model3d_basename(name: str, room_id_map: Dict[str, str]) -> str:
    """``room_<old>…`` -> ``room_<new>…`` (filename OR bare stem).

    The model store names its files after the SUBJECT: ``building[_<ts>]`` for
    the location shell, ``room_<room_id>[_<ts>]`` for a room — plus a ``.json``
    sidecar per file and the ``selection.json`` keys, which are bare stems.
    Import mints new room ids, so every one of those names has to follow;
    ``building*`` and anything else is left alone.
    """
    if not name.startswith("room_"):
        return name
    rest = name[len("room_"):]
    for old, new in room_id_map.items():
        if old and (rest == old or rest.startswith(old + "_") or rest.startswith(old + ".")):
            return "room_" + new + rest[len(old):]
    return name


def remap_room_refs(loc: Dict[str, Any], room_id_map: Dict[str, str]) -> None:
    """Point every stored ROOM REFERENCE at the freshly minted id.

    An import and a copy mint a new id for every room but the reserved ones, so
    a reference that still names the SOURCE's id is a dangling one — the
    same class of bug the ``gallery_meta`` remap fixes for images.
    ``entry_room`` is remapped by the caller; the references inside the geometry
    are:

    * ``rooms[].layout.openings[].to`` and ``map3d.hull_openings[].to`` — an
      opening's connectivity target. The literal ``outside`` is not a room and is left alone; so is any other
      id the map does not know, which then simply stays dangling instead of
      being pointed at an unrelated room.
    """
    if not room_id_map:
        return
    map3d = loc.get("map3d")
    opening_lists = [map3d.get("hull_openings")] if isinstance(map3d, dict) else []
    for room in (loc.get("rooms") or []):
        layout = room.get("layout") if isinstance(room, dict) else None
        if isinstance(layout, dict):
            opening_lists.append(layout.get("openings"))
    for openings in opening_lists:
        for op in (openings if isinstance(openings, list) else []):
            if isinstance(op, dict) and op.get("to") in room_id_map:
                op["to"] = room_id_map[op["to"]]


def _sanitize_imported_location(loc: Dict[str, Any]) -> List[str]:
    """Run the location's geometry through the WORLD'S OWN sanitizers, in
    place, and report in plain words what did not survive.

    THE IMPORTER NEVER WRITES RAW JSON INTO THE WORLD. ``_save_world_data``
    stores a location dict verbatim in the ``meta`` blob, so a ZIP is a direct
    write path into the world — without this step an archive could put a shape
    into the DB that no editor, no API call and no map-layout apply could ever
    produce. These are the exact same functions the ordinary save path uses
    (``world_ops.create_location_with_extras`` /
    ``update_location_with_extras`` / ``layout_apply``), so a pack cannot
    store what the admin UI could not.

    NO MIGRATION, BY DOCTRINE. A pre-v6 archive is not translated: what the
    sanitizer refuses is DROPPED, and every drop is named in the returned
    warnings so the user sees what fell away instead of finding a silently
    emptied room later. The two that bite hardest:

    * ``map3d.plan_width_m`` is not an input at all any more — it is DERIVED
      from the drawn boundary (v6 Nr. 2). A submitted value is ignored and the
      width recomputed here, so an archive can never smuggle a width that
      contradicts its own outline.
    * a boundary opening's ``edge`` is a 0-based INDEX into that boundary
      (v6 Nr. 5). The letters N/S/E/W have no reader left, so such an entry is
      dropped, and so is an index the outline does not have.
    """
    from app.core.place_group_migration import rename_place_groups
    from app.core.world_ops import (_GROUND_FORBIDDEN, _sanitize_map3d,
                                    _sanitize_room_layout,
                                    sanitize_ground_layout)
    from app.models.world import GROUND_ROOM_ID

    warnings: List[str] = []

    if "map3d" in loc:
        raw = loc.get("map3d")
        if not isinstance(raw, dict):
            loc.pop("map3d", None)
            warnings.append("map3d dropped — it is not an object")
        elif raw:
            clean = _sanitize_map3d(raw)
            raw_bo = raw.get("boundary_openings")
            n_raw = len(raw_bo) if isinstance(raw_bo, list) else 0
            n_clean = len(clean.get("boundary_openings") or [])
            if n_clean < n_raw:
                warnings.append(
                    f"map3d: {n_raw - n_clean} of {n_raw} boundary opening(s) "
                    "dropped — since contract v6 an edge is a 0-based INDEX "
                    "into the drawn boundary; letter edges (N/S/E/W) and "
                    "indices the boundary does not have have no reader left")
            if raw.get("boundary") and not clean.get("boundary"):
                warnings.append(
                    "map3d: the boundary was dropped — fewer than 3 distinct "
                    "points, or a shape with no extent, encloses no area")
            raw_width = raw.get("plan_width_m")
            new_width = clean.get("plan_width_m")
            if raw_width is not None and new_width != raw_width:
                warnings.append(
                    f"map3d: the stored plan_width_m ({raw_width!r}) was "
                    "ignored — it is DERIVED from the drawn boundary, never "
                    f"imported (now: {new_width!r})")
            gone = sorted(set(raw) - set(clean)
                          - {"boundary", "boundary_openings", "plan_width_m"})
            if gone:
                warnings.append(
                    "map3d: field(s) the v6 contract no longer knows were "
                    "dropped: " + ", ".join(gone))
            if clean:
                loc["map3d"] = clean
            else:
                loc.pop("map3d", None)
                warnings.append(
                    "map3d: nothing survived — the location has no area and "
                    "lands on the map as a bare pin")

    for room in (loc.get("rooms") or []):
        if not isinstance(room, dict) or "layout" not in room:
            continue
        raw = room.get("layout")
        label = str(room.get("name") or room.get("id") or "?")
        is_ground = room.get("id") == GROUND_ROOM_ID
        if is_ground:
            clean = sanitize_ground_layout(raw)
            stripped = ([k for k in _GROUND_FORBIDDEN if k in raw]
                        if isinstance(raw, dict) else [])
            if stripped:
                warnings.append(
                    "ground layout: room-geometry field(s) dropped ("
                    + ", ".join(stripped)
                    + ") — the ground has no rect, its frame IS the location "
                      "(§ A13a)")
        else:
            clean = _sanitize_room_layout(raw)
            if raw and not clean:
                warnings.append(
                    f"room '{label}': the whole layout was dropped — x/y/w/d "
                    "in METRES are what makes a layout (contract v6 Nr. 2)")
        # A place type names a BODY SHAPE since plan-platztypen.md E1, so a
        # pack authored before it carries `bed`/`floor`/`counter` markers. They
        # are RENAMED, not dropped: the boot migration ran long before this
        # import, and scene_recipe skips a marker whose group the catalog does
        # not know SILENTLY — the room would arrive without its seats and
        # nothing would say so. Same one-way transform, applied where the
        # markers land; not a fallback reader.
        if isinstance(clean, dict):
            n_renamed = rename_place_groups(clean.get("markers"))
            if n_renamed:
                warnings.append(
                    f"room '{label}': {n_renamed} marker(s) carried a retired "
                    "place type (bed/floor/counter) and were renamed to the "
                    "body-shape vocabulary (lie/stand)")
        if clean and isinstance(raw, dict):
            for key, what in (("props", "prop placement"),
                              ("markers", "marker"),
                              ("openings", "opening")):
                n_raw = len(raw.get(key) or [])
                n_clean = len(clean.get(key) or [])
                if n_clean < n_raw:
                    warnings.append(
                        f"room '{label}': {n_raw - n_clean} of {n_raw} "
                        f"{what}(s) dropped by the sanitizer")
        if clean:
            room["layout"] = clean
        else:
            room.pop("layout", None)

    return warnings


def _fraction_era_reason(loc: Dict[str, Any]) -> Optional[str]:
    """Why a location dict is a FRACTION-ERA pack — or ``None`` when it is not.

    Before contract v6 (the metre wave, 2026-08-19) a room rectangle was a
    SHARE 0…1 of ``map3d.plan_width_m`` and ``map3d.outline`` a fraction
    polygon. Since v6 every length is metres and ``plan_width_m`` is DERIVED
    from ``map3d.boundary`` — a v6 save never stores a width without one.
    The v6 sanitizers cannot tell 0.26 (a share) from 0.26 (metres), so such
    a pack sailed through them and arrived as centimetre rooms pushed onto
    the pin, with no warning at all. This is the detector the sanitizers lack;
    the importer REFUSES on it (no migration, by doctrine — same as the
    grid-era refusal in :func:`import_map_layout_from_zip`).

    Two signatures, either suffices:

    * a stored ``plan_width_m`` and no ``boundary`` — impossible after v6;
    * a fraction ``outline`` (every coordinate in 0…1, no ``boundary``) AND
      every room rectangle within 0…1 — a drawn floor plan a metre across.

    A single small room on its own is NOT proof (a garden shed is 0.8 m wide
    and legitimately so), which is why the second rule needs the outline.
    """
    m3 = loc.get("map3d")
    m3 = m3 if isinstance(m3, dict) else {}
    has_boundary = bool(m3.get("boundary"))
    if has_boundary:
        return None
    if m3.get("plan_width_m") is not None:
        return ("map3d.plan_width_m is stored without a boundary — since v6 "
                "the width is derived from the drawn boundary and never saved "
                "on its own")

    def _unit(v: Any) -> bool:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return False
        return 0.0 <= f <= 1.0

    outline = m3.get("outline")
    if not (isinstance(outline, list) and len(outline) >= 3 and all(
            isinstance(pt, (list, tuple)) and len(pt) == 2
            and _unit(pt[0]) and _unit(pt[1]) for pt in outline)):
        return None
    rects = [room.get("layout") for room in (loc.get("rooms") or [])
             if isinstance(room, dict) and isinstance(room.get("layout"), dict)
             and room.get("layout", {}).get("w") is not None]
    if rects and all(_unit(r.get(k)) for r in rects for k in ("x", "y", "w", "d")):
        return ("map3d.outline and every room rectangle lie within 0…1 — a "
                "floor plan one metre across is a fraction plan")
    return None


def import_location_from_zip(content: bytes) -> Dict[str, Any]:
    """Import a location ZIP. Always creates a new location (new UUID).

    Everything the rooms reference travels with it: gallery files land in a
    fresh `world_gallery/<new-id>/` directory, the 3D models in
    `locations/<new-id>/model3d/` (renamed to the new room ids), bundled props
    are installed unless the world already has them, and embedded room items
    are created unless they already exist. A placement whose prop is neither
    bundled nor present is reported in `props_missing` — never swallowed.

    THE GEOMETRY GOES THROUGH THE WORLD'S OWN SANITIZERS
    (:func:`_sanitize_imported_location`) before the first byte reaches the DB,
    and what they refuse is reported in `warnings` rather than translated —
    see that function for the no-migration doctrine this rests on.

    The location itself lands UNPLACED; the user positions it in the map
    editor. The known_locations status is NOT auto-granted to existing
    characters — discovery happens organically on entry (memory:
    project_known_locations_strict).
    """
    import uuid
    from app.models.world import (
        GROUND_ROOM_ID, ensure_floor_rooms,
        get_gallery_dir, is_floor_room, upsert_location, world_write_lock,
    )

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    manifest = _read_manifest(zf, "location")
    loc = json.loads(zf.read("db/location.json"))
    if not isinstance(loc, dict):
        raise ValueError("db/location.json must be an object")
    without_marks(loc)
    # REFUSED, not translated: a fraction-era plan would pass the metre
    # sanitizers unnoticed and arrive as centimetre rooms on the pin.
    reason = _fraction_era_reason(loc)
    if reason:
        raise ValueError(
            "fraction-era location pack — its floor plan stores room rectangles "
            "as shares of the plan width (contract before v6, 2026-08-19), not "
            "metres, and would import as centimetre rooms; no longer importable. "
            f"Export the location again from a current world. ({reason})")

    # Validate every bundled action document before creating a location or
    # touching any dependency directory. Both pack forms use the same ingress.
    from app.core.props import _prop_dir, safe_prop_id
    bundled_payloads = {}
    bundled_directory_ids = {}
    dependency_issues = []
    for entry in zf.infolist():
        member = entry.filename
        if not member.startswith("props/") or member.count("/") < 2:
            continue
        _, raw_pid, relative = member.split("/", 2)
        pid = safe_prop_id(raw_pid)
        if not pid:
            continue
        previous = bundled_directory_ids.setdefault(pid, raw_pid)
        if previous != raw_pid:
            raise ValueError(f"duplicate canonical prop directory: {pid}")
        safe = _prop_payload_path(relative)
        if not safe:
            continue
        payload = bundled_payloads.setdefault(pid, {})
        if safe in payload:
            raise ValueError(f"duplicate prop destination: {pid}/{safe}")
        try:
            payload[safe] = zf.read(entry)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError) as error:
            raise ValueError(f"unreadable bundled prop {pid}: {error}") from error
    action_warnings = []
    for pid, payload in bundled_payloads.items():
        action_warnings.extend(_normalize_prop_payload(payload, pid))
        existing = _prop_dir(pid)
        if existing and existing.is_dir():
            incoming = json.loads(payload["sidecar.json"])
            try:
                local = json.loads((existing / "sidecar.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                local = {}
            # Do not mistake an ID collision for compatible action dependency.
            from app.core.props import _document_revision
            if _document_revision(incoming) != _document_revision(local):
                dependency_issues.append({"prop_id": pid, "code": "incompatible_prop_dependency"})
                for room in loc.get("rooms") or []:
                    for placement in (room.get("layout") or {}).get("props") or []:
                        if safe_prop_id(str(placement.get("prop_id") or "")) == pid:
                            placement["action_dependency_invalid"] = True
    if manifest.get("discovery_scale") != "stat":
        for room in loc.get("rooms") or []:
            for placement in room.get("items") or []:
                if placement.get("hidden"):
                    placement["discovery_difficulty"] = 101

    # Fresh ids: the imported location gets a new id.
    new_loc_id = uuid.uuid4().hex[:8]
    loc["id"] = new_loc_id

    rooms = loc.get("rooms") or []
    room_id_map: Dict[str, str] = {}
    for room in rooms:
        old_id = room.get("id") or ""
        # The ground room's id is RESERVED, not authored — every location has
        # exactly this one and the code addresses it by the constant. Renaming
        # it would leave the import with a nameless ordinary room and NO
        # ground. It maps to itself, which makes the model3d remap a no-op for
        # its files as well. A corridor id carries its storey the same way
        # (``__floor__-1``): renamed, the pack's corridor would arrive as an
        # ordinary room AND ``ensure_floor_rooms`` would append a second,
        # empty one below (spec § 4).
        reserved = old_id == GROUND_ROOM_ID or is_floor_room(old_id)
        new_id = old_id if reserved else uuid.uuid4().hex[:8]
        room_id_map[old_id] = new_id
        room["id"] = new_id
        # Rooms can carry prompt_changed flag; re-trigger generation on import.
        if room.get("image_prompt_day") or room.get("image_prompt_night"):
            room["prompt_changed"] = True
    if loc.get("entry_room") and loc["entry_room"] in room_id_map:
        loc["entry_room"] = room_id_map[loc["entry_room"]]
    # The remaining room references sit inside the geometry, and the geometry
    # itself only reaches the DB through the world's own sanitizers — see
    # _sanitize_imported_location for why a ZIP is a write path that must not
    # bypass them.
    remap_room_refs(loc, room_id_map)
    sanitize_warnings = _sanitize_imported_location(loc)
    sanitize_warnings.extend(
        f'{issue["prop_id"]}: incompatible action dependency; placed actions blocked'
        for issue in dependency_issues)
    sanitize_warnings.extend(action_warnings)
    # The corridor of every used storey, after the sanitizers settled the room
    # layouts: a pack exported from a world that predates them carries none,
    # and the reserved ids are the server's to bring (spec § 2.2). Nobody
    # stands in a location that is being created, so nothing is evicted.
    ensure_floor_rooms(loc.setdefault("rooms", []), loc.get("map3d"))

    # The free name and the insert belong together — under the world write
    # lock nothing can take the name in between — and only the ONE new
    # location is written: an import must not touch, let alone delete, the
    # places that were already there.
    with world_write_lock:
        loc["name"] = _free_location_name((loc.get("name") or "Imported location").strip())
        if loc.get("image_prompt_day") or loc.get("image_prompt_night"):
            loc["prompt_changed"] = True
        # Placement is reset — the import lands unplaced (pos_x IS NULL); the
        # user places it in the map editor. Without this the copy sits exactly
        # ON the original. What a variant put aside for its own pictures
        # (core.variant_pictures) says nothing about a copy.
        for key in ("pos_x", "pos_z", "yaw_deg", "pictures_aside"):
            loc.pop(key, None)
        upsert_location(loc, sync_world=True)

    # Move gallery files
    gallery_dir = get_gallery_dir(new_loc_id)
    if gallery_dir.exists():
        shutil.rmtree(gallery_dir)
    gallery_dir.mkdir(parents=True, exist_ok=True)
    file_count = 0
    prefix = "files/gallery/"
    for member in zf.namelist():
        if not member.startswith(prefix):
            continue
        rel = member[len(prefix):]
        safe = _safe_relpath(rel)
        if not safe:
            continue
        target = gallery_dir / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(member))
        file_count += 1

    # Remap the image→room mapping in gallery_meta.json to the new room ids.
    # The file is copied verbatim and still references the OLD room ids; without
    # this the imported room images stay orphaned (each room falls back to the
    # location default), which reads as "room images were not imported".
    # The image TYPES are carried verbatim too, so the same block renames the
    # retired bare ``building`` type: a pack exported before 2026-09-02 (or from
    # another install) still carries it, and the boot migration only runs at the
    # next start — until then the imported building image would belong to no
    # view at all.
    meta_path = gallery_dir / "gallery_meta.json"
    if meta_path.exists():
        try:
            from app.models.world import rewrite_building_types
            gmeta = json.loads(meta_path.read_text(encoding="utf-8"))
            rooms_map = gmeta.get("rooms")
            changed = False
            if room_id_map and isinstance(rooms_map, dict) and rooms_map:
                gmeta["rooms"] = {
                    img: room_id_map.get(rid, rid) for img, rid in rooms_map.items()
                }
                changed = True
            # Written when EITHER half changed — the two are independent.
            if rewrite_building_types(gmeta):
                changed = True
            if changed:
                meta_path.write_text(
                    json.dumps(gmeta, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        except Exception as e:
            logger.warning("Location import: gallery_meta remap/rewrite failed: %s", e)

    # 3D models. The import is always a standalone copy, so the model store's
    # owner is the new location id itself. The files are named after the OLD
    # room ids — every basename goes through the remap; a tier file may sit in
    # a subdirectory, so only the basename is touched, never the path.
    from app.core.location_model3d import _model_dir
    model_prefix = "files/model3d/"
    model_dir: Optional[Path] = None
    model3d_files = 0
    written_models: List[Path] = []
    for member in zf.namelist():
        if not member.startswith(model_prefix):
            continue
        safe = _safe_relpath(member[len(model_prefix):])
        if not safe:
            continue
        if model_dir is None:
            model_dir = _model_dir(new_loc_id, create=True)
        head, _sep, base = safe.rpartition("/")
        new_base = _remap_model3d_basename(base, room_id_map)
        target = model_dir / (f"{head}/{new_base}" if head else new_base)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(member))
        written_models.append(target)
        model3d_files += 1
    _reanchor_surfaces(written_models)

    # selection.json names the ACTIVE file per stem ({stem: {tier: filename}}) —
    # both sides carry old room ids and have to follow the rename, or the
    # imported rooms serve nothing.
    if model_dir is not None and room_id_map:
        sel_path = model_dir / "selection.json"
        if sel_path.exists():
            try:
                sel = json.loads(sel_path.read_text(encoding="utf-8"))
                if isinstance(sel, dict):
                    sel = {
                        _remap_model3d_basename(stem, room_id_map): (
                            {tier: _remap_model3d_basename(str(fn), room_id_map)
                             for tier, fn in tiers.items()}
                            if isinstance(tiers, dict) else tiers
                        )
                        for stem, tiers in sel.items()
                    }
                    sel_path.write_text(
                        json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as e:
                logger.warning("Location import: remap model3d selection failed: %s", e)

    # Bundled props are a DEPENDENCY, not content of their own: an existing
    # prop is never overwritten (other locations place the same id), a missing
    # one is installed, and a placement whose prop is neither is reported.
    bundled = sorted(bundled_payloads)
    props_imported: List[str] = []
    props_existing: List[str] = []
    for pid in bundled:
        dest = _prop_dir(pid)
        if dest is not None and dest.is_dir():
            props_existing.append(pid)          # never overwrite an existing prop
            continue
        dest = _prop_dir(pid, create=True)
        for relative, data in bundled_payloads[pid].items():
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        _reanchor_surfaces(dest.iterdir())
        props_imported.append(pid)

    # Read from the SANITIZED location: a placement the sanitizer already threw
    # away (a prop id the store would refuse) is no longer a dependency, and
    # reporting it as "missing" would send the user hunting for a prop that
    # nothing references any more. That drop is reported on its own, in
    # `warnings`.
    referenced = set(_referenced_prop_ids(loc))
    props_missing = sorted(
        pid for pid in referenced - set(bundled)
        if not (_prop_dir(pid) and _prop_dir(pid).is_dir()))
    if props_missing:
        logger.warning(
            "Location import: %s (id=%s) places props that are neither bundled "
            "nor known here — they will render as missing: %s",
            loc["name"], new_loc_id, ", ".join(props_missing),
        )

    # Room items — created only when this world does not have the id yet.
    items_imported = restore_embedded_items(zf)
    zf.close()

    logger.info(
        "Location import: %s (id=%s, %d gallery files, %d model files, "
        "%d props installed, %d items restored)",
        loc["name"], new_loc_id, file_count, model3d_files,
        len(props_imported), len(items_imported),
    )
    for line in sanitize_warnings:
        logger.warning("Location import %s: %s", new_loc_id, line)
    return {
        "status": "success",
        "location_id": new_loc_id,
        "location_name": loc["name"],
        "files_imported": file_count,
        "room_count": len(rooms),
        "model3d_files": model3d_files,
        "props_imported": props_imported,
        "props_existing": props_existing,
        "props_missing": props_missing,
        "action_dependency_issues": dependency_issues,
        "items_imported": items_imported,
        # What the sanitizers refused, in plain words. Empty for a pack from a
        # current world; non-empty is the no-migration doctrine made visible —
        # the UI shows these lines instead of letting the user find an emptied
        # room weeks later.
        "warnings": sanitize_warnings,
    }


# ---------------------------------------------------------------------------
# Props
# ---------------------------------------------------------------------------

def _write_prop_file(zf: zipfile.ZipFile, fp: Path, arcname: str) -> None:
    """One file of a prop into a pack. Its record travels without the mark of a prop made in play
    (``core.play_origin``): whoever imports the pack gets an authored prop; and without what a world variant
    notes about a model older than its spec (``props.MODEL_FACTS_KEY``), which nobody else reads."""
    if fp.name == "sidecar.json":
        from app.core.props import MODEL_FACTS_KEY, VARIANTS_KEY
        record = json.loads(fp.read_text(encoding="utf-8"))
        noted = [entry.pop(MODEL_FACTS_KEY, None) for entry in record.get(VARIANTS_KEY) or () if isinstance(entry, dict)]
        if record.pop(ORIGIN_KEY, None) is not None or any(note is not None for note in noted):
            zf.writestr(arcname, json.dumps(record, ensure_ascii=False, indent=2))
            return
    zf.write(fp, arcname)


def _normalize_prop_payload(payload: Dict[str, bytes], prop_id: str) -> List[str]:
    """Validate in memory before installation; retain canonical byte exports."""
    from app.core.prop_action_migration import normalize_import
    if "sidecar.json" not in payload:
        raise ValueError(f"{prop_id}: sidecar.json missing — not a prop export")
    try:
        original = json.loads(payload["sidecar.json"])
    except (ValueError, UnicodeError) as error:
        raise ValueError(f"{prop_id}: invalid sidecar JSON") from error
    if not isinstance(original, dict):
        raise ValueError(f"{prop_id}: sidecar must be an object")
    seeded = {k: v for k, v in original.items() if k != ORIGIN_KEY}
    seeded["id"] = prop_id
    from app.core.props import PropDocumentInvalid
    try:
        normalized = normalize_import(seeded)
    except PropDocumentInvalid as error:
        raise ValueError(f"{prop_id}: action dependencies/document invalid: "
                         + json.dumps(error.issues, ensure_ascii=False)) from error
    if "id" in original:
        normalized["id"] = original["id"]
    else:
        normalized.pop("id", None)
    if normalized != original:
        payload["sidecar.json"] = json.dumps(normalized, ensure_ascii=False, indent=2).encode()
    from app.core.prop_actions import derive_bindings
    repairs = sum(binding["validation"] == "repair_required"
                  for variant in normalized["model_variants"]
                  for binding in derive_bindings(normalized, variant))
    return ([f"{prop_id}: {repairs} action(s) without matching places"]
            if repairs else [])


def _reanchor_surfaces(paths: Any) -> None:
    """Re-bind the baked surface lattice of every imported model file to the
    file as it now lies on disk (new mtime, maybe a new name) — see
    :func:`model_surface.reanchor_imported`."""
    from app.core.model3d import MODEL_EXTS
    from app.core.model_surface import reanchor_imported
    for p in paths:
        p = Path(p)
        if p.is_file() and p.suffix.lower() in MODEL_EXTS:
            reanchor_imported(p)


def export_prop_to_zip(prop_id: str) -> bytes:
    """Export ONE prop of the active world as a ZIP.

    A prop is a pure file entity (``props/<prop_id>/``, no DB row), so the
    export is its file set under ``files/`` plus the manifest — exactly what
    :func:`props.export_files` names (master record, the meshes the gallery
    resolves with their companions, the source images), never the gallery
    history or the refine backups. Download, location pack and marketplace
    all carry this one set.
    """
    from app.core.props import _prop_dir, export_files, get_prop, safe_prop_id

    pid = safe_prop_id(prop_id)
    if not pid:
        raise ValueError(f"invalid prop id: {prop_id!r}")
    prop = get_prop(pid)
    if not prop:
        raise ValueError(f"prop not found: {prop_id!r}")
    if prop.get("quest_run"):
        raise ValueError(f"prop {pid!r} belongs to a running quest and is not exported")
    src = _prop_dir(pid)
    if src is None or not src.is_dir():
        raise ValueError(f"prop directory missing: {pid!r}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        files: List[str] = []
        for fp in export_files(pid):
            rel = fp.relative_to(src).as_posix()
            _write_prop_file(zf, fp, f"files/{rel}")
            files.append(rel)
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "prop",
            "prop_id": pid,
            "prop_name": prop.get("name") or pid,
            "exported_at": utc_now_iso(),
            "files": sorted(files),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def import_prop_from_zip(
    content: bytes,
    *,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Import a single-prop ZIP into the active world.

    The prop id is KEPT — room placements reference it by id, so a renamed
    prop would arrive orphaned. An id that already exists is therefore never
    silently duplicated: without ``overwrite`` the import reports
    ``{"status": "exists"}`` and changes nothing, with it the directory is
    replaced wholesale (stale meshes of the old prop must not survive).

    Every failure mode is a ``ValueError`` and every one of them happens
    BEFORE the first byte on disk changes — a broken ZIP never costs the
    prop that is already there.
    """
    # Action ingress is validated in memory, never after destructive replace.
    from app.core.props import _prop_dir, read_sidecar, safe_prop_id

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")
    try:
        manifest = _read_manifest(zf, "prop")
        raw_id = (manifest.get("prop_id") or "").strip()
        pid = safe_prop_id(raw_id)
        if not pid:
            raise ValueError(f"invalid prop id in manifest: {raw_id!r}")
        # The whole payload is decoded BEFORE anything on disk is touched: an
        # overwrite deletes the existing prop, and a ZIP that only fails
        # halfway through reading (CRC error, truncated member) would leave a
        # partial directory — possibly without the sidecar, i.e. a prop that
        # is no longer a prop. Nothing here is streamed, the archive already
        # sits in memory anyway.
        payload: Dict[str, bytes] = {}
        try:
            for entry in zf.infolist():
                member = entry.filename
                if not member.startswith("files/"):
                    continue
                safe = _prop_payload_path(member[len("files/"):])
                if not safe:
                    continue                      # Zip-Slip / directory entry
                if safe in payload:
                    raise ValueError(f"duplicate prop destination: {pid}/{safe}")
                payload[safe] = zf.read(entry)
        except (zipfile.BadZipFile, zlib.error, EOFError,
                OSError, RuntimeError) as e:
            # The exports are ZIP_DEFLATED, so a corrupt member usually fails
            # inside zlib (zlib.error) or runs out of stream (EOFError) —
            # neither is an OSError. RuntimeError = encrypted member. All of
            # them mean the same thing: the ZIP cannot be trusted. ValueError
            # keeps the routes' 400 mapping intact (BadZipFile & Co. would be
            # a 500).
            raise ValueError(f"unreadable ZIP member: {e}")
        # The master record is what MAKES a prop.
        if "sidecar.json" not in payload:
            raise ValueError("files/sidecar.json missing — not a prop export")
        action_warnings = _normalize_prop_payload(payload, pid)

        from app.core.props import _author_mutex
        with _author_mutex(pid):
            dst = _prop_dir(pid)
            if dst is not None and dst.is_dir():
                if not overwrite:
                    return {"status": "exists", "prop_id": pid}
                shutil.rmtree(dst, ignore_errors=True)

            dst = _prop_dir(pid, create=True)
            for rel, blob in payload.items():
                target = dst / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
            _reanchor_surfaces(dst.iterdir())
            count = len(payload)
    finally:
        zf.close()

    # The canonical document was validated before the destination was replaced.
    name = read_sidecar(pid).get("name") or manifest.get("prop_name") or pid
    logger.info("Prop import: %s (%s, files=%d)", pid, name, count)
    return {
        "status": "success",
        "prop_id": pid,
        "prop_name": name,
        "files_imported": count,
        "warnings": action_warnings,
    }


# ---------------------------------------------------------------------------
# States (prompt-filters block)
# ---------------------------------------------------------------------------

def export_states_to_zip() -> bytes:
    """Export the whole world-level prompt-filters block as a single ZIP."""
    from app.core.prompt_filters import _load_world
    rows = _load_world()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "db/prompt_filters.json",
            json.dumps(rows, ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "states",
            "count": len(rows),
            "exported_at": utc_now_iso(),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _upsert_prompt_filter(conn, entry: Dict[str, Any]) -> None:
    """Insert/update a single prompt_filters row. Mirrors prompt_filters_save."""
    drops = entry.get("drop_blocks") or []
    if not isinstance(drops, list):
        drops = []
    meta = entry.get("meta") or {}
    from app.core.prompt_filters import validate_bone_pose
    bone_pose = validate_bone_pose(entry.get("bone_pose", {}))
    conn.execute(
        """
        INSERT INTO prompt_filters (id, condition, label, drop_blocks,
                                    prompt_modifier, enabled, meta,
                                    icon, image_modifier, bone_pose)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            condition=excluded.condition,
            label=excluded.label,
            drop_blocks=excluded.drop_blocks,
            prompt_modifier=excluded.prompt_modifier,
            enabled=excluded.enabled,
            meta=excluded.meta,
            icon=excluded.icon,
            image_modifier=excluded.image_modifier,
            bone_pose=excluded.bone_pose
        """,
        (
            (entry.get("id") or "").strip(),
            (entry.get("condition") or "").strip(),
            (entry.get("label") or "").strip(),
            json.dumps(drops, ensure_ascii=False),
            (entry.get("prompt_modifier") or "").strip(),
            1 if entry.get("enabled", True) else 0,
            json.dumps(meta, ensure_ascii=False),
            (entry.get("icon") or "").strip(),
            (entry.get("image_modifier") or "").strip(),
            json.dumps(bone_pose, ensure_ascii=False),
        ),
    )


def import_states_from_zip(
    content: bytes,
    *,
    replace_all: bool = False,
    selected_ids: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Import a states pack.

    `replace_all=False` (default): upsert each filter (merge with existing).
    `replace_all=True`: wipe the world-level prompt_filters table first.
    `selected_ids`: if given, only import filters whose id is in the set.
    """
    from app.core.db import transaction

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    _read_manifest(zf, "states")
    rows = json.loads(zf.read("db/prompt_filters.json"))
    if not isinstance(rows, list):
        raise ValueError("db/prompt_filters.json must be a list")
    zf.close()

    count = 0
    with transaction() as conn:
        if replace_all:
            conn.execute("DELETE FROM prompt_filters")
        for entry in rows:
            if not isinstance(entry, dict) or not (entry.get("id") or "").strip():
                continue
            if selected_ids is not None and entry["id"] not in selected_ids:
                continue
            _upsert_prompt_filter(conn, entry)
            count += 1
    from app.core.prompt_filters import invalidate_filter_snapshot
    invalidate_filter_snapshot()
    logger.info("States import: %d filter(s) (replace_all=%s)", count, replace_all)
    return {
        "status": "success",
        "filters_imported": count,
        "replaced_all": replace_all,
    }


# ---------------------------------------------------------------------------
# Map layout (metre snapshot)
# ---------------------------------------------------------------------------

def export_map_layout_to_zip() -> bytes:
    """Snapshot where every location stands, in world METRES.

    The locations themselves are NOT included — a row is only
    ``{id, name, pos_x, pos_z, yaw_deg}``. An unplaced location is a row with
    null coordinates, not a missing row: the layout describes the whole world,
    and "this one stands nowhere" is part of that.
    """
    from app.models.world import list_locations
    rows: List[Dict[str, Any]] = []
    for loc in list_locations():
        rows.append({
            "id": loc.get("id"),
            "name": loc.get("name"),
            "pos_x": loc.get("pos_x"),
            "pos_z": loc.get("pos_z"),
            "yaw_deg": loc.get("yaw_deg"),
        })
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "db/map_layout.json",
            json.dumps(rows, ensure_ascii=False, indent=2),
        )
        manifest = {
            "version": MANIFEST_VERSION,
            "type": "map_layout",
            "count": len(rows),
            "exported_at": utc_now_iso(),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _layout_row_coords(entry: Dict[str, Any], index: int):
    """The validated ``(pos_x, pos_z, yaw_deg)`` of ONE layout row.

    Uses the writer's own guard (``world._finite_number``) so there is exactly
    ONE rule for what a coordinate is — a row this accepts is a row
    ``update_location_position`` will accept. Raises ``ValueError`` naming the
    row, so the caller can refuse the whole file instead of stopping halfway.

    Either coordinate being null means "unplaced" (what the exporter writes for
    a location that stands nowhere); the rotation is dropped with it, exactly
    as unplacing does.
    """
    from app.models.world import _finite_number

    def _where() -> str:
        ident = (entry.get("id") or "?")
        name = (entry.get("name") or "").strip()
        return f"row {index} ({ident}" + (f', "{name}"' if name else "") + ")"

    pos_x, pos_z = entry.get("pos_x"), entry.get("pos_z")
    if pos_x is None or pos_z is None:
        return None, None, None
    try:
        x = _finite_number(pos_x, "pos_x")
        z = _finite_number(pos_z, "pos_z")
        yaw = (None if entry.get("yaw_deg") is None
               else _finite_number(entry.get("yaw_deg"), "yaw_deg"))
    except ValueError as e:
        raise ValueError(f"{_where()}: {e}")
    return x, z, yaw


def import_map_layout_from_zip(content: bytes) -> Dict[str, Any]:
    """Apply a saved metre layout to the current world.

    Matching is by ID ONLY. A layout is a statement about THIS world's
    locations; matching by name would hand a position to whatever happens to
    carry the same label, and the caller cannot tell afterwards. Unknown ids
    are reported as ``skipped_unknown`` and nothing is created; rows that are
    not objects at all are reported as ``skipped_invalid`` rather than
    silently vanishing.

    Positions go through ``update_location_position`` — never straight into
    the row. That is the path that takes the OCCUPANTS along: a character
    standing in a location keeps its place in the location's local frame, so
    re-placing (and re-turning) a location moves the people in it with it.
    A row with null coordinates unplaces its location, which is what the
    exporter wrote for an unplaced one.

    ALL OR NOTHING. Every row is read and validated before the FIRST write —
    the grid-era shape and every coordinate — because each
    ``update_location_position`` persists on its own: a bad row discovered
    halfway would leave the world with half a layout and the caller with a
    400 instead of a report. Two refusals, both before anything moves:

    * grid-era ZIPs (rows of ``grid_x``/``grid_y``): their cell numbers mean
      nothing on a metre map. The test is the MISSING ``pos_x`` key — a
      present-but-null one is the legitimate "unplaced" row.
    * a coordinate that is not a finite number (``"abc"``, ``NaN``, ``1e999``):
      the error names the offending row.
    """
    from app.models.world import list_locations, update_location_position

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    _read_manifest(zf, "map_layout")
    rows = json.loads(zf.read("db/map_layout.json"))
    if not isinstance(rows, list):
        raise ValueError("db/map_layout.json must be a list")
    zf.close()

    entries: List[Dict[str, Any]] = []
    skipped_invalid: List[Dict[str, Any]] = []
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            entries.append(row)
        else:
            skipped_invalid.append({"index": i, "type": type(row).__name__})

    if any("pos_x" not in r for r in entries):
        raise ValueError(
            "grid-era layout (grid_x/grid_y) — no longer importable; "
            "the world map is measured in metres. Export the layout again "
            "from a current world.")

    # Validation pass over EVERY row before the first write (see the docstring).
    plan = [(entry, _layout_row_coords(entry, i)) for i, entry in enumerate(entries)]

    known_ids = {l.get("id") for l in list_locations() if l.get("id")}

    applied: List[str] = []
    skipped_unknown: List[Dict[str, Any]] = []

    for entry, (pos_x, pos_z, yaw_deg) in plan:
        ent_id = entry.get("id") or ""
        ent_name = (entry.get("name") or "").strip()
        if ent_id not in known_ids:
            skipped_unknown.append({"id": ent_id, "name": ent_name})
            continue
        loc = update_location_position(ent_id, pos_x, pos_z, yaw_deg)
        applied.append((loc or {}).get("name") or ent_name or ent_id)

    logger.info("Map import: %d applied, %d unknown, %d invalid",
                len(applied), len(skipped_unknown), len(skipped_invalid))
    return {
        "status": "success",
        "applied": applied,
        "skipped_unknown": skipped_unknown,
        "skipped_invalid": skipped_invalid,
        "applied_count": len(applied),
        "skipped_unknown_count": len(skipped_unknown),
        "skipped_invalid_count": len(skipped_invalid),
    }


def import_bundle_from_zip(
    content: bytes,
    *,
    target: str = "auto",
    overwrite: bool = False,
    selected_ids: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Import an item bundle ZIP (multiple items).

    `selected_ids`: if given, only items whose id is in the set are imported
    (the rest are skipped); selecting an existing item implies overwrite.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")

    manifest = _read_manifest(zf, "item_bundle")
    rows = json.loads(zf.read("db/items.json"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("db/items.json must be a non-empty list")

    # Every id of the bundle through the filter before the first write — one
    # bad id rejects the pack, it is never imported under a changed name.
    from app.models.inventory import require_item_id
    for r in rows:
        if isinstance(r, dict) and (r.get("id") or "").strip():
            require_item_id(r.get("id"))

    if selected_ids is not None:
        rows = [r for r in rows if r.get("id") in selected_ids]
        overwrite = True  # explicit per-element selection = overwrite the chosen

    if overwrite is False:
        existing = _existing_item_ids()
        clash = [r.get("id") for r in rows if r.get("id") in existing]
        if clash:
            raise FileExistsError(
                f"{len(clash)} item(s) already exist: {', '.join(clash[:5])}"
                + ("…" if len(clash) > 5 else "")
                + " — re-import with overwrite=true to replace."
            )

    scopes = manifest.get("scopes") or {}
    results: List[Dict[str, Any]] = []
    # Part items first, so a renamed part is linked by its new id (design G).
    from app.core.accessory_parts import is_part
    rows = sorted(rows, key=lambda r: 0 if is_part(r) else 1)
    mapping: Dict[str, str] = {}
    for item in rows:
        original_id = item.get("id") or ""
        if not original_id:
            continue
        if not is_part(item):
            item = _remap_row(item, mapping)
        effective_target = target
        if effective_target == "auto":
            effective_target = scopes.get(original_id) or "world"
        if effective_target not in ("world", "shared"):
            effective_target = "world"
        final_id, renamed = _persist_imported_item(
            item, target=effective_target, overwrite=overwrite,
        )
        files = _restore_item_files(
            zf, original_id, final_id, shared=(effective_target == "shared"),
        )
        if is_part(item):
            mapping[original_id] = final_id
        results.append({
            "item_id": final_id,
            "original_id": original_id,
            "scope": effective_target,
            "renamed": renamed,
            "files_imported": files,
        })
    _restore_part_meshes(zf, mapping)
    zf.close()
    logger.info("Bundle import: %d item(s)", len(results))
    return {
        "status": "success",
        "imported": results,
        "count": len(results),
    }


# ---------------------------------------------------------------------------
# Collections (ONE ZIP holding N ordinary packs)
# ---------------------------------------------------------------------------

def export_zip_for(pack_type: str, entity_id: str) -> bytes:
    """The ONE export dispatcher: pack type + entity id -> pack ZIP bytes.

    Everything that turns an entity of the active world into a distributable
    pack goes through here — the marketplace publish route, the collection
    builder below. ``states`` ignores ``entity_id``: there is exactly one
    world-level block.
    """
    if pack_type == "character":
        # Local import: character_io reaches back into this module, so a
        # top-level import would close the cycle.
        from app.core.character_io import export_character_to_zip
        return export_character_to_zip(entity_id)
    if pack_type == "item":
        return export_item_to_zip(entity_id)
    if pack_type == "rule":
        return export_rule_to_zip(entity_id)
    if pack_type == "location":
        return export_location_to_zip(entity_id)
    if pack_type == "prop":
        return export_prop_to_zip(entity_id)
    if pack_type == "states":
        return export_states_to_zip()
    if pack_type == "quest":
        from app.core.quest_packs import export_quest
        return export_quest(entity_id)
    if pack_type == "story":
        from app.core.quest_packs import export_story
        return export_story(entity_id)
    raise ValueError(f"publish not supported for pack type {pack_type!r}")


#: Longest edge of a catalog thumbnail (plan-marketplace-props.md D2).
THUMB_MAX_PX = 384


def make_thumbnail(image_path: Optional[Path]) -> Optional[bytes]:
    """A catalog thumbnail of ``image_path``: longest edge ``THUMB_MAX_PX``,
    WebP. ``None`` when there is no usable picture."""
    if not image_path or not Path(image_path).is_file():
        return None
    try:
        from PIL import Image
        with Image.open(image_path) as im:
            im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
            im.thumbnail((THUMB_MAX_PX, THUMB_MAX_PX))
            buf = io.BytesIO()
            im.save(buf, "WEBP", quality=80)
            return buf.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        logger.warning("thumbnail of %s failed: %s", image_path, e)
        return None


def _drop_empty(facts: Dict[str, Any]) -> Dict[str, Any]:
    """Facts nobody filled in are not facts — absent instead of empty."""
    return {k: v for k, v in facts.items()
            if v is not None and v != "" and v != [] and v != {}}


def _prop_preview(entity_id: str) -> Dict[str, Any]:
    from app.core import props
    pid = props.safe_prop_id(entity_id)
    meta = props.read_sidecar(pid) if pid else {}
    if not meta:
        return {"image": None, "facts": {}, "labels": {}}
    entries = props._variant_list(meta)
    primary = props.primary_variant(pid)
    dims = props.variant_dims(meta, primary)
    # Straight off the gallery: ``model_tiers`` would order a missing distance
    # mesh, and ``model_path`` falls back to the low file — a preview must
    # neither start a Blender job nor count the wrong mesh.
    gallery = props.model_gallery(pid, primary)
    full = gallery.find("full", fallback=False) if gallery else None
    facts = {
        "category": meta.get("category") or "",
        "mount": meta.get("mount") or "",
        "slots": len(meta.get("slots") or []) or None,
        "dims_m": [dims["width_m"], dims["depth_m"], dims["height_m"]],
        "variants": len(entries),
        "seasons": sorted({str(x) for e in entries for x in (e.get("seasons") or [])}),
        "tiers": sorted(gallery.tiers()) if gallery else [],
        "tris": props._source_triangles(full) or None,
    }
    return {"image": props.source_path(pid), "facts": _drop_empty(facts), "labels": {}}


def _location_preview(entity_id: str) -> Dict[str, Any]:
    from app.core.location_model3d import _model_dir, _owner_id
    from app.core.model_store import ModelGallery
    from app.core.view_prompts import building_view
    from app.models.world import (GROUND_ROOM_ID, get_gallery_dir,
                                  get_gallery_image_rooms, get_gallery_image_types,
                                  get_location_by_id, is_floor_room,
                                  list_gallery_images, resolve_location)
    loc = get_location_by_id(entity_id) or resolve_location(entity_id)
    if not loc:
        return {"image": None, "facts": {}, "labels": {}}
    lid = loc.get("id") or entity_id
    rooms = [r for r in (loc.get("rooms") or []) if isinstance(r, dict)
             and r.get("id") != GROUND_ROOM_ID and not is_floor_room(str(r.get("id") or ""))]
    levels = {int(((r.get("layout") or {}).get("level")) or 0) for r in rooms}
    gdir = get_gallery_dir(lid)
    images = list_gallery_images(lid)            # newest first
    types, room_of = get_gallery_image_types(lid), get_gallery_image_rooms(lid)
    # The outside front view is what a location looks like from the map; the
    # newest picture of the location itself next, a room picture last.
    pick = (next((n for n in images if building_view(types.get(n)) == "front"
                  and n not in room_of), None)
            or next((n for n in images if n not in room_of), None)
            or (images[0] if images else None))
    items = sum(len(r.get("items") or []) for r in (loc.get("rooms") or [])
                if isinstance(r, dict))
    facts = {
        "rooms": len(rooms),
        "storeys": len(levels),
        "images": len(images),
        "props": len(_referenced_prop_ids(loc)),
        "items": items,
        "has_3d": bool(ModelGallery(_model_dir(_owner_id(lid)), "building").tiers()),
    }
    return {"image": (gdir / pick) if pick else None, "facts": _drop_empty(facts),
            "labels": {}}


#: A free-text identity field is a fact only while it is short and one line
#: (a breed is, a personality is not).
_SHORT_TEXT_FACT = 40


def _identity_facts(name: str, profile: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """The character's identity as its OWN template describes it: the
    ``identity`` section's ``select`` and ``number`` fields, plus ``text``
    fields with a short one-line value — in template order, with the
    template's labels (the field list differs per template: an animal has a
    species and a breed, a human does not). A field that only repeats the
    character's name is left out — the pack's title already says it."""
    from app.models.character_template import get_template
    tmpl = get_template(profile.get("template") or "human-default") or {}
    section = next((s for s in tmpl.get("sections") or []
                    if isinstance(s, dict) and s.get("id") == "identity"), {})
    facts: Dict[str, Any] = {}
    labels: Dict[str, str] = {}
    for field in section.get("fields") or []:
        key, kind = str(field.get("key") or ""), field.get("type")
        value = profile.get(key)
        if not key or value in (None, "", [], {}) or value == name:
            continue
        if kind == "text":
            if not isinstance(value, str) or len(value) > _SHORT_TEXT_FACT or "\n" in value:
                continue
        elif kind not in ("select", "number"):
            continue
        facts[key] = value
        labels[key] = str(field.get("label") or key)
    return facts, labels


def _character_preview(entity_id: str) -> Dict[str, Any]:
    from app.core.model3d import find_model3d
    from app.models.character import (get_character_images_dir,
                                      get_character_outfits,
                                      get_character_profile,
                                      get_character_profile_image)
    profile = get_character_profile(entity_id) or {}
    if not profile:
        return {"image": None, "facts": {}, "labels": {}}
    name = get_character_profile_image(entity_id, profile=profile)
    image = (get_character_images_dir(entity_id) / name) if name else None
    facts, labels = _identity_facts(entity_id, profile)
    facts["outfits"] = len(get_character_outfits(entity_id) or [])
    facts["has_3d"] = find_model3d(entity_id) is not None
    return {"image": image if image and image.is_file() else None,
            "facts": _drop_empty(facts), "labels": labels}


def _item_preview(entity_id: str) -> Dict[str, Any]:
    from app.models.inventory import get_item, get_item_image_path
    item = get_item(entity_id) or {}
    path = get_item_image_path(entity_id) if item else ""
    from app.core.accessory_parts import part_ids_of
    facts = {"category": item.get("category") or "",
             "wearable": bool(item.get("outfit_piece")) if item else None,
             "parts": len(part_ids_of(item)) or None}
    return {"image": Path(path) if path else None, "facts": _drop_empty(facts),
            "labels": {}}


def pack_preview(pack_type: str, entity_id: str) -> Dict[str, Any]:
    """The ONE preview dispatcher, beside :func:`export_zip_for`: what the
    marketplace shows of a pack BEFORE it is installed —
    ``{"image": Optional[Path], "facts": {...}, "labels": {...}}``. Fact keys
    of props, locations and items are fixed (the UI labels them); a
    character's come from its template, so their labels travel along in
    ``labels``. Types without a picture or facts (rule, states) answer with
    neither; the catalog then shows the type symbol."""
    if pack_type == "prop":
        return _prop_preview(entity_id)
    if pack_type == "location":
        return _location_preview(entity_id)
    if pack_type == "character":
        return _character_preview(entity_id)
    if pack_type == "item":
        return _item_preview(entity_id)
    if pack_type in ("quest", "story"):
        from app.core.quest_packs import pack_facts
        return pack_facts(pack_type, entity_id)
    return {"image": None, "facts": {}, "labels": {}}


def _pack_slug(text: str) -> str:
    """Filename-safe lowercase slug; empty input yields ``"pack"``."""
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", (text or "").strip()).strip("-_.").lower()
    return base or "pack"


def _pack_display_name(manifest: Dict[str, Any], pack_type: str, entity_id: str) -> str:
    """Human-readable name of a sub-pack, taken from its OWN manifest.

    The name in the collection index is what the marketplace and the import
    dialog show, so it must be the pack's real name — not whatever id the
    caller happened to pass in.
    """
    for key in ("character_name", "location_name", "prop_name", "name"):
        value = (manifest.get(key) or "").strip()
        if value:
            return value
    return entity_id.strip() or pack_type


def export_collection_to_zip(name: str, entries: List[Dict[str, str]]) -> bytes:
    """Bundle N entities into ONE collection pack.

    ``entries`` is ``[{"type": ..., "id": ...}]``. Each entry is exported
    through :func:`export_zip_for` and stored as ``packs/<slug>.zip``; the
    slug is ``<type>-<entity id>`` (the display name only for ``states``,
    which has no id) and a repeated slug is numbered (``-2``, ``-3``) instead
    of overwriting its predecessor.

    The manifest is the format the installer already consumes
    (``content_packs._install_collection``, ``scripts/make_collection_pack.py``)::

        {"version": 1, "type": "collection", "name": ...,
         "contents": [{"type", "name", "file"}, ...]}

    A failing sub-export aborts the whole thing: a collection that silently
    misses what the user picked is worse than no download at all.
    """
    if not entries:
        raise ValueError("collection needs at least one entry")

    contents: List[Dict[str, str]] = []
    payload: List[Tuple[str, bytes]] = []
    used: Set[str] = set()

    for entry in entries:
        pack_type = (entry.get("type") or "").strip()
        entity_id = (entry.get("id") or "").strip()
        if pack_type == "collection":
            raise ValueError("a collection cannot contain another collection")
        blob = export_zip_for(pack_type, entity_id)
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as sub:
                sub_manifest = json.loads(sub.read("manifest.json"))
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as e:
            raise ValueError(f"{pack_type} {entity_id!r} produced an unreadable pack: {e}")
        label = _pack_display_name(sub_manifest, pack_type, entity_id)

        # Named after the ENTITY ID, like a published pack: two props may
        # share a display name, never an id.
        slug = f"{_pack_slug(pack_type)}-{_pack_slug(entity_id or label)}"
        candidate, n = slug, 1
        while f"packs/{candidate}.zip" in used:
            n += 1
            candidate = f"{slug}-{n}"
        arcname = f"packs/{candidate}.zip"
        used.add(arcname)

        contents.append({"type": pack_type, "name": label, "file": arcname})
        payload.append((arcname, blob))

    manifest = {
        "version": MANIFEST_VERSION,
        "type": "collection",
        "name": (name or "").strip() or "Collection",
        "contents": contents,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for arcname, blob in payload:
            # The inner packs are already deflated — storing them again only
            # costs CPU.
            zf.writestr(arcname, blob, compress_type=zipfile.ZIP_STORED)
    logger.info("Collection export: %s (%d packs)", manifest["name"], len(contents))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Generic import preview (cross-type element listing + clash flags)
# ---------------------------------------------------------------------------

def _character_exists(name: str) -> bool:
    from app.core.db import get_connection
    try:
        conn = get_connection()
        return bool(conn.execute("SELECT 1 FROM characters WHERE name=?", (name,)).fetchone())
    except Exception:
        return False


def _existing_prompt_filter_ids() -> set:
    from app.core.db import get_connection
    try:
        conn = get_connection()
        return {r[0] for r in conn.execute("SELECT id FROM prompt_filters").fetchall()}
    except Exception:
        return set()


def preview_import_zip(content: bytes) -> Dict[str, Any]:
    """Inspect ANY project export ZIP and list its importable elements without
    importing anything. Generic across all export types.

    Returns ``{type, multi, elements: [{kind, id, name, exists}]}`` where
    ``exists`` flags an element that would overwrite an existing one.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as e:
        raise ValueError(f"invalid ZIP: {e}")
    try:
        if "manifest.json" not in zf.namelist():
            raise ValueError("manifest.json missing — not a project export")
        manifest = json.loads(zf.read("manifest.json"))
        mtype = manifest.get("type") or ("character" if manifest.get("character_name") else "")
        elements: List[Dict[str, Any]] = []

        def _rows(path: str) -> List[Dict[str, Any]]:
            if path not in zf.namelist():
                return []
            data = json.loads(zf.read(path))
            return data if isinstance(data, list) else []

        if mtype == "character" or manifest.get("character_name"):
            mtype = "character"
            name = (manifest.get("character_name") or "").strip()
            elements.append({"kind": "character", "id": name, "name": name,
                             "exists": _character_exists(name)})
        elif mtype in ("item", "item_bundle"):
            existing = _existing_item_ids()
            for r in _rows("db/items.json"):
                iid = (r.get("id") or "").strip()
                if iid:
                    elements.append({"kind": "item", "id": iid, "name": r.get("name") or iid,
                                     "exists": iid in existing})
        elif mtype == "rule":
            existing = _existing_rule_ids()
            for r in _rows("db/rules.json"):
                rid = (r.get("id") or "").strip()
                if rid:
                    elements.append({"kind": "rule", "id": rid,
                                     "name": r.get("label") or r.get("name") or rid,
                                     "exists": rid in existing})
        elif mtype == "states":
            existing = _existing_prompt_filter_ids()
            for r in _rows("db/prompt_filters.json"):
                fid = (r.get("id") or "").strip()
                if fid:
                    elements.append({"kind": "state", "id": fid, "name": r.get("label") or fid,
                                     "exists": fid in existing})
        elif mtype == "location":
            # Location import always creates a NEW location (new UUID) — never
            # overwrites, so it stays ONE element. What travels with it is
            # spelled out in the name; old ZIPs simply report zeros.
            loc_name = manifest.get("location_name") or "Location"
            elements.append({
                "kind": "location",
                "id": manifest.get("location_id") or "location",
                "name": (
                    f"{loc_name} ({manifest.get('room_count', 0)} rooms, "
                    f"{manifest.get('model3d_file_count', 0)} model files, "
                    f"{len(manifest.get('prop_ids') or [])} props)"
                ),
                "exists": False,
            })
        elif mtype == "prop":
            pid = (manifest.get("prop_id") or "").strip()
            from app.core.props import _prop_dir
            d = _prop_dir(pid)
            elements.append({"kind": "prop", "id": pid,
                             "name": manifest.get("prop_name") or pid,
                             "exists": bool(d is not None and d.is_dir())})
        elif mtype == "collection":
            # A collection lists its SUB-PACKS. The element id is the
            # ZIP-internal file path — that is what the install dispatch
            # filters the selection on. `exists` stays False: what a sub-pack
            # will do is the sub-importer's business, and a collection must
            # not claim to know it up front.
            for entry in (manifest.get("contents") or []):
                if isinstance(entry, dict):
                    elements.append({"kind": entry.get("type") or "?",
                                     "id": entry.get("file") or "",
                                     "name": entry.get("name") or entry.get("file") or "?",
                                     "exists": False})
        elif mtype == "map_layout":
            elements.append({"kind": "map_layout", "id": "map_layout",
                             "name": f"Map layout ({manifest.get('count', '?')} positions)",
                             "exists": False})
        else:
            raise ValueError(f"unsupported export type: {mtype!r}")

        return {"type": mtype, "multi": len(elements) > 1, "elements": elements}
    finally:
        zf.close()
