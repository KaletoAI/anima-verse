"""Inventory system: item definitions, room items and character inventories.

Three levels:
1. User-level item definitions: world.db:items
2. Room placements: world.db:rooms metadata
3. Carried items: world.db:inventory_items

Storage:
- Definitions: world.db:items (world) and shared/items/*.json (global)
- Images: storage/items/{item_id}/image.png on disk
- Inventories: world.db:inventory_items, equipped_pieces, equipped_items
- Room items: world.db:rooms metadata through world functions
"""
from contextlib import contextmanager
import copy
import hashlib
import json
import math
import random
import re as _re_module
import threading
import uuid
from datetime import date, datetime

from app.core.timeutils import utc_now_iso, game_time
from app.core import read_scope
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.core.log import get_logger, swallowed
from app.core.db import get_connection, transaction
from app.core.play_origin import ORIGIN_KEY, add_units, item_origin, take_units

logger = get_logger("inventory")

from app.core.paths import get_storage_dir

VALID_ITEM_CATEGORIES = (
    "tool", "key", "consumable", "evidence", "gift", "quest", "decoration",
    "outfit_piece", "spell", "document",
    # A mesh-only item worn through ``equipped_mesh_pieces`` (hair as its own
    # mesh, app/core/garment_hair.py) — never an outfit piece, never in 2D.
    "garment")
VALID_RARITIES = ("common", "rare", "unique")
VALID_OBTAIN_METHODS = ("found", "given", "crafted", "purchased", "quest_reward", "manual")

# Outfit body slots, ordered as in prompt assembly.
VALID_PIECE_SLOTS = (
    "underwear_top", "underwear_bottom", "legs",
    "top", "bottom", "outer", "feet", "hands", "neck", "face", "head")

# Default longest-edge length in metres when an item has no explicit world_size_m.
DEFAULT_WORLD_SIZE_M = 0.25


def _clean_world_size(raw) -> Optional[float]:
    """Normalize ``world_size_m``: positive finite float capped at 5.0 m, rounded to 3 decimals, else None."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    rounded = round(min(value, 5.0), 3)
    return rounded if rounded > 0 else None


def item_world_size(item: Dict[str, Any]) -> float:
    """Return the item's longest edge in metres, falling back to DEFAULT_WORLD_SIZE_M."""
    raw = (item or {}).get("world_size_m")
    if not isinstance(raw, bool) and isinstance(raw, (int, float)) and math.isfinite(raw) and raw > 0:
        return float(raw)
    return DEFAULT_WORLD_SIZE_M


# ============================================================
# 1. ITEM DEFINITIONS (user-level)
# ============================================================

def _get_items_file() -> Path:
    sd = get_storage_dir()
    sd.mkdir(parents=True, exist_ok=True)
    return sd / "items.json"


# An item id becomes a DIRECTORY NAME (``storage/items/<id>``,
# ``shared/items/<id>``) and a DB key, so it has to survive being a path
# component — and an id from an uploaded pack is attacker-controlled. The
# policy is the same idea as ``props.safe_prop_id``: letters, digits,
# underscore and dash, first character alphanumeric, length capped. No dot at
# all, so ``..`` cannot even be spelled; no slash, backslash or NUL, so the id
# can never leave its parent directory or name an absolute path.
# Deliberately case-insensitive on top of the prop rule: ``add_item`` only
# ever mints lowercase ids (``_slugify_item_id``), but an id that came in with
# an older import is not worth rejecting over its case.
_ITEM_ID_RE = _re_module.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def safe_item_id(item_id: str) -> str:
    """The item id, or '' when it is not one. Never renames — a caller that
    gets '' raises rather than silently importing under a different id."""
    iid = (item_id or "").strip()
    return iid if _ITEM_ID_RE.match(iid) else ""


def require_item_id(item_id: str) -> str:
    """``safe_item_id`` or ValueError (the routes answer that with a 400)."""
    iid = safe_item_id(item_id)
    if not iid:
        raise ValueError(
            f"invalid item id {str(item_id)[:80]!r} — allowed are letters, "
            f"digits, '_' and '-' (max 128 characters, first character a "
            f"letter or digit)")
    return iid


def _get_item_dir(item_id: str, *, create: bool = False) -> Path:
    """``items/<id>``. Created only for a WRITE (``create=True``) — a read
    path (image lookup, delete, export, a move's source) must never leave an
    empty item directory behind."""
    item_dir = get_storage_dir() / "items" / require_item_id(item_id)
    if create:
        item_dir.mkdir(parents=True, exist_ok=True)
    return item_dir


# Shared items (cross-world library)
from app.core.paths import get_shared_dir as _get_shared_dir


def _get_shared_items_file() -> Path:
    sd = _get_shared_dir() / "items"
    sd.mkdir(parents=True, exist_ok=True)
    return sd / "items.json"


def _get_shared_item_dir(item_id: str, *, create: bool = False) -> Path:
    """``shared/items/<id>``; created only with ``create=True`` (see
    :func:`_get_item_dir`)."""
    d = _get_shared_dir() / "items" / require_item_id(item_id)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


_SHARED_ITEMS_LOCK = threading.Lock()
_SHARED_ITEMS_CACHE: Optional[tuple] = None


def _invalidate_shared_items_cache() -> None:
    global _SHARED_ITEMS_CACHE
    with _SHARED_ITEMS_LOCK:
        _SHARED_ITEMS_CACHE = None


def _load_shared_items_cached(*, strict: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    global _SHARED_ITEMS_CACHE
    path = _get_shared_items_file()
    try:
        st = path.stat()
    except FileNotFoundError:
        return [], {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _SHARED_ITEMS_LOCK:
        if _SHARED_ITEMS_CACHE is not None and _SHARED_ITEMS_CACHE[0] == key:
            return _SHARED_ITEMS_CACHE[1], _SHARED_ITEMS_CACHE[2]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = [{"world_placeable": False, "world_size_m": None, **it}
                 for it in data.get("items", [])]
    except FileNotFoundError:
        return [], {}
    except Exception:
        if strict:
            raise
        logger.warning("Shared-Items konnten nicht geladen werden")
        return [], {}
    by_id = {
        it["id"]: it
        for it in items
        if isinstance(it, dict) and it.get("id")
    }
    with _SHARED_ITEMS_LOCK:
        _SHARED_ITEMS_CACHE = (key, items, by_id)
    return items, by_id


def _load_shared_items(*, strict: bool = False) -> List[Dict[str, Any]]:
    items, _ = _load_shared_items_cached(strict=strict)
    return [copy.deepcopy(it) for it in items]


#: The keys of the shared items file that ``_save_shared_items`` writes itself;
#: every other top-level key is library meta (``get_shared_items_meta``).
_SHARED_FILE_OWN_KEYS = ("items", "last_updated")


def get_shared_items_meta(*, strict: bool = False) -> Dict[str, Any]:
    """The top-level keys of the shared items file other than the item list
    and its stamp — markers that belong to the LIBRARY, not to a world (the
    one-time mode re-default, ``figure_migration.SHARED_REDEFAULT_KEY``).
    ``{}`` without a file; an unreadable file raises with ``strict``."""
    path = _get_shared_items_file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        if strict:
            raise
        swallowed(logger, "inventory.get_shared_items_meta")
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k not in _SHARED_FILE_OWN_KEYS}


def _save_shared_items(items: List[Dict[str, Any]], *, meta: Optional[Dict[str, Any]] = None):
    """Write the shared item list. The library meta already in the file is
    kept (every writer of the list would otherwise drop it); ``meta`` adds or
    replaces keys in the SAME write."""
    path = _get_shared_items_file()
    kept = get_shared_items_meta()
    kept.update(meta or {})
    path.write_text(
        json.dumps({"items": items, **kept, "last_updated": utc_now_iso()},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")
    _invalidate_shared_items_cache()
    from app.core.motion_item_cache import invalidate
    invalidate()


def list_shared_items(*, strict: bool = False) -> List[Dict[str, Any]]:
    """The cross-world shared library; ``strict`` raises on an unreadable file instead of answering ``[]``."""
    return _load_shared_items(strict=strict)


def get_shared_item(item_id: str, *, strict: bool = False) -> Optional[Dict[str, Any]]:
    _, by_id = _load_shared_items_cached(strict=strict)
    hit = by_id.get(item_id)
    return copy.deepcopy(hit) if hit is not None else None


def is_shared_item(item_id: str) -> bool:
    return get_shared_item(item_id) is not None


def get_item_image_path(item_id: str) -> str:
    """Return the absolute item image path, or an empty string if absent.

    Search the world item directory first, then shared/items for shared items.
    """
    item = get_item(item_id)
    if not item:
        return ""
    filename = (item.get("image") or "").strip() or "image.png"
    if item.get("_shared"):
        candidate = _get_shared_item_dir(item_id) / filename
    else:
        candidate = _get_item_dir(item_id) / filename
    return str(candidate) if candidate.exists() else ""


def _load_items(*, strict: bool = False) -> List[Dict[str, Any]]:
    """Load all item definitions from the database."""
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT id, name, category, prompt_fragment, pieces, slots, meta, "
            "created_at, updated_at FROM items ORDER BY name ASC"
        ).fetchall()
        items = []
        for r in rows:
            meta = {}
            try:
                meta = json.loads(r[6] or "{}")
                meta.pop(ORIGIN_KEY, None)
            except Exception:
                if strict:
                    raise
                swallowed(logger, "inventory._load_items: meta")
            item = {
                "id": r[0],
                "name": r[1],
                "category": r[2],
                "prompt_fragment": r[3],
                "created_at": r[7],
                "world_placeable": False,
                "world_size_m": None,
                **meta,
            }
            try:
                pieces = json.loads(r[4] or "{}")
                if pieces:
                    item["outfit_piece"] = pieces
            except Exception:
                if strict:
                    raise
                swallowed(logger, "inventory._load_items: pieces")
            try:
                slots = json.loads(r[5] or "[]")
                if slots:
                    item["slots"] = slots
            except Exception:
                if strict:
                    raise
                swallowed(logger, "inventory._load_items: slots")
            items.append(item)
        return items
    except Exception as e:
        if strict:
            raise
        logger.warning("Fehler beim Laden der Items aus DB: %s", e)
        # Fallback: JSON file.
        path = _get_items_file()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return [{"world_placeable": False, "world_size_m": None, **it}
                    for it in data.get("items", [])]
        except Exception:
            swallowed(logger, "inventory._load_items: json file")
            return []


def get_item_origin(item_id: str) -> str:
    """``"play"`` for a world item play itself created, else "" (``core.play_origin``)."""
    row = get_connection().execute("SELECT meta FROM items WHERE id=?", (item_id,)).fetchone()
    return item_origin(row[0]) if row else ""


def _save_items(items: List[Dict[str, Any]], *, origin: str = "") -> bool:
    """Upsert the given item definitions into the DB. True when every row
    was written (an error is logged per item, never raised).

    ``origin`` marks the items as made in play (``core.play_origin``). The
    readers never hand the mark out, so a stored item keeps its own, and one
    in the dict (a pack's) counts for nothing."""
    ok = True
    now = utc_now_iso()
    for item in items:
        item_id = item.get("id", "")
        if not item_id:
            continue
        meta = {k: v for k, v in item.items()
                if k not in ("id", "name", "category", "prompt_fragment",
                             "outfit_piece", "pieces", "slots",
                             "created_at", "updated_at", ORIGIN_KEY)}
        try:
            with transaction() as conn:
                stored = conn.execute("SELECT meta FROM items WHERE id=?", (item_id,)).fetchone()
                mark = (item_origin(stored[0]) if stored else "") or origin
                if mark:
                    meta[ORIGIN_KEY] = mark
                conn.execute("""
                    INSERT INTO items (id, name, category, prompt_fragment,
                        pieces, slots, meta, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        category=excluded.category,
                        prompt_fragment=excluded.prompt_fragment,
                        pieces=excluded.pieces,
                        slots=excluded.slots,
                        meta=excluded.meta,
                        updated_at=excluded.updated_at
                """, (
                    item_id,
                    item.get("name", ""),
                    item.get("category", ""),
                    item.get("prompt_fragment", item.get("image_prompt", "")),
                    json.dumps(item.get("outfit_piece", item.get("pieces", {})),
                               ensure_ascii=False),
                    json.dumps(item.get("slots", []), ensure_ascii=False),
                    json.dumps(meta, ensure_ascii=False),
                    item.get("created_at", now),
                    now,
                ))
        except Exception as e:
            logger.error("_save_items error for %s: %s", item_id, e)
            ok = False
    from app.core.motion_item_cache import invalidate
    invalidate()
    return ok


def list_items(*, strict: bool = False) -> List[Dict[str, Any]]:
    """List all item definitions; ``strict`` raises on a DB error instead of answering the JSON fallback."""
    return _load_items(strict=strict)


def get_item(item_id: str, *, strict: bool = False) -> Optional[Dict[str, Any]]:
    """Return an item, looking in world items before the global shared library."""
    try:
        read_scope.tally("get_item")
    except Exception:  # noqa: BLE001 — statistics never disturb a read
        pass
    db_read = False
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT id, name, category, prompt_fragment, pieces, slots, meta, "
            "created_at FROM items WHERE id=?",
            (item_id,),
        ).fetchone()
        db_read = True
        if row:
            meta = {}
            try:
                meta = json.loads(row[6] or "{}")
                meta.pop(ORIGIN_KEY, None)
            except Exception:
                if strict:
                    raise
                swallowed(logger, "inventory.get_item: meta")
            item = {
                "id": row[0],
                "name": row[1],
                "category": row[2],
                "prompt_fragment": row[3],
                "created_at": row[7],
                "world_placeable": False,
                "world_size_m": None,
                **meta,
            }
            try:
                pieces = json.loads(row[4] or "{}")
                if pieces:
                    item["outfit_piece"] = pieces
            except Exception:
                if strict:
                    raise
                swallowed(logger, "inventory.get_item: pieces")
            return item
    except Exception as e:
        if strict:
            raise
        logger.debug("get_item DB-Fehler fuer %s: %s", item_id, e)

    # Fallback when the DB lookup itself failed (``_load_items`` then reads
    # the JSON file). After a successful lookup that found nothing it would
    # only re-read the same table — every shared-library item paid a full
    # table load per lookup (the cache GC enumerates thousands of them).
    if not strict and not db_read:
        for item in _load_items():
            if item.get("id") == item_id:
                return item

    shared = get_shared_item(item_id, strict=strict)
    if shared:
        return {**shared, "_shared": True}
    return None


def resolve_item_id(token: str, *, strict: bool = False) -> Optional[str]:
    """Resolve an ID, name or item_<name> token to an actual item ID.

    Try exact ID, case-insensitive exact name, then the name without item_.
    Return None when nothing matches.
    """
    if not token:
        return None
    token = token.strip()
    # A part item is worn through its host: a tool naming it finds nothing (plan-anhaenger Task 2).
    items = [it for it in _load_items(strict=strict) if not _is_part_item(it)]

    for item in items:
        if item.get("id") == token:
            return token

    token_lower = token.lower()
    for item in items:
        if (item.get("name") or "").lower() == token_lower:
            return item.get("id")

    if token_lower.startswith("item_"):
        stripped = token_lower[5:]
        for item in items:
            if (item.get("name") or "").lower() == stripped:
                return item.get("id")

    return None


def _clean_piece_slots(raw) -> List[str]:
    """Normalize the slot list of an outfit piece.

    All slots are equal; there is no primary/additional distinction.
    Keep only VALID_PIECE_SLOTS and deduplicate in input order.
    An empty list is allowed; the caller decides whether it is an error.
    """
    if not raw:
        return []
    if not isinstance(raw, (list, tuple)):
        return []
    result: List[str] = []
    seen = set()
    for s in raw:
        if not isinstance(s, str):
            continue
        slot = s.strip().lower()
        if not slot:
            continue
        if slot not in VALID_PIECE_SLOTS:
            continue
        if slot in seen:
            continue
        seen.add(slot)
        result.append(slot)
    return result


def _piece_slots(item: Optional[Dict[str, Any]]) -> List[str]:
    """Return the item slot list, or [] when it is not an outfit piece."""
    if not item:
        return []
    op = item.get("outfit_piece") or {}
    return list(op.get("slots") or [])


def _normalize_outfit_types(raw) -> List[str]:
    """Outfit-type tags against the closed vocabulary. Lazy import: the
    coherence module reads items, and importing it at module load would close
    a cycle."""
    from app.core.outfit_coherence import normalize_outfit_types
    return normalize_outfit_types(raw)


def _is_part_piece(piece: Any) -> bool:
    """A part item's piece (plan-anhaenger, design G): ``jewellery.kind == "charm"`` — no slot, mode accessory."""
    jewellery = piece.get("jewellery") if isinstance(piece, dict) else None
    return isinstance(jewellery, dict) and jewellery.get("kind") == "charm"


def _is_part_item(item: Optional[Dict[str, Any]]) -> bool:
    """``accessory_parts.is_part`` of ``item`` — worn only through its host (never on a slot, in an inventory or a
    room)."""
    return (isinstance(item, dict) and item.get("category") == "outfit_piece"
            and _is_part_piece(item.get("outfit_piece")))


def _is_hair_item(item: Optional[Dict[str, Any]]) -> bool:
    """A hairstyle (``garment_hair.is_hair_item``) — never carried, never placed in a room."""
    from app.core.garment_hair import is_hair_item
    return is_hair_item(item)


def _clean_mesh_mode(raw) -> Optional[str]:
    """``outfit_piece.mesh_mode``: how the piece reaches a base-body
    character's 3D model — ``own_mesh`` / ``shell`` / ``template`` / ``in_body`` / ``accessory``
    (``app/core/garment_set.py``). A stored mode is a CHOICE (Ruling A10):
    a value outside those is None — the caller stores no key and the piece
    follows the default (``garment_set.default_mesh_mode``), never the
    default written down. Never part of a 2D key
    (``_render_relevant_fields``, outfit signature): a change of mode
    changes no 2D render."""
    from app.core.garment_set import MESH_MODES
    return raw if raw in MESH_MODES else None


def _clean_material(raw) -> Optional[str]:
    """``outfit_piece.material``: the own mesh's material preset (Ruling A36, ``app/core/piece_material.py``). A
    preset name is kept; ``auto`` or anything else is None — the caller stores no key and the piece guesses its
    material. Never part of a 2D key (``_render_relevant_fields``): it changes only the 3D assembly, on the CPU."""
    from app.core.piece_material import clean
    return clean(raw)


def _clean_piece_views(raw) -> Dict[str, str]:
    """``outfit_piece.piece_views`` (Ruling A46): per view where the own mesh's piece-only image comes from —
    ``generated`` or ``worn``; Auto (and anything else) is no key (``garment_from_worn.clean_setting``). Never
    part of a 2D key (``_render_relevant_fields``): it changes only the own mesh's input, made on demand."""
    from app.core.garment_from_worn import clean_setting
    return clean_setting(raw)


def _clean_cutout_openings(raw) -> Dict[str, str]:
    """``outfit_piece.cutout_openings`` (Ruling A60): per view whether the own mesh's cut-out is opened where the
    worn view shows the body through the piece — ``off``; Auto (and anything else) is no key
    (``garment_openings.clean_setting``). Never part of a 2D key (``_render_relevant_fields``): it changes only the
    own mesh's input, made on demand."""
    from app.core.garment_openings import clean_setting
    return clean_setting(raw)


def _clean_ghost_text(raw) -> Optional[str]:
    """``outfit_piece.ghost_text`` (A183): the piece-only (ghost) prompt's class chosen by hand — a key of
    ``garment_clothing.GHOST_TEXTS``; Auto (and anything else) is no key (the slots decide,
    ``garment_clothing.ghost_text_class``). Never part of a 2D key (``_render_relevant_fields``) nor of the
    garment fingerprint: it changes only the next ghost render's text."""
    from app.core.garment_clothing import GHOST_TEXTS
    return raw if isinstance(raw, str) and raw in GHOST_TEXTS else None


def _clean_closable(raw, slots: List[str]) -> bool:
    """``outfit_piece.closable``: whether the piece can be worn open (plan
    2026-11-12-unified-worn-pieces Addendum A). A bool is kept, anything else
    becomes the kind default of ``slots`` (``garment_set.default_closable``);
    footwear (slots exactly ``feet``) is never closable whatever is given
    (D-A3). An item property like the mode: never part of a 2D key
    (``_render_relevant_fields``) — only the WORN state (``piece_state``)
    changes a render."""
    from app.core.garment_set import FOOTWEAR_SLOT, default_closable
    if set(slots or ()) == {FOOTWEAR_SLOT}:
        return False
    return raw if isinstance(raw, bool) else default_closable(slots)


def _clean_exposed_detail(raw) -> bool:
    """``outfit_piece.exposed_detail``: a sheer piece — a body detail that
    only exists while its slot is uncovered (a package rig declaring
    ``exposed_only``) still shows through it, so an outfit model on the base
    body keeps that detail although this piece covers the slot
    (``base_body.outfit_variant``). Only a real ``true`` counts; never part
    of a 2D key (``_render_relevant_fields``, outfit signature)."""
    return raw is True


def _clean_open_below(raw) -> bool:
    """``outfit_piece.open_below``: the piece leaves the body free below (a skirt, a dress, a kilt), so it does not
    block a contact clip although it sits on or ``covers`` a slot the clip needs free
    (``app/core/contact_clothing.py``, owner decision 2026-11-25). Only a real ``true`` counts; never part of a
    2D key or of a model (contact rules only)."""
    return raw is True


def _clean_piece_lora(raw) -> Dict[str, Any]:
    """Normalize an outfit piece LoRA, at most one per piece.

    Schema: {"name": str, "strength": float, "workflow": str}.
    An empty workflow applies universally. Accept a dict or the first
    element of a legacy list.
    """
    entry = raw
    if isinstance(raw, list):
        entry = raw[0] if raw else None
    if not isinstance(entry, dict):
        return {}
    nm = (entry.get("name") or "").strip()
    if not nm or nm.lower() == "none":
        return {}
    try:
        st = float(entry.get("strength", 1.0))
    except Exception:
        st = 1.0
    wf = (entry.get("workflow") or entry.get("model") or "").strip()
    return {"name": nm, "strength": st, "workflow": wf}


def _clean_garment(raw) -> Dict[str, Any]:
    """The ``garment`` field of a garment item: ``{kind, slot, body_slot}``
    as stripped strings, plus — only when set — a hairstyle's ``mesh_mode``
    and ``description`` (stripped strings) and its HairDeck settings
    (``garment_hair.SETTING_KEYS``, a string or a number each; validated by
    their setters — except ``hair_cut``, an object kept as ``hair_cut.normalise``
    gives it, dropped when it does not normalise or is empty). ValueError without
    a kind or a slot — the slot is the mesh-item slot (a body slot's
    ``mesh_item``) the item is worn in."""
    from app.core.garment_hair import SETTING_KEYS
    if not isinstance(raw, dict):
        raise ValueError("garment must be an object with 'kind' and 'slot'")
    out: Dict[str, Any] = {key: str(raw.get(key) or "").strip() for key in ("kind", "slot", "body_slot")}
    if not out["kind"] or not out["slot"]:
        raise ValueError("garment needs a non-empty 'kind' and 'slot'")
    for key in ("mesh_mode", "description"):
        value = " ".join(str(raw.get(key) or "").split())
        if value:
            out[key] = value
    for key in SETTING_KEYS:
        value = raw.get(key)
        if key == "hair_cut":
            from app.core.hair_cut import normalise
            try:
                cut = normalise(value) if isinstance(value, dict) else {}
            except ValueError:
                cut = {}
            if cut:
                out[key] = cut
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            continue
        if isinstance(value, str):
            value = value.strip()
        if value != "":
            out[key] = value
    return out


def _slugify_item_id(text: str) -> str:
    """Convert a display name into a lowercase item_ ID using [a-z0-9_].

    Fall back to a UUID when cleaning the name leaves no characters.
    """
    import re as _re
    cleaned = _re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    if not cleaned:
        return f"item_{uuid.uuid4().hex[:8]}"
    if not cleaned.startswith("item_"):
        cleaned = "item_" + cleaned
    return cleaned


def _validate_item_id(item_id: str) -> str:
    """Raise ValueError unless the ID matches [a-z][a-z0-9_]*.

    The item_ prefix is optional because rule conditions resolve literal
    IDs. Whitespace, capitals and special characters break URLs/conditions.
    """
    import re as _re
    if not _re.match(r"^[a-z][a-z0-9_]*$", item_id):
        raise ValueError(
            f"Item-ID '{item_id}' ungueltig — nur lowercase Buchstaben, "
            f"Ziffern und Underscore; muss mit einem Buchstaben starten.")
    return item_id


def _motion_damping(value):
    """Validate the persisted dynamic motion multiplier."""
    import math
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 <= value <= 1):
        raise ValueError("motion_damping must be a number in 0..1")
    return float(value)


def _lift(value):
    """Validate ``outfit_piece.lift`` (0..1): how much the piece carries the
    body groups under it in 3D (``extension_rig.motion_payload``). ``None``
    means the slot default a package declares (``clothing_lift_default``),
    stored as an absent key."""
    import math
    if value is None:
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 <= value <= 1):
        raise ValueError("lift must be a number in 0..1")
    return float(value)


def _validate_passive_bonuses(properties):
    """Reject malformed passive stat mappings before replacing item properties."""
    if not isinstance(properties, dict):
        raise ValueError("properties must be an object")
    bonuses = properties.get("stat_bonuses", {})
    if not isinstance(bonuses, dict) or any(
        not isinstance(key, str) or not key.strip()
        or isinstance(amount, bool) or not isinstance(amount, int)
        or not -100 <= amount <= 100 for key, amount in bonuses.items()
    ):
        raise ValueError("stat_bonuses must map non-empty stat keys to integers in -100..100")
    if properties.get("bonus_when", "equipped") not in ("equipped", "carried"):
        raise ValueError("bonus_when must be equipped or carried")


def _start_world_assets(item_id: str) -> None:
    try:
        from app.core.item_mesh import ensure_world_assets
        ensure_world_assets(item_id)
    except Exception:
        logger.exception("Failed to ensure world assets for item %s", item_id)


def add_item(name: str,
    description: str = "",
    category: str = "tool",
    image_prompt: str = "",
    rarity: str = "common",
    stackable: bool = False,
    max_stack: int = 1,
    properties: Optional[Dict[str, Any]] = None,
    transferable: bool = True,
    consumable: bool = False,
    reveals_secret: Optional[Dict[str, str]] = None,
    prompt_fragment: str = "",
    outfit_piece: Optional[Dict[str, Any]] = None,
    effects: Optional[Dict[str, Any]] = None,
    item_id: str = "",
    owner: str = "",
    pages_source: str = "",
    portable: bool = True,
    extra_fields: Optional[Dict[str, Any]] = None,
    garment: Optional[Dict[str, Any]] = None,
    world_placeable: bool = False,
    world_size_m: Any = None,
    origin: str = "",
    make_assets: bool = True) -> Dict[str, Any]:
    """Create an item with an optional explicit ID and localized extra fields.

    Empty IDs are derived from the name with a unique numeric suffix.
    Reading metadata lives in item meta; extra_fields accepts only localized
    name/description keys, so it cannot override the identity or core fields.
    ``garment`` (``{kind, slot, body_slot}``) is stored on a ``garment``
    item only, like ``outfit_piece`` on an outfit piece.
    ``origin="play"`` marks an item that play itself creates (a quest, the
    outfit skill; ``core.play_origin``); it is not part of the returned item.
    A placeable item made by a package gets its image and mesh in the background;
    ``make_assets=False`` (the save of an editor) starts nothing.
    """
    if category not in VALID_ITEM_CATEGORIES:
        category = "tool"
    if rarity not in VALID_RARITIES:
        rarity = "common"

    if properties is not None:
        _validate_passive_bonuses(properties)
    items = _load_items()
    existing_ids = {it.get("id") for it in items}
    try:
        existing_ids.update(it.get("id") for it in _load_shared_items())
    except Exception:
        pass

    if item_id.strip():
        new_id = _validate_item_id(item_id.strip())
        if new_id in existing_ids:
            raise ValueError(f"Item-ID '{new_id}' existiert bereits.")
    else:
        base = _slugify_item_id(name)
        new_id = base
        suffix = 2
        while new_id in existing_ids:
            new_id = f"{base}_{suffix}"
            suffix += 1

    item = {
        "id": new_id,
        "owner": owner.strip(),
        "pages_source": pages_source.strip(),
        "portable": bool(portable),
        "world_placeable": bool(world_placeable),
        "world_size_m": _clean_world_size(world_size_m),
        **{k: v for k, v in (extra_fields or {}).items()
           if _re_module.fullmatch(r"(?:name|description)_[a-z]{2,3}(?:-[A-Za-z0-9]+)*", k)},
        "name": name.strip(),
        "description": description.strip(),
        "category": category,
        "image": None,
        "image_prompt": image_prompt.strip(),
        "prompt_fragment": (prompt_fragment or "").strip(),
        "rarity": rarity,
        "stackable": stackable,
        "max_stack": max(1, max_stack),
        "transferable": bool(transferable),
        "consumable": bool(consumable),
        "reveals_secret": reveals_secret if isinstance(reveals_secret, dict) else None,
        "effects": effects if isinstance(effects, dict) and effects else None,
        "properties": properties or {
            "enables_locations": [],
            "enables_activities": [],
            # stat_bonuses is a generic mapping from template stat keys to amounts.
            # No stat names are hardcoded; any stat defined by the template can
            # receive passive bonuses while equipped or carried.
            "stat_bonuses": {},
            "uses": None,
        },
        "created_at": utc_now_iso(),
    }
    # Set category-specific piece metadata only for matching items.
    if category == "outfit_piece" and outfit_piece:
        part = _is_part_piece(outfit_piece)
        slots = [] if part else _clean_piece_slots(outfit_piece.get("slots"))
        if not slots and not part:
            raise ValueError(
                f"outfit_piece needs non-empty 'slots' list (valid: {VALID_PIECE_SLOTS})")
        item["outfit_piece"] = {
            "slots": slots,
            "motion_damping": _motion_damping(outfit_piece.get("motion_damping", 1)),
            "covers": [s for s in _clean_piece_slots(outfit_piece.get("covers")) if s not in slots],
            "partially_covers": [s for s in _clean_piece_slots(outfit_piece.get("partially_covers")) if s not in slots],
            # Closed vocabulary (app/core/outfit_coherence.py): unknown tags
            # are dropped with a warning here, at the ONE creation path, so
            # the coherence rule can rely on them.
            "outfit_types": _normalize_outfit_types(outfit_piece.get("outfit_types")),
            "lora": _clean_piece_lora(outfit_piece.get("lora") or outfit_piece.get("loras")),
            "closable": _clean_closable(outfit_piece.get("closable"), slots),
            "exposed_detail": _clean_exposed_detail(outfit_piece.get("exposed_detail")),
            "open_below": _clean_open_below(outfit_piece.get("open_below")),
        }
        # The mode only when the input names a valid one (a choice, Ruling
        # A10); without it the piece follows the default. An ``own_mesh`` key
        # in the input is ignored (the mode replaced that flag, plan
        # 2026-11-12-unified-worn-pieces Task 2).
        mesh_mode = _clean_mesh_mode(outfit_piece.get("mesh_mode"))
        if mesh_mode is not None:
            item["outfit_piece"]["mesh_mode"] = mesh_mode
        # The own mesh's material preset (Ruling A36): stored only when it names a preset — "auto" is no key.
        material = _clean_material(outfit_piece.get("material"))
        if material is not None:
            item["outfit_piece"]["material"] = material
        piece_views = _clean_piece_views(outfit_piece.get("piece_views"))
        if piece_views:
            item["outfit_piece"]["piece_views"] = piece_views
        cutout_openings = _clean_cutout_openings(outfit_piece.get("cutout_openings"))
        if cutout_openings:
            item["outfit_piece"]["cutout_openings"] = cutout_openings
        ghost_text = _clean_ghost_text(outfit_piece.get("ghost_text"))
        if ghost_text is not None:
            item["outfit_piece"]["ghost_text"] = ghost_text
        lift = _lift(outfit_piece.get("lift"))
        if lift is not None:
            item["outfit_piece"]["lift"] = lift
        _set_jewellery(item, new_id, outfit_piece.get("jewellery"))
    if category == "garment" and garment:
        item["garment"] = _clean_garment(garment)

    # Upsert of THIS item only (review 05#12 follow-up): rewriting every item
    # from the snapshot read above would undo a concurrent edit of another one.
    _save_items([item], origin=origin)
    logger.info("Item erstellt: %s '%s' (category=%s, rarity=%s)",
                item["id"], name, category, rarity)
    if make_assets and item.get("world_placeable"):
        _start_world_assets(item["id"])
    return item


def _set_jewellery(item: Dict[str, Any], item_id: str, jewellery: Any) -> None:
    """Store the accessory description (``accessory_spec.normalize``) on ``item``'s piece, its part links checked
    (``accessory_parts.validate_links``: ValueError → the route's 400). A part item gets no slot and mode accessory."""
    if not (isinstance(jewellery, dict) and jewellery):
        return
    from app.core.accessory_spec import normalize as _normalize_jewellery
    from app.core.accessory_parts import validate_links
    spec = _normalize_jewellery(jewellery)
    validate_links(item_id, spec)
    item["outfit_piece"]["jewellery"] = spec
    if spec["kind"] == "charm":
        from app.core.garment_set import ACCESSORY
        item["outfit_piece"]["slots"] = []
        item["outfit_piece"]["mesh_mode"] = ACCESSORY


def _part_relevant_fields(item: Optional[Dict[str, Any]]) -> tuple:
    """What a part item hands its hosts' outfit text and build (its text and its ``charm`` block); () for any other
    item."""
    if not _is_part_item(item):
        return ()
    return ((item or {}).get("prompt_fragment") or "",
            repr(((item or {}).get("outfit_piece") or {}).get("jewellery", {}).get("charm")))


def _render_relevant_fields(item: Optional[Dict[str, Any]]) -> tuple:
    """The item fields the OUTFIT PROMPT is built from — everything else an
    edit can touch (name, price, category, image, slot order …) leaves every
    rendered image identical.

    ``prompt_fragment`` is the text of the piece itself;
    ``outfit_piece.partially_covers`` decides whether another slot's fragment
    is rewritten as "<piece> underneath <this piece>" and suppressed
    (``outfit_renderer.render_outfit``). ``covers`` is NOT in here on
    purpose: it changes the outfit SIGNATURE itself
    (``visible_equipped_pieces``), so its old cache entries are never served
    again anyway.
    """
    if (item or {}).get("category") == "garment":
        # A garment never reaches an outfit prompt or signature (it is worn
        # through ``equipped_mesh_pieces``): its text changes no 2D render.
        return ("garment",)
    op = (item or {}).get("outfit_piece") or {}
    from app.core.accessory_parts import part_ids_of
    return ((item or {}).get("prompt_fragment") or "",
            tuple(str(s) for s in (op.get("partially_covers") or [])),
            # a host's linked parts are named in its outfit text (``accessory_parts.compose_text``)
            tuple(part_ids_of(item)))


def _invalidate_renders_for_item(item_id: str) -> None:
    """Drops the cached renders made with this item (expression variants,
    reference renders, meshes) — they all key on the outfit signature, which
    is built from item IDs and therefore cannot notice a changed prompt."""
    try:
        from app.core.expression_regen import invalidate_variants_for_item
        invalidate_variants_for_item(item_id)
    except Exception as e:  # noqa: BLE001 — a failed purge must not fail the save
        logger.debug("Render-Invalidierung fuer %s fehlgeschlagen: %s", item_id, e)


def _exposed_detail_of(item: Optional[Dict[str, Any]]) -> bool:
    return _clean_exposed_detail(((item or {}).get("outfit_piece") or {}).get("exposed_detail"))


def _after_exposed_detail_change(item_id: str) -> None:
    """``exposed_detail`` changes only the base-body OUTFIT MODELS of its
    wearers (``base_body.after_piece_detail_change``), never a 2D render."""
    try:
        from app.core.motion_item_cache import invalidate
        invalidate()
        from app.core.base_body import after_piece_detail_change
        after_piece_detail_change(item_id)
    except Exception as e:  # noqa: BLE001 — a failed rebuild must not fail the save
        logger.warning("Outfit rebuild after the exposed_detail change of %s failed: %s", item_id, e)


def item_write_lock():
    """The lock every item read-modify-write of ``update_item`` holds (one for
    all items: the shared library is ONE file, rewritten whole). Re-entrant —
    a caller that checks the stored item before its update holds it around
    both (``piece_back_text``). Never held across an LLM / HTTP / image call."""
    from app.core.keyed_lock import keyed_lock
    return keyed_lock("item_write", "items")


def outfit_piece_lock(item_id: str):
    """The lock of ONE item's ``outfit_piece`` record (review 05#12): every
    read-modify-write of it — ``get_item`` → copy the piece → change one key →
    ``update_item`` — holds it around the read AND the write, keyed by the ITEM
    id. The piece is shared by every wearer, so a lock per character
    (``garment_item``) does not serialize two wearers' saves; and
    ``update_item`` replaces every key the update names, so an unlocked stale
    snapshot puts an earlier key's old value back. Re-entrant (RLock).

    Lock order: ``garment_item`` (character) → ``outfit_piece`` (item) →
    ``item_write``. Never taken while ``character_profile`` or the places lock
    is held (``update_item``'s follow-ups may request a wearer's Build). Never
    held across an LLM / HTTP / image / Blender call — a long job re-reads the
    item under it at the end and writes only the key it owns.
    ``update_item`` takes it itself around its read+write only (its follow-ups
    run after); the whole-item writers here take it via ``_item_locks``.
    ``scripts/smoke_outfit_piece_rmw_lock.py`` guards it."""
    from app.core.keyed_lock import keyed_lock
    return keyed_lock("outfit_piece", str(item_id))


@contextmanager
def _item_locks(item_id: str):
    """``outfit_piece_lock(item_id)`` then ``item_write_lock()`` — the pair a
    whole-item writer outside ``update_item`` holds around its fresh read and
    its write (lock order of ``outfit_piece_lock``)."""
    with outfit_piece_lock(item_id), item_write_lock():
        yield


def _clean_back_text(item: Dict[str, Any]) -> None:
    """``prompt_fragment_back`` (``piece_back_text.FIELD``, Task 11e): an outfit
    piece's optional back description — whitespace collapsed, no trailing full
    stop; an empty value and every non-outfit item drop the key."""
    from app.core.piece_back_text import FIELD, normalise
    text = normalise(item.get(FIELD)) if item.get("category") == "outfit_piece" else ""
    if text:
        item[FIELD] = text
    else:
        item.pop(FIELD, None)


#: What an item revision leaves out: the picture (a finished render is no edit of the form), the marks the readers add and
#: the old slot column, which only the list reader fills in.
_REVISION_SKIPS = ("image", "image_meta", "_shared", "slots")


def item_revision(item: Dict[str, Any]) -> str:
    """Hash of a stored item as an editor sees it; another one after every change but a new picture."""
    seen = {key: value for key, value in item.items() if key not in _REVISION_SKIPS}
    return hashlib.sha256(json.dumps(seen, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


class StaleItem(Exception):
    """The item changed since the caller loaded it."""


class NoSuchItem(LookupError):
    """There is no item with this id."""


class ItemNotSaved(RuntimeError):
    """The write of an item failed; the stored item is as before."""


def _choices_by_view(key: str, value: Any, views, choices) -> Dict[str, str]:
    if (not isinstance(value, dict) or not value
            or any(view not in views or choice not in choices for view, choice in value.items())):
        raise ValueError(f"{key} must map {' / '.join(views)} to {' / '.join(choices)}")
    return value


def _piece_patch(piece: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """``piece`` with ``changes`` in it; ValueError for a key the patch does not know or a value the piece cannot have."""
    from app.core import garment_from_worn, garment_openings, piece_material
    from app.core.garment_clothing import GHOST_TEXT_AUTO, GHOST_TEXTS
    from app.core.garment_set import FOOTWEAR_SLOT, MESH_MODES
    from app.core.garment_store import GARMENT_VIEWS, IMAGE_VIEWS
    out = dict(piece)
    single = {"mesh_mode": (None, *MESH_MODES), "material": piece_material.MATERIALS, "closable": (True, False),
              "ghost_text": (GHOST_TEXT_AUTO, *GHOST_TEXTS)}
    by_view = {"piece_views": (IMAGE_VIEWS, garment_from_worn.CHOICES),
               "cutout_openings": (GARMENT_VIEWS, garment_openings.CHOICES)}
    for key, value in changes.items():
        if key in by_view:
            named = _choices_by_view(key, value, *by_view[key])
            stored = piece.get(key) if isinstance(piece.get(key), dict) else {}
            out[key] = {**stored, **named}  # the cleaner drops "auto"
        elif key not in single:
            raise ValueError(f"{str(key)[:40]!r} cannot be changed here")
        elif key == "closable":
            if not isinstance(value, bool):
                raise ValueError("closable must be true or false")
            if value and set(piece.get("slots") or ()) == {FOOTWEAR_SLOT}:
                raise ValueError("Footwear cannot be worn open")
            out[key] = value
        else:
            if value is not None and not isinstance(value, str) or value not in single[key]:
                raise ValueError(f"{key} must be one of {', '.join(str(c) for c in single[key] if c)}")
            out[key] = value  # the cleaner drops "auto" and None
    return out


def patch_outfit_piece(item_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Change exactly the keys of ``changes`` inside the item's ``outfit_piece``, in one step under its lock (the piece is
    shared by every wearer); everything else stays as stored. Runs nothing. Keys: ``mesh_mode`` (None = the default),
    ``material``, ``closable``, ``ghost_text``, and per view ``piece_views`` / ``cutout_openings``, where a view that is not
    named stays; "auto" drops a choice. The stored item. NoSuchItem, ItemNotSaved or
    ValueError, each with nothing stored."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Name at least one setting of the outfit piece")
    with outfit_piece_lock(item_id):
        item = get_item(item_id)
        if not item:
            raise NoSuchItem(item_id)
        if item.get("category") != "outfit_piece":
            raise ValueError(f"{str(item_id)[:80]!r} is no outfit piece")
        piece = item.get("outfit_piece") if isinstance(item.get("outfit_piece"), dict) else {}
        saved = update_item(item_id, {"outfit_piece": _piece_patch(piece, changes)})
        if saved is None:
            raise NoSuchItem(item_id)
    logger.info("Outfit piece %s: %s", item_id, changes)
    return saved


def update_item(item_id: str,
    updates: Dict[str, Any], *, base_revision: Optional[str] = None,
    make_assets: bool = True) -> Optional[Dict[str, Any]]:
    """Update a world or shared item; callers must be admin-only.

    ``base_revision`` (an editor that was open for a while): StaleItem when the stored item has another one by now;
    looked at under the lock of the write. ItemNotSaved when the write failed; then no follow-up ran. ``make_assets``: as in ``add_item``, when the item becomes placeable.

    Changing a field that reaches the image prompt invalidates the cached
    renders of every combination this item is part of (see
    ``_render_relevant_fields``) — here rather than in the route, so that a
    piece edit through any path leaves no stale T-pose or mesh behind.
    The read-modify-write runs under ``item_write_lock``; the follow-ups
    (render invalidation, outfit rebuilds) after it.
    """
    if "properties" in updates:
        _validate_passive_bonuses(updates["properties"])
    # Spell-only metadata (see spell_engine.build_spell_catalog). Anything
    # carrying an incantation is treated as a castable spell, so these keys
    # may only persist on items with category "spell" — otherwise a copied
    # spell turned consumable would still show up (and cast) as a spell.
    spell_only = {
        "incantation", "spell_mode", "clone_item_id",
        "success_chance", "copy_on_give",
        "success_text", "fail_text", "cast_activity",
        "anchor_item_id", "teleport_subject", "cost",
    }
    allowed = {
        "name", "description", "owner", "pages_source", "portable",
        "category", "image", "image_prompt",
        "rarity", "stackable", "max_stack", "properties",
        "transferable", "consumable", "reveals_secret",
        "prompt_fragment", "prompt_fragment_back", "outfit_piece", "effects", "garment",
        # Tracker: while carried, the carrier sees the target's location in the prompt.
        "tracks_character",
        "world_placeable", "world_size_m",
    } | spell_only

    def _apply_updates(item: Dict[str, Any]) -> Dict[str, Any]:
        # An outfit_piece update that does not name ``mesh_mode`` (a partial
        # edit) keeps the stored mode; a stored item WITHOUT a mode stays
        # without one and reads the default. An update that names an invalid
        # mode (null, "") clears it — back to the default, never the default
        # written down (Ruling A10: a stored mode is a choice). The
        # removed ``own_mesh`` flag is never written: neither from the INPUT
        # nor carried through from the stored piece (the boot migration
        # ``app/core/figure_migration.py`` judged it into the mode).
        prev_piece = item.get("outfit_piece") if isinstance(item.get("outfit_piece"), dict) else {}
        prev_mesh_mode = prev_piece.get("mesh_mode")
        prev_material = prev_piece.get("material")
        prev_piece_views = prev_piece.get("piece_views")
        prev_cutout_openings = prev_piece.get("cutout_openings")
        prev_ghost_text = prev_piece.get("ghost_text")
        # Same for ``closable``: kept when the update does not name it.
        prev_closable = prev_piece.get("closable")
        # A172: the template parameters (``garment_template.set_params``) — kept when the update does not name
        # them, a dict replaces them, anything else clears them. Without this every save of the piece (the
        # parameter dialog's Save included) dropped them while reporting success.
        prev_template = prev_piece.get("template")
        # Ruling A118: the accessory description (``accessory_spec``) — kept when the update does not name it, a
        # dict is normalized (an unknown kind refuses the save), null clears it.
        prev_jewellery = prev_piece.get("jewellery")
        prev_exposed_detail = _clean_exposed_detail((item.get("outfit_piece") or {}).get("exposed_detail"))
        # Same for ``open_below`` (contact rules): kept when the update does not name it.
        prev_open_below = _clean_open_below((item.get("outfit_piece") or {}).get("open_below"))
        # Same for ``lift``; an explicit null resets it to the slot default.
        prev_lift = (item.get("outfit_piece") or {}).get("lift")
        for key, value in updates.items():
            if key in allowed or _re_module.fullmatch(r"(?:name|description)_[a-z]{2,3}(?:-[A-Za-z0-9]+)*", key):
                item[key] = value
        if item.get("category") not in VALID_ITEM_CATEGORIES:
            item["category"] = "tool"
        if item.get("rarity") not in VALID_RARITIES:
            item["rarity"] = "common"
        if item.get("category") == "outfit_piece":
            op = item.get("outfit_piece") or {}
            part = _is_part_piece({"jewellery": op.get("jewellery") if "jewellery" in op else prev_jewellery})
            slots = [] if part else _clean_piece_slots(op.get("slots"))
            if not slots and not part:
                raise ValueError(
                    f"outfit_piece needs non-empty 'slots' list (valid: {VALID_PIECE_SLOTS})")
            item["outfit_piece"] = {
                "slots": slots,
                "motion_damping": _motion_damping(op.get("motion_damping", 1)),
                "covers": [s for s in _clean_piece_slots(op.get("covers")) if s not in slots],
                "partially_covers": [s for s in _clean_piece_slots(op.get("partially_covers")) if s not in slots],
                # Same closed vocabulary as on create — an edit must not be
                # able to smuggle a tag past the rule.
                "outfit_types": _normalize_outfit_types(op.get("outfit_types")),
                "lora": _clean_piece_lora(op.get("lora")),
                "exposed_detail": (_clean_exposed_detail(op.get("exposed_detail")) if "exposed_detail" in op
                                   else prev_exposed_detail),
                "open_below": (_clean_open_below(op.get("open_below")) if "open_below" in op
                               else prev_open_below),
            }
            mesh_mode = _clean_mesh_mode(op.get("mesh_mode") if "mesh_mode" in op else prev_mesh_mode)
            if mesh_mode is not None:
                item["outfit_piece"]["mesh_mode"] = mesh_mode
            # Like the mode: kept when the update does not name it, "auto" / anything else clears it.
            material = _clean_material(op.get("material") if "material" in op else prev_material)
            if material is not None:
                item["outfit_piece"]["material"] = material
            # Ruling A46, "Piece-only views from": kept when the update does not name it, Auto = no key.
            piece_views = _clean_piece_views(op.get("piece_views") if "piece_views" in op else prev_piece_views)
            if piece_views:
                item["outfit_piece"]["piece_views"] = piece_views
            # Ruling A60, "Openings from the worn view": kept when the update does not name it, Auto = no key.
            cutout_openings = _clean_cutout_openings(op.get("cutout_openings") if "cutout_openings" in op
                                                     else prev_cutout_openings)
            if cutout_openings:
                item["outfit_piece"]["cutout_openings"] = cutout_openings
            # A183, "Piece-only text": kept when the update does not name it, Auto = no key.
            ghost_text = _clean_ghost_text(op.get("ghost_text") if "ghost_text" in op else prev_ghost_text)
            if ghost_text is not None:
                item["outfit_piece"]["ghost_text"] = ghost_text
            if "closable" in op:
                item["outfit_piece"]["closable"] = _clean_closable(op.get("closable"), slots)
            elif prev_closable is not None:
                item["outfit_piece"]["closable"] = _clean_closable(prev_closable, slots)
            template = op.get("template") if "template" in op else prev_template
            if isinstance(template, dict) and template:
                item["outfit_piece"]["template"] = template
            jewellery = op.get("jewellery") if "jewellery" in op else prev_jewellery
            _set_jewellery(item, item_id, jewellery)
            lift = _lift(op.get("lift") if "lift" in op else prev_lift)
            if lift is not None:
                item["outfit_piece"]["lift"] = lift
        else:
            item.pop("outfit_piece", None)
        if item.get("category") == "garment" and "garment" in item:
            item["garment"] = _clean_garment(item["garment"])
        elif item.get("category") != "garment":
            item.pop("garment", None)
        # Same guard as outfit_piece: an edit (or the create route's
        # extras pass-through) must not smuggle spell fields onto a
        # non-spell item.
        if item.get("category") == "spell" and "cost" in item:
            raw_cost = item["cost"]
            item["cost"] = {key: value for key, value in raw_cost.items()
                            if isinstance(key, str) and key.strip()
                            and isinstance(value, int) and not isinstance(value, bool)
                            and 1 <= value <= 100} if isinstance(raw_cost, dict) else {}
        if item.get("category") != "spell":
            for key in spell_only:
                item.pop(key, None)
        _clean_back_text(item)
        item["world_placeable"] = bool(item.get("world_placeable", False))
        item["world_size_m"] = _clean_world_size(item.get("world_size_m"))
        return item

    found: Optional[Dict[str, Any]] = None
    _placeable_before = False
    # The item lock as well (review 05#12): a setter holding it outside keeps
    # its read and this write one step (RLock). Only around the read+write —
    # the follow-ups below run after both locks are released.
    with _item_locks(item_id):
        if base_revision is not None:
            stored = get_item(item_id)
            if stored and item_revision(stored) != base_revision:
                raise StaleItem(item_id)
        # Write shared items to shared/items/items.json.
        if is_shared_item(item_id):
            shared = _load_shared_items()
            for idx, item in enumerate(shared):
                if item.get("id") == item_id:
                    # The _shared flag is a runtime marker, not persisted data.
                    item.pop("_shared", None)
                    _before = _render_relevant_fields(item)
                    _part_before = _part_relevant_fields(item)
                    _detail_before = _exposed_detail_of(item)
                    _placeable_before = bool(item.get("world_placeable", False))
                    shared[idx] = _apply_updates(item)
                    try:
                        _save_shared_items(shared)
                    except OSError as e:
                        _invalidate_shared_items_cache()  # the cached entry was changed in place
                        raise ItemNotSaved(item_id) from e
                    logger.info("Shared item updated: %s", item_id)
                    found = {**shared[idx], "_shared": True}
                    break
        else:
            # World items: DB / items.json — only this row is written (a
            # snapshot of every item would clobber a concurrent edit).
            for item in _load_items():
                if item.get("id") == item_id:
                    _before = _render_relevant_fields(item)
                    _part_before = _part_relevant_fields(item)
                    _detail_before = _exposed_detail_of(item)
                    _placeable_before = bool(item.get("world_placeable", False))
                    _apply_updates(item)
                    if not _save_items([item]):
                        raise ItemNotSaved(item_id)
                    logger.info("Item updated: %s", item_id)
                    found = item
                    break
    if found is None:
        return None
    if _render_relevant_fields(found) != _before:
        _invalidate_renders_for_item(item_id)
    if _part_relevant_fields(found) != _part_before:
        # a part's text reaches its hosts' outfit text: their renders go too (plan-anhaenger Task 2)
        from app.core.accessory_parts import used_by
        for host in used_by(item_id):
            _invalidate_renders_for_item(host["item_id"])
    if _exposed_detail_of(found) != _detail_before:
        _after_exposed_detail_change(item_id)
    if not _placeable_before and bool(found.get("world_placeable", False)):
        from app.core.item_placement import backfill_anchors
        backfill_anchors(item_id)
        if make_assets:
            _start_world_assets(item_id)
    return found


def delete_item(item_id: str) -> bool:
    """Delete a world or shared item and remove room and inventory references."""
    # Delete shared items from shared/items/items.json and the image directory.
    # Inventory references cannot be removed because shared items belong
    # to no particular world. Affected worlds retain phantom references,
    # which have no effect because get_item no longer finds the item.
    if is_shared_item(item_id):
        # The library is one file, rewritten whole: under the item locks, or a
        # concurrent piece save of another shared item would be undone.
        with _item_locks(item_id):
            shared = _load_shared_items()
            new_shared = [s for s in shared if s.get("id") != item_id]
            if len(new_shared) == len(shared):
                return False
            # Raises on a failed write — then no file is touched.
            _save_shared_items(new_shared)
        _remove_item_media(_get_shared_dir() / "items", item_id)
        logger.info("Shared item deleted: %s", item_id)
        return True
    if any(i.get("id") == item_id for i in _load_items()):
        # An explicit row DELETE — and nothing else: re-upserting the other
        # items from the snapshot read above would clobber a concurrent edit
        # of any of them.
        try:
            with transaction() as conn:
                conn.execute("DELETE FROM items WHERE id=?", (item_id,))
                # Also out of every inventory and room storage
                conn.execute("DELETE FROM inventory_items WHERE item_id=?", (item_id,))
        except Exception as e:
            # The row is still there: its files stay too.
            logger.error("delete_item DB error for %s: %s", item_id, e)
            return False
        from app.core.motion_item_cache import invalidate
        invalidate()
        _remove_item_media(get_storage_dir() / "items", item_id)
        logger.info("Item deleted: %s", item_id)
        return True
    return False


def _remove_item_media(root: Path, item_id: str) -> None:
    """Remove ``root/<item_id>`` (with the cached thumbnails of its files) and
    the item's stored piece-only views — only after the item's record is gone."""
    from app.core import media_cleanup, thumbnails
    d = root / item_id
    if d.is_dir() and not d.is_symlink() and media_cleanup.contained(root, d):
        try:
            thumbnails.forget_sources(f for f in d.iterdir() if f.is_file())
        except OSError as e:
            logger.debug("item media: thumb sweep %s: %s", d, e)
    media_cleanup.remove_owned_dir(root, item_id)
    from app.core.garment_template_views import STORE
    media_cleanup.remove_owned_dir(get_storage_dir() / STORE, item_id)


def move_item_to_shared(item_id: str) -> Dict[str, Any]:
    """Move a world item into the shared library, including its image directory.

    Return {"status": "ok"|"error", "reason"?}.
    """
    with _item_locks(item_id):
        return _move_item_to_shared_locked(item_id)


def _move_item_to_shared_locked(item_id: str) -> Dict[str, Any]:
    """``move_item_to_shared`` under ``_item_locks(item_id)``."""
    import shutil
    if is_shared_item(item_id):
        return {"status": "error", "reason": "already_shared"}
    items = _load_items()
    target = None
    for it in items:
        if it.get("id") == item_id:
            target = it
            break
    if not target:
        return {"status": "error", "reason": "not_found"}

    # 1) Copy media to shared first (non-destructively), commit DB delete +
    #    shared list update, and only remove the world item directory once the
    #    world DB row is gone (prevents split-brain on DB errors).
    src = _get_item_dir(item_id)
    dst = _get_shared_item_dir(item_id, create=True)
    copied_files = []
    if src.exists():
        for child in src.iterdir():
            if child.is_file():
                _tgt = dst / child.name
                shutil.copy2(str(child), str(_tgt))
                copied_files.append(_tgt)

    prev_shared = _load_shared_items()
    shared = [s for s in prev_shared if s.get("id") != item_id]
    shared.append(target)
    _save_shared_items(shared)

    try:
        with transaction() as conn:
            conn.execute("DELETE FROM items WHERE id=?", (item_id,))
    except Exception as e:
        logger.error("move_item_to_shared DB-DELETE Fehler fuer %s: %s", item_id, e)
        try:
            _save_shared_items(prev_shared)
        except Exception:
            pass
        for _tgt in copied_files:
            _tgt.unlink(missing_ok=True)
        return {"status": "error", "reason": "db_error"}

    if src.exists():
        for child in list(src.iterdir()):
            try:
                if child.is_file() or child.is_symlink():
                    child.unlink()
            except OSError:
                pass
        try:
            src.rmdir()
        except OSError:
            pass

    logger.info("Item %s moved to the shared library", item_id)
    return {"status": "ok", "item_id": item_id}


def move_item_to_world(item_id: str) -> Dict[str, Any]:
    """Move a shared item into the user world, including its image."""
    with _item_locks(item_id):
        return _move_item_to_world_locked(item_id)


def _move_item_to_world_locked(item_id: str) -> Dict[str, Any]:
    """``move_item_to_world`` under ``_item_locks(item_id)``."""
    import shutil
    shared_item = get_shared_item(item_id)
    if not shared_item:
        return {"status": "error", "reason": "not_in_shared"}
    items = _load_items()
    if any(it.get("id") == item_id for it in items):
        return {"status": "error", "reason": "already_in_world"}

    # 1) Add an exact copy to the world list without the _shared flag.
    # Upsert of THIS item only — never a rewrite of every item from a snapshot.
    _save_items([{k: v for k, v in shared_item.items() if k != "_shared"}])

    # 2) Transfer the image directory.
    src = _get_shared_item_dir(item_id)
    dst = _get_item_dir(item_id, create=True)
    if src.exists():
        for child in src.iterdir():
            _tgt = dst / child.name
            if _tgt.exists():
                _tgt.unlink()
            shutil.move(str(child), str(_tgt))
        try:
            src.rmdir()
        except OSError:
            pass

    # 3) Remove from shared storage.
    _save_shared_items([s for s in _load_shared_items() if s.get("id") != item_id])
    logger.info("Item %s moved to the world", item_id)
    return {"status": "ok", "item_id": item_id}


def set_item_image(item_id: str, image_filename: str) -> bool:
    """Set the image of a world or shared item (fresh read + write under
    ``_item_locks``)."""
    with _item_locks(item_id):
        return _set_item_field_locked(item_id, "image", image_filename)


def _set_item_field_locked(item_id: str, key: str, value: Any) -> bool:
    """Store ``key`` on ONE item; the caller holds ``_item_locks(item_id)``.
    A world item is upserted alone, the shared library rewritten whole."""
    if is_shared_item(item_id):
        shared = _load_shared_items()
        for item in shared:
            if item.get("id") == item_id:
                item[key] = value
                _save_shared_items(shared)
                return True
        return False
    for item in _load_items():
        if item.get("id") == item_id:
            item[key] = value
            # Upsert of THIS item only — rewriting every item from a snapshot
            # would clobber a concurrent edit of another one.
            return _save_items([item])
    return False


def replace_item_image(item_id: str, new_name: str) -> bool:
    """Point the item at ``new_name`` and remove the image it pointed at
    BEFORE — read fresh under ``keyed_lock("item_image", id)``.

    The old image is taken from the record at the moment of the switch, never
    from a snapshot taken when a render started: two queued regenerations
    would otherwise both remove the same first image and orphan the second.
    The old file goes only after the new name is stored, and never when it
    IS the new name (two renders finishing in the same second). False = the
    item is gone or the write failed; nothing is removed then."""
    from app.core import media_cleanup, thumbnails
    from app.core.keyed_lock import keyed_lock
    iid = require_item_id(item_id)
    with keyed_lock("item_image", iid):
        item = get_item(iid)
        if not item:
            return False
        old = (item.get("image") or "").strip()
        if not set_item_image(iid, new_name):
            return False
        if not old or old == new_name:
            return True
        d = _get_shared_item_dir(iid) if item.get("_shared") else _get_item_dir(iid)
        old_path = d / old
        if ("/" in old or "\\" in old or old.startswith(".")
                or not media_cleanup.contained(d, old_path)):
            logger.warning("replace_item_image %s: old name %r refused", iid, old[:80])
            return True
        if old_path.is_file():
            thumbnails.forget_sources([old_path])
            media_cleanup.remove_files([old_path])
    return True


def set_item_image_meta(item_id: str, meta: Dict[str, Any]) -> bool:
    """Store image generation metadata such as backend and model.

    Like set_gallery_image_meta, the Game Admin generation dialog displays
    this metadata as a caption below the image. Fresh read + write of this
    item only, under ``_item_locks`` (review 05#12 follow-up: it used to
    rewrite every item from a snapshot, undoing a concurrent piece save).
    """
    with _item_locks(item_id):
        return _set_item_field_locked(item_id, "image_meta", dict(meta))


# ============================================================
# 2. ROOM ITEMS (embedded in world.json)
# ============================================================

def get_room_items(location_id: str, room_id: str, *, strict: bool = False) -> List[Dict[str, Any]]:
    """Return room items; strict reads distinguish missing context from an empty room."""
    from app.models.world import get_location_by_id, get_room_by_id
    location = get_location_by_id(location_id, strict=strict)
    if not location:
        if strict:
            raise LookupError(f"Location not found: {location_id}")
        return []
    room = get_room_by_id(location, room_id)
    if not room:
        if strict:
            raise LookupError(f"Room not found: {location_id}/{room_id}")
        return []
    # A part item is worn through its host, never lies in a room (plan-anhaenger Task 2): a stored entry is hidden.
    return [e for e in room.get("items", []) if not _is_part_item(get_item(str(e.get("item_id") or "")))]


def discovery_value(viewer: str, *, profile: dict | None = None) -> int:
    """Effective configured discovery stat; a missing stat counts as zero."""
    from app.core import config
    from app.core.stat_boosts import effective_stat
    from app.models.character import get_character_profile
    if profile is None:
        profile = get_character_profile(viewer) or {}
    from app.core.modifiers import factor
    from app.core.config_schema import field_default
    stat = config.get("inventory.discovery_stat", field_default("inventory", "discovery_stat"))
    value = effective_stat(profile, stat) or 0
    return round(value * factor(viewer, "discovery", profile=profile))


def discovered_by(location_id: str, room_id: str, item_id: str) -> list[str]:
    """Names that found this placement, in stable alphabetical order."""
    rows = get_connection().execute(
        "SELECT character_name FROM item_discoveries "
        "WHERE location_id=? AND room_id=? AND item_id=? ORDER BY character_name",
        (location_id, room_id, item_id)).fetchall()
    return [row[0] for row in rows]


def placement_seen_by(viewer: str, location_id: str, room_id: str, placement: dict) -> bool:
    """Pure visibility read for a room placement: no locks, no inserts, no notifications."""
    if not placement.get("hidden"):
        return True
    if not viewer:
        return False
    item_id = placement.get("item_id", "")
    if not item_id:
        return False
    return viewer in discovered_by(location_id, room_id, item_id)


def placement_visible_to(viewer: str, location_id: str, room_id: str,
                         placement: dict, *, profile: dict | None = None) -> bool:
    """Reveal a hidden placement once per viewer, without changing world geometry.

    Serialize discovery with removal so a stale reader cannot recreate rows
    after a placement has gone. Only an existing placement can be discovered.
    Notify only the successful inserter, after releasing the world lock and
    committing discovery. Callers must not hold the world lock themselves.
    """
    from app.models.world import world_write_lock
    if not placement.get("hidden"):
        return True
    if not viewer:
        return False
    item_id = placement.get("item_id", "")
    with world_write_lock:
        current = next((p for p in get_room_items(location_id, room_id)
                        if p.get("item_id") == item_id), None)
        if current is None:
            return False
        if not current.get("hidden"):
            return True
        if viewer in discovered_by(location_id, room_id, item_id):
            return True
        if profile is None:
            from app.models.character import get_character_profile
            profile = get_character_profile(viewer) or {}
        if discovery_value(viewer, profile=profile) < int(current.get("discovery_difficulty", 0)):
            return False
        with transaction() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO item_discoveries "
                "(location_id, room_id, item_id, character_name, game_ts) VALUES (?, ?, ?, ?, ?)",
                (location_id, room_id, item_id, viewer, game_time().canonical())).rowcount == 1
    if inserted:
        from app.core.hooks import emit
        from app.core.i18n import localized, t
        from app.core.keyed_lock import _after_locks
        from app.models.notifications import create_notification
        lang = profile.get("language") or "de"
        item = get_item(item_id)
        item_name = localized(item, "name", lang) or item_id
        create_notification(
            viewer, t("You discovered {item}.", lang).format(item=item_name),
            notification_type="item_discovered",
            metadata={"item_id": item_id, "location_id": location_id, "room_id": room_id})
        if item and item.get("world_placeable"):
            from app.core import sync_topics
            sync_topics.avatars([viewer], "self")
        _after_locks(lambda: emit("item.discovered", character=viewer, location_id=location_id,
                                  room_id=room_id, item_id=item_id))
    return True


def add_item_to_room(location_id: str,
    room_id: str,
    item_id: str,
    quantity: int = 1,
    hidden: bool = False,
    discovery_difficulty: int = 0,
    note: str = "",
    anchor: Optional[Dict[str, Any]] = None,
    play_quantity: int = 0) -> bool:
    """Place an item in a room.

    ``play_quantity`` of the pieces are created by play itself (a quest) and
    are counted on the entry (``core.play_origin``). A dropped item is not.

    Reads the world FRESH under ``world_write_lock`` and writes back exactly
    the one location the item lands in. Before 2026-09-21 this handed the
    whole world snapshot to the writer, so an item drop deleted every
    location another thread had created in the meantime.
    """
    from app.models.world import (_load_world_data, upsert_location,
                                  world_write_lock)

    # Check that the item exists.
    item = get_item(item_id)
    if not item:
        return False
    if _is_part_item(item):
        logger.warning("part item %s is worn through its host, not placed in a room", item_id)
        return False
    if _is_hair_item(item):
        logger.warning("hairstyle %s is worn through Figure → Hairstyles, not placed in a room", item_id)
        return False

    placeable = bool(item.get("world_placeable"))

    def _place_units(loc: Dict[str, Any], room: Dict[str, Any], entry: Dict[str, Any]) -> None:
        # One anchor per unit: an explicit spot (the dropper's feet) goes to
        # the first added unit, every other unit gets a free spot of its own.
        if not placeable:
            return
        from app.core.item_placement import entry_anchors, fill_anchors
        if anchor is not None:
            entry["anchors"] = list(entry_anchors(entry)) + [dict(anchor)]
        fill_anchors(loc, room, entry, item)

    with world_write_lock:
        for loc in _load_world_data().get("locations", []):
            if loc.get("id") == location_id:
                for room in loc.get("rooms", []):
                    if room.get("id") == room_id:
                        room_items = room.get("items", [])
                        # Increase the quantity of an existing entry.
                        for ri in room_items:
                            if ri.get("item_id") == item_id:
                                visible_before = not ri.get("hidden", False)
                                ri["quantity"] = ri.get("quantity", 1) + quantity
                                add_units(ri, play_quantity)
                                ri["hidden"] = hidden
                                ri["discovery_difficulty"] = max(0, min(999, int(discovery_difficulty)))
                                if note:
                                    ri["note"] = note
                                _place_units(loc, room, ri)
                                if not upsert_location(loc, sync_world=False):
                                    return False
                                from app.core import sync_topics
                                sync_topics.room_items_changed(
                                    location_id, room_id, visible_before, not hidden, item_id=item_id)
                                return True
                        # Add a new entry.
                        new_entry: Dict[str, Any] = {
                            "item_id": item_id,
                            "quantity": max(1, quantity),
                            "hidden": hidden,
                            "discovery_difficulty": max(0, min(999, int(discovery_difficulty))),
                            "note": note.strip(),
                        }
                        add_units(new_entry, play_quantity)
                        room_items.append(new_entry)
                        room["items"] = room_items
                        _place_units(loc, room, new_entry)
                        if not upsert_location(loc, sync_world=False):
                            return False
                        from app.core import sync_topics
                        sync_topics.room_items_changed(
                            location_id, room_id, False, not hidden, item_id=item_id)
                        logger.info("Item %s in Raum %s/%s platziert", item_id, location_id, room_id)
                        return True
        return False


def remove_item_from_room(location_id: str,
    room_id: str,
    item_id: str,
    quantity: int = 1,
    unit: Optional[int] = None) -> bool:
    """Remove an item from a room or reduce its quantity.

    Same rule as :func:`add_item_to_room`: fresh read under the world write
    lock, and only the one location is written back. Every piece lies on its
    own anchor: ``unit`` (an index into ``item_placement.entry_anchors``) is
    the piece that leaves first — the one the player reached for; without it,
    or for further pieces, the last anchors go.
    """
    from app.models.world import (_load_world_data, upsert_location,
                                  world_write_lock)

    with world_write_lock:
        for loc in _load_world_data().get("locations", []):
            if loc.get("id") == location_id:
                for room in loc.get("rooms", []):
                    if room.get("id") == room_id:
                        room_items = room.get("items", [])
                        for ri in room_items:
                            if ri.get("item_id") == item_id:
                                visible_before = not ri.get("hidden", False)
                                take_units(ri, quantity)
                                ri["quantity"] = ri.get("quantity", 1) - quantity
                                if ri["quantity"] <= 0:
                                    room_items.remove(ri)
                                else:
                                    from app.core.item_placement import take_anchor
                                    take_anchor(ri, unit)
                                room["items"] = room_items
                                if not upsert_location(loc, sync_world=False):
                                    return False
                                if ri["quantity"] <= 0:
                                    with transaction() as conn:
                                        conn.execute(
                                            "DELETE FROM item_discoveries WHERE location_id=? AND room_id=? AND item_id=?",
                                            (location_id, room_id, item_id))
                                from app.core import sync_topics
                                sync_topics.room_items_changed(
                                    location_id, room_id, visible_before,
                                    visible_before and ri["quantity"] > 0, item_id=item_id)
                                logger.info("Item %s aus Raum %s/%s entfernt", item_id, location_id, room_id)
                                return True
        return False


def find_item_location(item_id: str,
                        exclude_character: str = "") -> Optional[Dict[str, Any]]:
    """Find an item physical location for teleport spell anchor lookup.

    Search character inventories before room placements. exclude_character
    excludes a holder so a caster carrying the anchor does not teleport to
    itself. Return {"kind": "character", "character": name},
    {"kind": "room", "location_id": id, "room_id": id}, or None.
    """
    if not item_id:
        return None
    # 1) Character inventories.
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT character_name FROM inventory_items WHERE item_id=?",
            (item_id,),
        ).fetchall()
        for r in rows:
            holder = (r[0] or "").strip()
            if not holder:
                continue
            if exclude_character and holder == exclude_character:
                continue
            return {"kind": "character", "character": holder}
    except Exception as e:
        logger.debug("find_item_location DB-Fehler: %s", e)
    # 2) Room items.
    try:
        from app.models.world import list_locations
        for loc in list_locations() or []:
            for room in loc.get("rooms", []) or []:
                for ri in room.get("items", []) or []:
                    if ri.get("item_id") == item_id:
                        return {
                            "kind": "room",
                            "location_id": loc.get("id") or "",
                            "room_id": room.get("id") or "",
                        }
    except Exception as e:
        logger.debug("find_item_location room-scan failed: %s", e)
    return None


def remove_item_everywhere(item_id: str) -> dict:
    """Remove a world item from all five places in order, leaving shared library items untouched.

    Clears, in order:
    1. equipment (``equipped_items``, ``equipped_pieces``, ``equipped_mesh_pieces``) for every holder;
    2. every character inventory (under ``keyed_lock("character_profile", name)``, emitting
       ``inventory.changed`` via ``remove_from_inventory(..., force=True)``);
    3. every room placement (via ``remove_item_from_room`` with no profile lock held);
    4. leftover discovery rows in ``item_discoveries``;
    5. the item definition row and its media via ``delete_item``.

    A shared library item (``is_shared_item(item_id)``) is never touched.
    """
    if is_shared_item(item_id):
        return {
            "item_id": item_id,
            "shared": True,
            "found": True,
            "deleted": False,
            "unequipped": [],
            "inventories": [],
            "placements": [],
            "discoveries": 0,
        }

    from app.core.keyed_lock import keyed_lock

    existed_at_start = get_item(item_id) is not None
    unequipped: List[str] = []
    inventories: List[str] = []
    placements: List[List[str]] = []
    discoveries = 0

    # 1 & 2) Equipment and inventories per holder, under the holder's profile lock.
    holders: List[str] = []
    try:
        rows = get_connection().execute(
            "SELECT DISTINCT character_name FROM inventory_items WHERE item_id=?",
            (item_id,),
        ).fetchall()
        holders = sorted({(r[0] or "").strip() for r in rows if (r[0] or "").strip()})
    except Exception as e:
        logger.warning("remove_item_everywhere %s: holder query failed: %s", item_id, e)

    for name in holders:
        try:
            with keyed_lock("character_profile", name):
                unequipped_any = False
                try:
                    if unequip_item(name, item_id, source="quest_cleanup").get("status") == "ok":
                        unequipped_any = True
                except Exception as e:
                    logger.warning("remove_item_everywhere %s: unequip_item failed for %s: %s",
                                   item_id, name, e)
                try:
                    if unequip_piece(name, item_id=item_id, source="quest_cleanup").get("status") == "ok":
                        unequipped_any = True
                except Exception as e:
                    logger.warning("remove_item_everywhere %s: unequip_piece failed for %s: %s",
                                   item_id, name, e)
                try:
                    mesh_pieces = get_equipped_mesh_pieces(name)
                    for slot, worn_id in list(mesh_pieces.items()):
                        if worn_id == item_id:
                            if unequip_mesh_piece(name, slot):
                                unequipped_any = True
                except Exception as e:
                    logger.warning("remove_item_everywhere %s: unequip_mesh_piece failed for %s: %s",
                                   item_id, name, e)
                if unequipped_any:
                    unequipped.append(name)

                qty = get_item_quantity(name, item_id)
                if qty > 0 and remove_from_inventory(name, item_id, quantity=qty, force=True):
                    inventories.append(name)
        except Exception as e:
            logger.warning("remove_item_everywhere %s: holder cleanup failed for %s: %s",
                           item_id, name, e)

    # 3) Room placements (no profile lock held).
    room_targets: List[tuple] = []
    try:
        from app.models.world import _load_world_data
        for loc in (_load_world_data() or {}).get("locations", []) or []:
            loc_id = str(loc.get("id") or "")
            if not loc_id:
                continue
            for room in loc.get("rooms", []) or []:
                room_id = str(room.get("id") or "")
                if not room_id:
                    continue
                for ri in room.get("items", []) or []:
                    if ri.get("item_id") == item_id:
                        qty = max(1, int(ri.get("quantity", 1) or 1))
                        room_targets.append((loc_id, room_id, qty))
    except Exception as e:
        logger.warning("remove_item_everywhere %s: room scan failed: %s", item_id, e)

    for loc_id, room_id, qty in room_targets:
        try:
            if remove_item_from_room(loc_id, room_id, item_id, quantity=qty):
                placements.append([loc_id, room_id])
        except Exception as e:
            logger.warning("remove_item_everywhere %s: room removal failed for %s/%s: %s",
                           item_id, loc_id, room_id, e)

    # 4) Leftover discovery rows.
    try:
        with transaction() as conn:
            cur = conn.execute("DELETE FROM item_discoveries WHERE item_id=?", (item_id,))
            discoveries = max(0, int(cur.rowcount or 0))
    except Exception as e:
        logger.warning("remove_item_everywhere %s: discovery sweep failed: %s", item_id, e)

    # 5) Item definition row and media.
    deleted = False
    try:
        deleted = bool(delete_item(item_id))
    except Exception as e:
        logger.warning("remove_item_everywhere %s: delete_item failed: %s", item_id, e)

    found = bool(existed_at_start or inventories or placements or discoveries)
    return {
        "item_id": item_id,
        "shared": False,
        "found": found,
        "deleted": deleted,
        "unequipped": sorted(unequipped),
        "inventories": sorted(inventories),
        "placements": placements,
        "discoveries": discoveries,
    }


# ============================================================
# 3. CHARACTER INVENTORY
# ============================================================

#: How many entries a character carries at most; outfit pieces are not counted (``add_to_inventory``).
MAX_SLOTS = 20


def _load_inventory(character_name: str, *, strict: bool = False) -> Dict[str, Any]:
    """Load a character inventory from the database. A DB error is logged
    and reads as an empty inventory — or raises with ``strict`` (a boot
    migration that must not take "unreadable" for "owns nothing")."""
    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT item_id, quantity, acquired_at, meta "
            "FROM inventory_items WHERE character_name=? ORDER BY acquired_at ASC",
            (character_name,),
        ).fetchall()
        inventory = []
        for r in rows:
            meta = {}
            try:
                meta = json.loads(r[3] or "{}")
            except Exception:
                swallowed(logger, "inventory._load_inventory: item meta")
            entry = {
                "item_id": r[0],
                "quantity": r[1] or 1,
                "obtained_at": r[2] or "",
                **meta,
            }
            inventory.append(entry)
        return {"inventory": inventory, "max_slots": MAX_SLOTS, "last_updated": None}
    except Exception as e:
        if strict:
            raise
        # No JSON fallback reader: the DB is the only source of character data.
        logger.warning("_load_inventory DB error for %s: %s", character_name, e)
        return {"inventory": [], "max_slots": MAX_SLOTS, "last_updated": None}


def _load_inventory_for_write(character_name: str) -> Optional[Dict[str, Any]]:
    """The inventory a writer decides on, or None when it could not be read:
    an unreadable inventory must never pass for an empty one."""
    try:
        return _load_inventory(character_name, strict=True)
    except Exception as e:
        logger.error("Inventory of %s could not be read, nothing is changed: %s", character_name, e)
        return None


def _entry_of(data: Dict[str, Any], item_id: str) -> Optional[Dict[str, Any]]:
    """The entry of one item in a loaded inventory, or None."""
    return next((e for e in data["inventory"] if e.get("item_id") == item_id), None)


def _write_inventory_rows(character_name: str, *, upsert: Iterable[Dict[str, Any]] = (),
                          delete: Iterable[str] = ()) -> bool:
    """Store the named entries and delete the named item ids in one transaction.

    Every other row of the inventory stays as it is: an entry the caller did
    not mention is never deleted. The caller read the entry it changes under
    ``keyed_lock("character_profile", name)`` and still holds that lock.

    Returns True when the transaction committed, False when the write failed
    (logged, never raised): callers report and signal only a durable write.
    """
    now = utc_now_iso()
    try:
        with transaction() as conn:
            for iid in delete:
                conn.execute(
                    "DELETE FROM inventory_items WHERE character_name=? AND item_id=?",
                    (character_name, iid),
                )
            for entry in upsert:
                # Metadata contains every field except the core columns.
                meta = {k: v for k, v in entry.items()
                        if k not in ("item_id", "quantity", "obtained_at")}
                conn.execute("""
                    INSERT INTO inventory_items
                        (character_name, item_id, quantity, acquired_at, meta)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(character_name, item_id) DO UPDATE SET
                        quantity=excluded.quantity,
                        acquired_at=excluded.acquired_at,
                        meta=excluded.meta
                """, (
                    character_name,
                    entry["item_id"],
                    entry.get("quantity", 1),
                    entry.get("obtained_at", now),
                    json.dumps(meta, ensure_ascii=False),
                ))
    except Exception as e:
        logger.error("_write_inventory_rows DB error for %s: %s", character_name, e)
        return False
    from app.core import sync_topics
    sync_topics.avatars([character_name], "self")
    return True


def _emit_inventory_changed(character_name: str, item_id: str, delta: int) -> None:
    """Signal a durable quantity change once this thread holds no lock any more.

    Called only after ``_write_inventory_rows`` returned True; a zero delta (a stack
    already at ``max_stack``) changed nothing and is not signalled.
    """
    if not delta:
        return
    from app.core.hooks import emit
    from app.core.keyed_lock import _after_locks
    _after_locks(lambda: emit("inventory.changed", character=character_name,
                              item_id=item_id, delta=delta))


def get_carried_item_ids(character_name: str) -> set[str]:
    """Read owned item IDs once, without profile reads or definition enrichment."""
    rows = get_connection().execute(
        "SELECT item_id FROM inventory_items WHERE character_name=? AND quantity>0",
        (character_name,),
    ).fetchall()
    return {row[0] for row in rows}


def get_character_inventory(character_name: str,
                            include_equipped: bool = True) -> Dict[str, Any]:
    """Return the complete inventory enriched with item details.

    Details include name, description, image, outfit slots and prompt_fragment.
    include_equipped=False excludes worn pieces and equipment from the
    standard inventory display.
    """
    data = _load_inventory(character_name)
    inventory = data.get("inventory", [])

    # Equipped set for filters and markers.
    equipped_set = set(get_equipped_item_ids(character_name))

    # Enrich with item details.
    enriched = []
    phantom_ids: List[str] = []
    for entry in inventory:
        iid = entry.get("item_id", "")
        if not include_equipped and iid in equipped_set:
            continue
        item = get_item(iid)
        if not item:
            # The definition was deleted but a phantom inventory entry remains.
            # Hide it from the UI and schedule automatic cleanup.
            phantom_ids.append(iid)
            continue
        if _is_part_item(item):
            # worn through its host, never carried (plan-anhaenger Task 2): a stored entry is hidden, not deleted
            continue
        enriched_entry = {**entry}
        enriched_entry["item_name"] = item.get("name", "?")
        enriched_entry["item_description"] = item.get("description", "")
        enriched_entry["item_category"] = item.get("category", "")
        enriched_entry["item_image"] = item.get("image")
        enriched_entry["item_rarity"] = item.get("rarity", "common")
        enriched_entry["item_consumable"] = bool(item.get("consumable", False))
        enriched_entry["item_transferable"] = bool(item.get("transferable", True))
        enriched_entry["item_prompt_fragment"] = item.get("prompt_fragment", "")
        enriched_entry["item_image_prompt"] = item.get("image_prompt", "")
        enriched_entry["item_incantation"] = item.get("incantation", "")
        enriched_entry["_shared"] = bool(item.get("_shared", False))
        if item.get("outfit_piece"):
            enriched_entry["outfit_piece"] = item["outfit_piece"]
        enriched_entry["equipped"] = (iid in equipped_set)
        enriched.append(enriched_entry)

    # Clean phantom references left when Game Admin deletes definitions
    # without cleaning inventories. This is best effort: a read endpoint
    # must not fail because of a cleanup mutation.
    if phantom_ids:
        try:
            with transaction() as conn:
                for iid in phantom_ids:
                    conn.execute(
                        "DELETE FROM inventory_items WHERE character_name=? AND item_id=?",
                        (character_name, iid))
                logger.info("Phantom-Inventareintraege fuer %s entfernt: %s",
                            character_name, phantom_ids)
        except Exception as e:
            logger.debug("Phantom-Cleanup fehlgeschlagen fuer %s: %s",
                         character_name, e)

    return {
        "inventory": enriched,
        "max_slots": data.get("max_slots", 20),
        "last_updated": data.get("last_updated"),
    }


def add_to_inventory(character_name: str,
    item_id: str,
    quantity: int = 1,
    obtained_from: str = "",
    obtained_method: str = "manual",
    locked: Optional[bool] = None) -> bool:
    """Add an item to a character inventory.

    locked=True prevents removal without admin force; None means unlocked.
    Effects apply only through explicit consume_item, so gifts and admin
    additions remain passive until consumed. The give_item force mode
    consumes the item immediately after adding it.
    """
    item = get_item(item_id)
    if not item:
        return False
    if _is_part_item(item):
        logger.warning("part item %s is worn through its host, not carried", item_id)
        return False
    if _is_hair_item(item):
        logger.warning("hairstyle %s is worn through Figure → Hairstyles, not carried", item_id)
        return False

    obtained_method = _obtain_method(obtained_method)

    # The locked flag is a call override, such as give_item mode=force.
    # Item-level default binding was removed.
    if locked is None:
        locked = False

    delta = _add_units(character_name, item, quantity, obtained_from=obtained_from,
                       obtained_method=obtained_method, locked=locked)
    if delta is None:
        return False
    _emit_inventory_changed(character_name, item_id, delta)

    # Adding an item does not apply effects or conditions; only
    # consume_item does. Forced give_item casts call it explicitly,
    # while gifted or manually added items remain passive until
    # the owner consumes them.

    # Reveal item secrets except for manual admin assignments.
    # Manual assignments are not narrative pickups.
    if obtained_method != "manual":
        _trigger_secret_reveal(item, character_name)

    return True


def _obtain_method(name: str) -> str:
    """A known obtain method; every other name counts as "manual"."""
    return name if name in VALID_OBTAIN_METHODS else "manual"


def _stack_room(item: Dict[str, Any], held: int) -> int:
    """How many units a stack of ``held`` still takes up to ``max_stack``."""
    return max(0, int(item.get("max_stack", 99) or 1) - held)


def _units_that_fit(character_name: str, item: Dict[str, Any], quantity: int) -> Optional[int]:
    """How many of ``quantity`` units the character can still hold of this item:
    a stack takes up to ``max_stack``, an item that does not stack is held
    once. The slots are ``_add_units``' question. None when the inventory could
    not be read. Holds only as long as the caller holds the profile lock."""
    data = _load_inventory_for_write(character_name)
    if data is None:
        return None
    held = _entry_of(data, item["id"])
    if item.get("stackable"):
        return min(quantity, _stack_room(item, held.get("quantity", 1) if held else 0))
    return 0 if held else quantity


def _add_units(character_name: str, item: Dict[str, Any], quantity: int, *,
               obtained_from: str, obtained_method: str,
               locked: bool = False) -> Optional[int]:
    """Store ``quantity`` units of an item, read and write under the profile lock.

    Returns the change of the stored quantity (0 for a stack already at
    ``max_stack``), or None when nothing was stored: the inventory is full, or
    it could not be read or written. The caller signals the change. What does not
    fit is not kept: whoever moves units that exist elsewhere asks
    ``_units_that_fit`` first.
    """
    from app.core.keyed_lock import keyed_lock
    item_id = item["id"]
    with keyed_lock("character_profile", character_name):
        data = _load_inventory_for_write(character_name)
        if data is None:
            return None
        held = _entry_of(data, item_id)
        before = held.get("quantity", 1) if held else 0

        # One row per item id: more of a stackable item joins the stack, and a
        # locked arrival locks it.
        if held and item.get("stackable"):
            held["quantity"] = before + min(quantity, _stack_room(item, before))
            if locked:
                held["locked"] = True
            if not _write_inventory_rows(character_name, upsert=[held]):
                return None
            return held["quantity"] - before

        # Check slot capacity; wardrobe pieces do not count toward the limit.
        if item.get("category") != "outfit_piece":
            max_slots = data.get("max_slots", 20)
            non_piece_count = 0
            for _e in data["inventory"]:
                _it = get_item(_e.get("item_id", ""))
                if _it and _it.get("category") != "outfit_piece":
                    non_piece_count += 1
            if non_piece_count >= max_slots:
                logger.warning("Inventory of %s is full (%d/%d)", character_name, non_piece_count, max_slots)
                return None

        new_entry: Dict[str, Any] = {
            "item_id": item_id,
            "quantity": max(1, quantity),
            "obtained_at": utc_now_iso(),
            "obtained_from": obtained_from,
            "obtained_method": obtained_method,
            "equipped": False,
            "notes": "",
        }
        if locked:
            new_entry["locked"] = True
        # A second entry of a non-stackable item is upserted OVER the stored row,
        # so the stored quantity is replaced, not increased: the delta is
        # measured against what was stored before.
        if not _write_inventory_rows(character_name, upsert=[new_entry]):
            return None
    logger.info("Item %s added to the inventory of %s%s", item_id, character_name,
                " (locked)" if locked else "")
    return new_entry["quantity"] - before


def _take_units(character_name: str, item_id: str, quantity: int, *,
                force: bool = False) -> Optional[tuple[Dict[str, Any], int]]:
    """Take up to ``quantity`` units out, read and write under the profile lock.

    Returns ``(the entry as it was before, units taken)``, or None when nothing
    was taken: no such entry, a locked one without ``force``, or a failed read
    or write. Whoever gets a result owns those units: of two parallel calls for
    one unit exactly one does. The caller signals the change.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        data = _load_inventory_for_write(character_name)
        entry = _entry_of(data, item_id) if data else None
        if entry is None:
            return None
        if entry.get("locked") and not force:
            logger.info("Item %s is locked on %s, it is not removed", item_id, character_name)
            return None
        before = entry.get("quantity", 1)
        left = before - quantity
        if left > 0:
            stored = _write_inventory_rows(character_name, upsert=[{**entry, "quantity": left}])
        else:
            stored = _write_inventory_rows(character_name, delete=[item_id])
        if not stored:
            return None
    logger.info("Item %s removed from the inventory of %s", item_id, character_name)
    return entry, max(0, min(before, quantity))


def _put_back(character_name: str, entry: Dict[str, Any], units: int) -> None:
    """Give units back that ``_take_units`` took and nobody could receive.

    ``entry`` is the one ``_take_units`` returned: its fields (stamp, source,
    notes) come back too. What arrived on the stack since then stays."""
    from app.core.keyed_lock import keyed_lock
    item_id = entry["item_id"]
    with keyed_lock("character_profile", character_name):
        data = _load_inventory_for_write(character_name)
        stored = False
        if data is not None:
            now = _entry_of(data, item_id)
            back = {**(now or entry), "quantity": (now.get("quantity", 1) if now else 0) + units}
            stored = _write_inventory_rows(character_name, upsert=[back])
    if not stored:
        logger.error("Item %s (%d) could not be put back to %s", item_id, units, character_name)


def give_item(from_character: str,
              to_character: str,
              item_id: str,
              mode: str = "gift",
              consume_source: bool = False) -> bool:
    """Give an item to a target, optionally applying it immediately as magic.

    mode="gift" leaves the item in the recipient inventory until consumed.
    mode="force" consumes it immediately, applying effects and conditions
    without leaving an item behind. No lock is needed.
    consume_source=True deducts one item when from_character owns it.
    """
    if not item_id or not to_character:
        return False

    if consume_source and from_character:
        try:
            remove_from_inventory(from_character, item_id, quantity=1, force=True)
        except TypeError:
            # Fallback when the force parameter is unavailable.
            remove_from_inventory(from_character, item_id, quantity=1)

    is_force = mode == "force"
    ok = add_to_inventory(
        character_name=to_character,
        item_id=item_id,
        quantity=1,
        obtained_from=from_character or "",
        obtained_method="given",
    )
    if not ok:
        return False

    if is_force:
        # Consume immediately for the recipient, applying effects and conditions
        # and removing the item. This activates the magic immediately
        # without leaving a stray inventory entry.
        try:
            consume_item(to_character, item_id)
        except Exception as e:
            logger.error("Force-Cast consume failed for %s/%s: %s",
                         to_character, item_id, e)
            return False
    return True


def remove_from_inventory(character_name: str,
    item_id: str,
    quantity: int = 1,
    force: bool = False) -> bool:
    """Remove an item from a character inventory.

    force=True also removes locked items, for TTL cleanup or story overrides.
    By default the owner cannot discard locked items.
    """
    taken = _take_units(character_name, item_id, quantity, force=force)
    if taken is None:
        return False
    _emit_inventory_changed(character_name, item_id, -taken[1])
    return True


def update_inventory_entry(character_name: str,
    item_id: str,
    updates: Dict[str, Any]) -> bool:
    """Update an inventory entry, including equipped state and notes.

    False when the entry is missing or the write failed. An applied
    ``quantity`` signals ``inventory.changed`` with the difference.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        data = _load_inventory_for_write(character_name)
        entry = _entry_of(data, item_id) if data else None
        if entry is None:
            return False
        before = entry.get("quantity", 1)
        for key in ("equipped", "notes", "quantity"):
            if key in updates:
                entry[key] = updates[key]
        if not _write_inventory_rows(character_name, upsert=[entry]):
            return False
    if "quantity" in updates:
        try:
            delta = int(entry["quantity"]) - int(before)
        except (TypeError, ValueError):
            delta = 0
        _emit_inventory_changed(character_name, item_id, delta)
    return True


def find_inventory_piece_by_name_slot(character_name: str,
    name: str,
    slot: str,
    prompt_fragment: str = "") -> Optional[str]:
    """Find an outfit piece with a matching slot in the inventory.

    Try an exact name, then a supplied prompt fragment as a substring in
    either direction. Comparisons are trimmed and case-insensitive; short
    fragments are rejected to avoid unrelated matches. Fragment matching
    tolerates LLM naming drift for equivalent image descriptions.
    The requested slot must occur in outfit_piece.slots, including mirrored
    slots. Return the first matching item ID or None.
    """
    if not name or not slot:
        return None
    target_name = name.strip().lower()
    target_frag = (prompt_fragment or "").strip().lower()
    data = _load_inventory(character_name)

    # Pass 1: exact name match, fast and without false positives.
    for entry in data.get("inventory", []) or []:
        iid = entry.get("item_id", "")
        if not iid:
            continue
        item = get_item(iid)
        if not item or item.get("category") != "outfit_piece":
            continue
        if slot not in _piece_slots(item):
            continue
        if (item.get("name") or "").strip().lower() == target_name:
            return iid

    # Pass 2: prompt-fragment substring match when a fragment is supplied.
    # Reject short fragments that would match too many items.
    if target_frag and len(target_frag) >= 12:
        for entry in data.get("inventory", []) or []:
            iid = entry.get("item_id", "")
            if not iid:
                continue
            item = get_item(iid)
            if not item or item.get("category") != "outfit_piece":
                continue
            if slot not in _piece_slots(item):
                continue
            stored = (item.get("prompt_fragment") or "").strip().lower()
            if not stored or len(stored) < 12:
                continue
            if target_frag in stored or stored in target_frag:
                logger.info("Inventory-Dedupe via prompt_fragment: %s reuse %s "
                            "(neu='%s' / alt='%s')",
                            name, iid, target_frag[:60], stored[:60])
                return iid
    return None


def get_item_quantity(character_name: str, item_id: str, *, strict: bool = False) -> int:
    """How many of an item the character holds; 0 when it holds none.

    One indexed query, no item enrichment. A read failure answers 0, or
    propagates with ``strict=True``.
    """
    try:
        row = get_connection().execute(
            "SELECT quantity FROM inventory_items WHERE character_name=? AND item_id=?",
            (character_name, item_id),
        ).fetchone()
    except Exception as e:
        if strict:
            raise
        logger.warning("get_item_quantity DB error for %s/%s: %s",
                       character_name, item_id, e)
        return 0
    if row is None or row[0] is None:
        return 0
    return max(0, int(row[0]))


def has_item(character_name: str, item_id: str, *, strict: bool = False) -> bool:
    """Check whether a character owns an item."""
    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT 1 FROM inventory_items WHERE character_name=? AND item_id=? LIMIT 1",
            (character_name, item_id),
        ).fetchone()
        if row is not None:
            return True
        if strict:
            return False
        # Fallback: JSON
    except Exception:
        if strict:
            raise
        swallowed(logger, "inventory.has_item")
    data = _load_inventory(character_name)
    return any(e.get("item_id") == item_id for e in data.get("inventory", []))


# --- Item behavior: consumption, transfer, secret reveals ---

# Gift rarity maps to relationship strength_delta.
GIFT_RELATIONSHIP_BOOST = {
    "generic": 1,
    "common": 5,
    "rare": 10,
    "unique": 20,
}


def _trigger_secret_reveal(item: Dict[str, Any], knower: str) -> None:
    """Mark a secret as known when the item reveals it."""
    reveals = item.get("reveals_secret") or {}
    if not isinstance(reveals, dict):
        return
    owner = (reveals.get("owner") or "").strip()
    secret_id = (reveals.get("secret_id") or "").strip()
    if not owner or not secret_id:
        return
    if owner == knower:
        return  # Characters cannot discover their own secrets.
    try:
        from app.models.secrets import add_known_by
        add_known_by(owner, secret_id, knower, discovered=True)
        logger.info("Item %s enthuellt Geheimnis %s/%s an %s",
                    item.get("id"), owner, secret_id, knower)
    except Exception as e:
        logger.warning("Secret-Reveal-Trigger fehlgeschlagen: %s", e)


def apply_item_effects(character_name: str, item_id: str, giver: str = "") -> Dict[str, Any]:
    """Apply item effects and apply_condition without changing inventory.

    Called after consume_item decrements quantity, and directly for self-casts
    to avoid the give_item path conflicting with UNIQUE(character_name, item_id).
    Return {"success": bool, "changes": dict, "condition_applied": str|None}.
    """
    item = get_item(item_id)
    if not item:
        return {"success": False, "changes": {}, "condition_applied": None}
    from app.core.effect_application import apply_character_effects, legacy_effects
    effects = item.get("effects") or {}
    if not isinstance(effects, dict) or not effects:
        return {"success": True, "changes": {}, "condition_applied": None}
    source = f"item:{item.get('name', item_id)}"
    result = apply_character_effects(
        character_name, legacy_effects(effects, source=source, include_condition=True, giver=giver),
        game_time(), source=source)
    condition = result["results"].get("condition") or {}
    return {"success": True, "changes": result["changes"],
            "condition_applied": condition.get("condition_id") if condition.get("applied") else None}


def consume_item(character_name: str, item_id: str) -> Dict[str, Any]:
    """Consume one item, remove an empty entry and apply optional activity-format effects.

    Return {"success": bool, "changes": dict, "condition_applied": str|None}.
    """
    item = get_item(item_id)
    if not item:
        return {"success": False, "changes": {}, "condition_applied": None}
    # Remember obtained_from before removal deletes the inventory entry
    # so the condition records who supplied the item.
    giver = ""
    try:
        for _e in (_load_inventory(character_name).get("inventory") or []):
            if _e.get("item_id") == item_id:
                giver = (_e.get("obtained_from") or "").strip()
                break
    except Exception:
        pass
    success = remove_from_inventory(character_name, item_id, quantity=1)
    if not success:
        return {"success": False, "changes": {}, "condition_applied": None}

    logger.info("%s hat Item '%s' verbraucht%s", character_name, item.get("name", item_id),
                f" (von {giver})" if giver else "")
    return apply_item_effects(character_name, item_id, giver=giver)


def transfer_item(from_character: str,
    to_character: str,
    item_id: str) -> bool:
    """Hand one unit over as a character does it: ``move_item`` for an item that
    may be given away and is not locked."""
    return _hand_over(from_character, to_character, item_id) == ""


def _hand_over(from_character: str, to_character: str, item_id: str) -> str:
    """``transfer_item`` with the answer of ``move_item``."""
    item = get_item(item_id)
    if not item:
        return "not_taken"
    if not item.get("transferable", True):
        logger.info("Item %s cannot be given away", item_id)
        return "not_taken"
    return move_item(from_character, to_character, item_id)


def move_item(from_character: str,
    to_character: str,
    item_id: str,
    quantity: int = 1,
    *,
    force: bool = False,
    obtained_from: Optional[str] = None,
    obtained_method: str = "manual",
    locked: bool = False) -> str:
    """``move_units`` without the count: "" when everything moved, "partial" when
    the receiver had no room for all of it, "not_taken" or "not_received"."""
    return move_units(from_character, to_character, item_id, quantity, force=force,
                      obtained_from=obtained_from, obtained_method=obtained_method,
                      locked=locked)[0]


def move_units(from_character: str,
    to_character: str,
    item_id: str,
    quantity: int = 1,
    *,
    force: bool = False,
    obtained_from: Optional[str] = None,
    obtained_method: str = "manual",
    locked: bool = False) -> tuple[str, int]:
    """Move up to ``quantity`` units from one inventory into another.

    Returns ``(answer, units that moved)``. The answer is "" when all the sender
    holds of ``quantity`` moved, "partial" when only some fit at the receiver
    (a stack up to its ``max_stack``), "not_taken" when the sender could not give
    them (not held, locked without ``force``, failed write), "not_received" when
    the receiver could not take any (no room in the stack, an item that does not
    stack is held already, inventory full). What does not fit never leaves the
    sender; the units that do leave the sender first, and only what really left
    arrives; on "not_received" and on an exception the sender has them back.
    ``obtained_from`` defaults to the sender; ``locked`` locks the entry at the
    receiver.

    Both profile locks are held in sorted-name order, so a caller must not hold
    the lock of the later name alone.
    """
    if from_character == to_character:
        return "not_taken", 0
    item = get_item(item_id)
    if not item:
        return "not_taken", 0
    if _is_part_item(item) or _is_hair_item(item):
        logger.warning("item %s is worn through its host or a hairstyle, not handed over", item_id)
        return "not_received", 0
    obtained_method = _obtain_method(obtained_method)
    from app.core.interaction_engine import pair_profile_locks
    with pair_profile_locks(from_character, to_character):
        data = _load_inventory_for_write(from_character)
        held = _entry_of(data, item_id) if data else None
        if held is None or (held.get("locked") and not force):
            return "not_taken", 0
        wanted = min(quantity, held.get("quantity", 1))
        if wanted < 1:
            return "not_taken", 0
        fits = _units_that_fit(to_character, item, wanted)
        if not fits:
            logger.info("%s cannot carry more of %s, %s keeps it", to_character, item_id, from_character)
            return "not_received", 0
        taken = _take_units(from_character, item_id, fits, force=force)
        if taken is None:
            return "not_taken", 0
        entry, units = taken
        delta: Optional[int] = None
        try:
            delta = _add_units(to_character, item, units,
                               obtained_from=from_character if obtained_from is None else obtained_from,
                               obtained_method=obtained_method, locked=locked)
        finally:
            if delta is None:
                _put_back(from_character, entry, units)
        if delta is None:
            return "not_received", 0
        _emit_inventory_changed(from_character, item_id, -units)
        _emit_inventory_changed(to_character, item_id, delta)
    if obtained_method != "manual":
        _trigger_secret_reveal(item, to_character)
    return ("" if units == wanted else "partial"), units


def gift_item(from_character: str,
    to_character: str,
    item_id: str) -> Dict[str, Any]:
    """Give an item with a relationship boost, memory and optional secret reveal.

    Return {success, boost, item_name, error?}.
    """
    from app.core.i18n import t
    from app.models.character import get_character_language
    lang = get_character_language(from_character)
    item = get_item(item_id)
    if not item:
        return {"success": False, "error": t("This item no longer exists", lang)}

    failed = _hand_over(from_character, to_character, item_id)
    if failed == "not_received":
        return {"success": False, "error": t("{receiver} cannot carry this any more — you keep it.", lang).format(
            receiver=to_character)}
    if failed:
        return {"success": False, "error": t(
            "The item could not be handed over: it is missing or it cannot be given away", lang)}

    rarity = (item.get("rarity") or "common").lower()
    boost = GIFT_RELATIONSHIP_BOOST.get(rarity, 2)

    # Relationship boost.
    try:
        from app.models.relationship import record_interaction
        record_interaction(from_character, to_character,
            interaction_type="gift",
            summary=t("{giver} gives {receiver} '{item}' as a gift", lang).format(
                giver=from_character, receiver=to_character, item=item.get("name", item_id)),
            sentiment_delta_a=0.05,
            sentiment_delta_b=0.15,
            strength_delta=boost)
    except Exception as e:
        logger.warning("Gift-Beziehungs-Update fehlgeschlagen: %s", e)

    # Store a memory for the recipient.
    try:
        from app.models.memory import add_memory
        add_memory(to_character,
            t("{giver} gave me '{item}' as a gift.", get_character_language(to_character)).format(
                giver=from_character, item=item.get("name", item_id)),
            category="relationship",
            related_characters=[from_character])
    except Exception as e:
        logger.debug("Memory-Eintrag fuer Geschenk fehlgeschlagen: %s", e)

    try:
        from app.core.stat_rewards import apply_reward
        apply_reward(to_character, "gift_received")
    except Exception as e:
        logger.warning("Gift reward for %s failed: %s", to_character, e)

    # Reveal recipient secrets for evidence items.
    _trigger_secret_reveal(item, to_character)

    return {
        "success": True,
        "boost": boost,
        "item_name": item.get("name", item_id),
        "rarity": rarity,
    }


def pick_up_item(character_name: str,
    location_id: str,
    room_id: str,
    item_id: str,
    quantity: int = 1,
    unit: Optional[int] = None) -> Dict[str, Any]:
    """The character picks an item up out of a room — room -> inventory.

    ``unit`` names the piece of a stack the character reached for (an index
    into ``item_placement.entry_anchors``); that one leaves the room first.

    Writes a memory entry. The counterpart of :func:`drop_item`.

    THE ROOM SIDE IS THE CLAIM. Check and removal happen together under
    ``world_write_lock`` (an RLock, so the nested
    :func:`remove_item_from_room` re-enters it), and only then does the item
    enter the inventory. That order is what makes two characters reaching for
    the same last piece safe: the world lock hands the row to exactly one of
    them, the loser sees an empty room. The old order (add first, remove
    afterwards, removal result ignored) let both pass the check and both add —
    one item in the room became two in two inventories.

    LOCK ORDER: ``world_write_lock`` before ``keyed_lock("character_profile",
    …)`` — the places lock before the profile, the same direction the rest of
    the code base takes them (CLAUDE.md, "Data layer"). They are taken one
    after the other here, never nested, so an inventory write never holds the
    world lock.

    A hidden room item is pickable only when visible to this character,
    using the same discovery rule as room listings and prompts.

    What the character cannot carry any more (a full stack) stays lying there.

    Returns: {success: bool, error?: str, item_name: str, quantity: int, left: int}
    (``quantity`` picked up, ``left`` of the wanted units left lying)
    """
    from app.core.i18n import t
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_language
    from app.models.world import world_write_lock

    lang = get_character_language(character_name)
    item = get_item(item_id)
    if not item:
        return {"success": False, "error": t("This item no longer exists", lang)}
    try:
        quantity = max(1, int(quantity or 1))
    except (TypeError, ValueError):
        return {"success": False, "error": t("Invalid quantity", lang)}

    # Discover before the claim lock: notification delivery can take other
    # locks. The claim below rechecks the remembered find against fresh room
    # data so removing/replacing a placement cannot grant stale visibility.
    in_room = next((ri for ri in get_room_items(location_id, room_id)
                    if ri.get("item_id") == item_id), None)
    if not in_room:
        return {"success": False, "error": t("That is not lying in this room", lang)}
    if not placement_visible_to(character_name, location_id, room_id, in_room):
        return {"success": False, "error": t("You cannot see that here", lang)}

    # Only what fits is claimed; the inventory side below checks it again.
    wanted, fits = quantity, _units_that_fit(character_name, item, quantity)

    # --- Room side: check and claim in ONE critical section ---------------
    with world_write_lock:
        room_items = get_room_items(location_id, room_id)
        in_room = next((ri for ri in room_items if ri.get("item_id") == item_id), None)
        if not in_room:
            return {"success": False, "error": t("That is not lying in this room", lang)}
        if in_room.get("hidden") and character_name not in discovered_by(location_id, room_id, item_id):
            return {"success": False, "error": t("You cannot see that here", lang)}
        if item.get("portable") is False:
            return {"success": False, "error": t("That cannot be taken", lang)}
        if int(in_room.get("quantity", 1) or 1) < quantity:
            return {"success": False, "error": t("There are not that many lying here", lang)}
        if fits == 0:
            return {"success": False, "error": t("You cannot carry any more of this", lang)}
        quantity = quantity if fits is None else fits
        # Remember the placement so a failed hand-over can put it back exactly
        # as it lay (a note or a discovery difficulty must not be lost).
        was_hidden = bool(in_room.get("hidden"))
        was_difficulty = int(in_room.get("discovery_difficulty", 0) or 0)
        was_note = str(in_room.get("note", "") or "")
        play_units = take_units(dict(in_room), quantity)
        discoveries = [tuple(row) for row in get_connection().execute(
            "SELECT location_id, room_id, item_id, character_name, game_ts "
            "FROM item_discoveries WHERE location_id=? AND room_id=? AND item_id=?",
            (location_id, room_id, item_id)).fetchall()]
        from app.core.item_placement import entry_anchors
        spots = entry_anchors(in_room)
        if unit is not None and 0 <= unit < len(spots):
            taken_spot: Optional[Dict[str, Any]] = dict(spots[unit])
        else:
            unit = None
            taken_spot = dict(spots[-1]) if spots else None
        if not remove_item_from_room(location_id, room_id, item_id, quantity=quantity, unit=unit):
            return {"success": False, "error": t("That is not lying in this room", lang)}

    # --- Inventory side: serialized per character -------------------------
    # The same key the equip/unequip paths take, so a pickup cannot interleave
    # with a wardrobe change of the same character.
    with keyed_lock("character_profile", character_name):
        added = (_units_that_fit(character_name, item, quantity) == quantity
                 and add_to_inventory(character_name, item_id, quantity=quantity,
                                      obtained_from=f"{location_id}/{room_id}",
                                      obtained_method="found"))
    if not added:
        # Hand-over failed (inventory full) — put the claim back. Until this
        # line the item is out of the world; nobody else can take it, because
        # the claim already removed it from the room.
        with world_write_lock:
            restored = add_item_to_room(location_id, room_id, item_id, quantity=quantity,
                                        hidden=was_hidden, discovery_difficulty=was_difficulty,
                                        note=was_note,
                                        anchor=taken_spot if item.get("world_placeable") else None,
                                        play_quantity=play_units)
            # A refused hand-over did not move the item: retain every viewer's
            # remembered find and its original game stamp.
            if restored and discoveries:
                with transaction() as conn:
                    conn.executemany(
                        "INSERT OR IGNORE INTO item_discoveries "
                        "(location_id, room_id, item_id, character_name, game_ts) "
                        "VALUES (?, ?, ?, ?, ?)", discoveries)
        return {"success": False, "error": t("Your hands are full", lang)}

    item_name = item.get("name", item_id)

    try:
        from app.models.memory import add_memory
        add_memory(character_name,
            t("I picked up '{item}'.", lang).format(item=item_name),
            tags=["item", "event"])
    except Exception as e:
        logger.debug("pickup memory failed: %s", e)

    logger.info("%s picked '%s' up in %s/%s", character_name, item_name, location_id, room_id)
    return {"success": True, "item_name": item_name, "quantity": quantity, "left": wanted - quantity}


def drop_item(character_name: str,
    location_id: str,
    room_id: str,
    item_id: str,
    quantity: int = 1) -> Dict[str, Any]:
    """The character puts an item from the inventory down in a room.

    Writes a memory + diary entry. An equipped piece comes off first — that
    take-off is logged with source "dropped", so the history says WHY it is
    no longer worn.

    Returns: {success: bool, error?: str, item_name: str}
    """
    from app.core.i18n import t
    from app.models.character import get_character_language
    lang = get_character_language(character_name)
    item = get_item(item_id)
    if not item:
        return {"success": False, "error": t("This item no longer exists", lang)}

    # Read dropper position before taking world_write_lock (inside add_item_to_room).
    drop_anchor: Optional[Dict[str, Any]] = None
    if item.get("world_placeable"):
        from app.core.item_placement import room_geometry
        from app.core.world_geometry import point_in_polygon, world_to_local
        from app.models.character import get_avatar_sync_snapshot
        from app.models.world import get_location_by_id

        snap = get_avatar_sync_snapshot(character_name)
        pos = snap.get("pos") if isinstance(snap, dict) else None
        if isinstance(pos, dict) and pos.get("x") is not None and pos.get("z") is not None:
            loc = get_location_by_id(location_id)
            if (isinstance(loc, dict)
                    and loc.get("pos_x") is not None
                    and loc.get("pos_z") is not None):
                lx, lz = world_to_local(
                    float(pos["x"]),
                    float(pos["z"]),
                    float(loc["pos_x"]),
                    float(loc["pos_z"]),
                    float(loc.get("yaw_deg") or 0.0),
                )
                geo = room_geometry(loc, room_id)
                if geo is not None and point_in_polygon(lx, lz, geo["outline"]):
                    rx = round(lx, 4)
                    rz = round(lz, 4)
                    ryaw = round(float(snap.get("yaw") or 0.0), 1)
                    drop_anchor = {
                        "at": [0.0 if rx == 0 else rx, 0.0 if rz == 0 else rz],
                        "y": 0.0,
                        "yaw": 0.0 if ryaw == 0 else ryaw,
                        "on": "",
                    }

    # The inventory side is the claim: what left it, and only that, is laid
    # down. The profile lock ends before the room is written (LOCK ORDER:
    # ``world_write_lock`` before ``character_profile``).
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", character_name):
        data = _load_inventory_for_write(character_name)
        if data is None:
            return {"success": False, "error": t("The item could not be taken out of the inventory", lang)}
        held = _entry_of(data, item_id)
        if held is None:
            return {"success": False, "error": t("This item is not in the inventory", lang)}
        if held.get("locked"):
            return {"success": False, "error": t("That cannot be put down", lang)}

        # Take the piece off first if currently worn.
        if item.get("category") == "outfit_piece":
            equipped = get_equipped_pieces(character_name)
            for slot, eid in (equipped or {}).items():
                if eid == item_id:
                    unequip_piece(character_name, slot=slot, source="dropped")
                    break
        else:
            eqi = get_equipped_items(character_name) or []
            if item_id in eqi:
                unequip_item(character_name, item_id, source="dropped")

        taken = _take_units(character_name, item_id, quantity)
    if taken is None:
        return {"success": False, "error": t("The item could not be taken out of the inventory", lang)}
    entry, units = taken

    # Place in the room.
    laid_down = False
    try:
        laid_down = add_item_to_room(location_id, room_id, item_id, quantity=units, anchor=drop_anchor)
    finally:
        if not laid_down:
            _put_back(character_name, entry, units)
    if not laid_down:
        return {"success": False, "error": t("The item could not be put down here", lang)}
    _emit_inventory_changed(character_name, item_id, -units)

    item_name = item.get("name", item_id)

    try:
        from app.models.memory import add_memory
        add_memory(character_name,
            t("I put down '{item}'.", lang).format(item=item_name),
            tags=["item", "event"])
    except Exception as e:
        logger.debug("Drop-Memory fehlgeschlagen: %s", e)

    logger.info("%s hat '%s' in %s/%s abgelegt", character_name, item_name, location_id, room_id)
    return {"success": True, "item_name": item_name}


# ============================================================
# 4. EQUIPPED STATE (outfit pieces and other equipment)
# ============================================================

def _get_equipped(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return default (equipped_pieces dict, equipped_items list)."""
    return {
        "equipped_pieces": dict(profile.get("equipped_pieces") or {}),
        "equipped_items": list(profile.get("equipped_items") or []),
    }


def get_equipped_pieces(character_name: str) -> Dict[str, str]:
    """Map worn outfit piece slots to item IDs."""
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name)
    return dict(profile.get("equipped_pieces") or {})


def get_equipped_items(character_name: str) -> List[str]:
    """List equipped non-piece items such as tools and glasses."""
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name)
    return list(profile.get("equipped_items") or [])


def get_equipped_item_ids(character_name: str) -> List[str]:
    """Return all equipped IDs, combining outfit pieces and other equipment.

    The inventory filter uses this list to hide equipped items.
    """
    pieces = get_equipped_pieces(character_name)
    items = get_equipped_items(character_name)
    out = list(pieces.values()) + list(items)
    # Dedupe stable
    seen, dedup = set(), []
    for i in out:
        if i and i not in seen:
            seen.add(i)
            dedup.append(i)
    return dedup


def _record_outfit_history(character_name: str, action: str,
                            item_ids: List[str], slots: List[str],
                            source: str,
                            displaced: Optional[List[str]] = None,
                            stored: bool = True) -> None:
    """Write one worn-state change into ``state_history`` (type ``outfit``).

    Until now only location/room/effects/sleep were logged, so "when and why
    did this character take that off" was not reconstructable (finding E of
    plan-npc-clothing-behavior.md). One entry per mutation call — not per
    slot — keeps the diary readable; the metadata carries who did it
    (``source``: skill / compliance / wardrobe / avatar / …), the
    affected slots and the item ids.

    ``displaced`` names what an equip pushed out of the slot. Without it the
    log answers "she put the dress on" but not "so why is she not wearing the
    blouse any more" — which is half of finding E.

    Only REAL changes belong here: the callers diff before/after, so a
    no-op re-apply of the same outfit writes nothing.
    """
    ids = [i for i in (item_ids or []) if i]
    if not ids:
        return
    try:
        from app.models.character import record_state_change
        names = [((get_item(i) or {}).get("name") or i) for i in ids]
        meta: Dict[str, Any] = {
            "action": action,
            "source": source or "unknown",
            "item_ids": ids[:6],
        }
        if slots:
            meta["slots"] = sorted({s for s in slots if s})
        gone = [i for i in (displaced or []) if i]
        if gone:
            meta["displaced"] = [((get_item(i) or {}).get("name") or i)
                                 for i in gone[:6]]
        record_state_change(character_name, "outfit", ", ".join(names[:6]), meta)
    except Exception as e:
        logger.debug("outfit history [%s/%s] failed: %s", character_name, action, e)


#: The ``source`` of an outfit change somebody made by hand (wardrobe, HUD, an outfit set, World Dev); every other one
#: is automatic — a rule, the character itself, a quest — and its Build waits longer
#: (``model_refs.AUTOMATIC_BUILD_WAIT_S``).
MANUAL_OUTFIT_SOURCES = frozenset({"wardrobe_ui", "ui_wardrobe", "outfit_preset", "play_outfit", "avatar", "piece_state",
                                   "world_dev"})


def _notify_outfit_changed(character_name: str, source: str, *,
                            action: str = "", item_ids: Optional[List[str]] = None,
                            slots: Optional[List[str]] = None,
                            displaced: Optional[List[str]] = None,
                            stored: bool = True) -> None:
    """Single funnel for "worn state changed": state-history entry + SSE
    outfit event + debounced figure Build or T-pose reference render
    (app/core/model_refs.py). All five worn-state mutations below go through
    here.

    ``source`` is the caller context (skill / compliance / wardrobe / …) and
    falls back to the mutation name; ``action`` + ``item_ids`` + ``slots``
    describe WHAT changed and only feed the history entry. ``source`` also
    decides how long the Build waits (``MANUAL_OUTFIT_SOURCES``).
    """
    from app.core import sync_topics
    if stored:
        sync_topics.changed_at(character_name, topics=("presence", "self"))
    if action:
        _record_outfit_history(character_name, action, item_ids or [],
                                slots or [], source, displaced)
    try:
        from app.core.outfit_events import publish as _publish_outfit
        _publish_outfit(character_name, source)
    except Exception as _pe:
        logger.debug("%s outfit-event publish failed: %s", source, _pe)
    try:
        from app.core.model_refs import schedule_outfit_render
        schedule_outfit_render(character_name, automatic=source not in MANUAL_OUTFIT_SOURCES)
    except Exception as _re:
        logger.debug("%s model-ref schedule failed: %s", source, _re)
    if stored:
        # Showing more than before is something the others in the room see
        # (app/core/visible_events.py) — after every held lock, never under
        # the caller's profile lock.
        try:
            from app.core.keyed_lock import _after_locks
            from app.core.visible_events import on_outfit_changed
            _after_locks(lambda: on_outfit_changed(character_name))
        except Exception as _ve:
            logger.debug("%s visible-event check failed: %s", source, _ve)


def equip_piece(character_name: str, item_id: str,
                source: str = "") -> Dict[str, Any]:
    """Put on an outfit piece. Occupies every slot from item.outfit_piece.slots
    symmetrically and displaces whatever currently sits in one of those slots.

    ``source`` is the caller context (skill / compliance / wardrobe / avatar /
    …) and ends up in the state-history entry — that is what makes "who put
    this on, and when" answerable afterwards.

    Returns: {"status": "ok", "slots": [...], "displaced": [old_item_ids,...]} or
             {"status": "error", "reason": "..."}
    """
    from app.models.character import get_character_profile, save_character_profile

    item = get_item(item_id)
    if _is_part_item(item):
        logger.warning("part item %s is worn through its host, not put on", item_id)
        return {"status": "error", "reason": "part_item"}
    if not has_item(character_name, item_id):
        return {"status": "error", "reason": "item_not_in_inventory"}
    if not item:
        return {"status": "error", "reason": "item_not_found"}
    if item.get("category") != "outfit_piece":
        return {"status": "error", "reason": "not_outfit_piece"}
    piece_def = item.get("outfit_piece") or {}
    slots = _clean_piece_slots(piece_def.get("slots"))
    if not slots:
        return {"status": "error", "reason": "invalid_slot"}

    # Species topology (body-slot packages): a character can only wear
    # pieces whose slots exist for their species — a cat has no 'top'.
    # Fail-open: topology resolution must never block dressing.
    try:
        from app.core.body_slots import piece_slots_for_character
        allowed = set(piece_slots_for_character(character_name))
        invalid = [s for s in slots if s not in allowed]
        if invalid:
            return {"status": "error",
                    "reason": "slot_not_available_for_species",
                    "slots": invalid}
    except Exception:
        pass

    profile = get_character_profile(character_name)
    state = _get_equipped(profile)
    eq = state["equipped_pieces"]

    # Collect displaced pieces: any other item occupying one of the
    # target slots is removed completely, including every mirrored
    # slot occupied by that item.
    displaced: List[str] = []
    for s in slots:
        occ = eq.get(s, "")
        if occ and occ != item_id and occ not in displaced:
            displaced.append(occ)

    for displaced_id in displaced:
        for s in list(eq.keys()):
            if eq.get(s) == displaced_id:
                eq.pop(s, None)

    # Clear stale mirrors caused by schema drift before setting
    # all current slots afresh.
    for s in list(eq.keys()):
        if eq.get(s) == item_id and s not in slots:
            eq.pop(s, None)
    for s in slots:
        eq[s] = item_id
    profile["equipped_pieces"] = eq
    # A newly worn piece is closed (plan 2026-11-12-unified-worn-pieces D-A2):
    # its stored open state goes in the same profile write. A saved set applies
    # its own state after its pieces (``outfit_options.apply_saved_options``).
    from app.core.outfit_options import drop_piece_state
    drop_piece_state(profile, item_id)

    # Dead key from the abolished per-slot colour override: drop it here so an
    # old profile blob cleans itself up on its next outfit change.
    profile.pop("equipped_pieces_meta", None)
    stored = save_character_profile(character_name, profile)
    logger.info("equip_piece [%s]: slots=%s item=%s%s",
                character_name, slots, item_id,
                f" (displaced {displaced})" if displaced else "")
    _notify_outfit_changed(character_name, source or "equip_piece",
                           action="equip", item_ids=[item_id], slots=slots,
                           displaced=displaced, stored=stored)
    return {"status": "ok", "slots": slots, "displaced": displaced}


def unequip_piece(character_name: str,
                   slot: str = "", item_id: str = "",
                   source: str = "") -> Dict[str, Any]:
    """Take off a piece — addressed either by slot or by item_id.

    Multi-slot pieces come off completely: every slot the item sits in is
    cleared. The piece stays in the inventory, it is just no longer equipped.
    ``source`` is the caller context for the state-history entry.
    """
    from app.models.character import get_character_profile, save_character_profile
    profile = get_character_profile(character_name)
    state = _get_equipped(profile)
    eq = state["equipped_pieces"]

    target_slot = ""
    if slot and slot in eq:
        target_slot = slot
    elif item_id:
        for s, iid in eq.items():
            if iid == item_id:
                target_slot = s
                break
    if not target_slot:
        return {"status": "error", "reason": "not_equipped"}

    removed = eq[target_slot]
    cleared_slots = [s for s, iid in list(eq.items()) if iid == removed]
    for s in cleared_slots:
        eq.pop(s, None)
    profile["equipped_pieces"] = eq
    # Dead key from the abolished per-slot colour override: drop it here so an
    # old profile blob cleans itself up on its next outfit change.
    profile.pop("equipped_pieces_meta", None)
    stored = save_character_profile(character_name, profile)
    logger.info("unequip_piece [%s]: item=%s slots=%s",
                character_name, removed, cleared_slots)
    _notify_outfit_changed(character_name, source or "unequip_piece",
                           action="unequip", item_ids=[removed],
                           slots=cleared_slots, stored=stored)
    return {"status": "ok", "slot": target_slot, "item_id": removed,
            "cleared_slots": cleared_slots}


def equip_item(character_name: str, item_id: str,
               source: str = "") -> Dict[str, Any]:
    """Equip a non-piece item (hammer, glasses, …). The item has to be in the
    inventory. Outfit pieces go through equip_piece, not here.
    """
    from app.models.character import get_character_profile, save_character_profile
    if not has_item(character_name, item_id):
        return {"status": "error", "reason": "item_not_in_inventory"}
    item = get_item(item_id)
    if not item:
        return {"status": "error", "reason": "item_not_found"}
    if item.get("category") == "outfit_piece":
        return {"status": "error", "reason": "use_equip_piece_for_outfit_piece"}
    if item.get("category") == "garment":
        return {"status": "error", "reason": "use_equip_mesh_piece_for_garment"}

    profile = get_character_profile(character_name)
    state = _get_equipped(profile)
    items = state["equipped_items"]
    if item_id in items:
        return {"status": "ok", "already_equipped": True}
    items.append(item_id)
    profile["equipped_items"] = items
    stored = save_character_profile(character_name, profile)
    logger.info("equip_item [%s]: %s", character_name, item_id)
    _notify_outfit_changed(character_name, source or "equip_item",
                           action="equip", item_ids=[item_id], stored=stored)
    return {"status": "ok"}


def unequip_item(character_name: str, item_id: str,
                 source: str = "") -> Dict[str, Any]:
    """Take a non-piece item off the equipment. It stays in the inventory."""
    from app.models.character import get_character_profile, save_character_profile
    profile = get_character_profile(character_name)
    state = _get_equipped(profile)
    items = state["equipped_items"]
    if item_id not in items:
        return {"status": "error", "reason": "not_equipped"}
    items.remove(item_id)
    profile["equipped_items"] = items
    stored = save_character_profile(character_name, profile)
    logger.info("unequip_item [%s]: %s", character_name, item_id)
    _notify_outfit_changed(character_name, source or "unequip_item",
                           action="unequip", item_ids=[item_id], stored=stored)
    return {"status": "ok"}


# ============================================================
# 4a. MESH-ONLY GARMENTS (equipped_mesh_pieces)
# ============================================================
#
# A garment item (hair as its own mesh) is worn in a mesh-item slot declared
# by a species package (body-slot key ``mesh_item``). Its map is separate from
# ``equipped_pieces`` on purpose (plan 2026-11-09-base-body-phase4-hair R2):
# that one feeds the outfit signature, every 2D prompt, the outfit presets and
# the LLM's unequip skill — none of which may see the garment. So these two
# mutations do NOT go through ``_notify_outfit_changed``: nothing a 2D render
# or an outfit listing depends on changes. They only ask the 3D assembly to
# rebuild the served model.


def get_equipped_mesh_pieces(character_name: str) -> Dict[str, str]:
    """Map mesh-item slots to the garment item ids worn in them."""
    from app.models.character import get_character_profile
    profile = get_character_profile(character_name)
    raw = profile.get("equipped_mesh_pieces")
    return {str(k): str(v) for k, v in raw.items() if k and v} if isinstance(raw, dict) else {}


def _schedule_garment_assembly(character_name: str) -> None:
    try:
        from app.core import garment_assembly
        garment_assembly.schedule(character_name)
    except Exception as e:  # noqa: BLE001 — a failed schedule must not undo the stored state
        logger.warning("garment assembly schedule for %s failed: %s", character_name, e)


def equip_mesh_piece(character_name: str, item_id: str) -> bool:
    """Wear a ``garment`` item in its mesh-item slot (``garment.slot``).

    ValueError when the item does not exist, is no garment, belongs to
    another character, or its slot is not among the character's
    ``body_slots.mesh_item_slots``. Returns the save result (True without a
    save when it is already worn there)."""
    from app.core.body_slots import mesh_item_slots
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    item = get_item(item_id)
    if not item:
        raise ValueError(f"Item {item_id!r} not found")
    if item.get("category") != "garment":
        raise ValueError(f"Item {item_id!r} is not a garment")
    owner = (item.get("owner") or "").strip()
    if owner and owner != character_name:
        raise ValueError(f"Garment {item_id!r} belongs to {owner}")
    slot = str((item.get("garment") or {}).get("slot") or "").strip()
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        if not slot or slot not in mesh_item_slots(character_name, profile=profile):
            raise ValueError(f"Garment slot {slot!r} does not exist for {character_name}")
        worn = dict(profile.get("equipped_mesh_pieces") or {})
        if worn.get(slot) == item_id:
            return True
        worn[slot] = item_id
        profile["equipped_mesh_pieces"] = worn
        stored = bool(save_character_profile(character_name, profile))
    logger.info("equip_mesh_piece [%s]: slot=%s item=%s", character_name, slot, item_id)
    if stored:
        _schedule_garment_assembly(character_name)
    return stored


def unequip_mesh_piece(character_name: str, slot: str) -> bool:
    """Take the garment out of a mesh-item slot. The item itself stays.
    Returns the save result (True without a save when the slot is empty)."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        worn = dict(profile.get("equipped_mesh_pieces") or {})
        if slot not in worn:
            return True
        removed = worn.pop(slot)
        profile["equipped_mesh_pieces"] = worn
        stored = bool(save_character_profile(character_name, profile))
    logger.info("unequip_mesh_piece [%s]: slot=%s item=%s", character_name, slot, removed)
    if stored:
        _schedule_garment_assembly(character_name)
    return stored


# ============================================================
# 4b. CENTRAL EQUIPMENT DIFF
# ============================================================

def outfit_set_pieces_by_slot(outfit: Dict[str, Any]) -> Dict[str, str]:
    """An outfit set's pieces as the ``pieces`` argument of
    :func:`apply_equipped_pieces`: first declared slot -> item id, one entry
    per piece (the apply sets every mirrored slot from the item's
    definition). A piece without a declared slot is left out."""
    pieces_by_slot: Dict[str, str] = {}
    for pid in (outfit.get("pieces") or []):
        it = get_item(pid) or {}
        slots = ((it.get("outfit_piece") or {}).get("slots") or [])
        if slots:
            pieces_by_slot[slots[0]] = pid
    return pieces_by_slot


def apply_equipped_pieces(character_name: str, *,
    pieces: Optional[Dict[str, str]] = None,
    items: Optional[List[str]] = None,
    remove_slots: Optional[List[str]] = None,
    source: str = "") -> Dict[str, Any]:
    """Atomic equip change with diff detection.

    pieces: target state of the piece slots (slot -> item_id). None = pieces
            stay untouched. Passing a dict (even an empty one) = the COMPLETE
            target state; slots that are occupied but appear neither in
            `pieces` nor in `remove_slots` are cleared.
    items:  target state of the non-piece items (list). None = untouched.
    remove_slots: slots that are explicitly cleared (also without a `pieces`
            argument).
    source: caller context, for the log line and the state-history entry
            (ui_wardrobe, skill, ...).

    Returns: {
        "status": "ok",
        "changed": bool,
        "applied": [{item_id, slot}],
        "cleared": [{slot, item_id}],
        "skipped": [{item_id, reason, slot?}],
        "pieces_before": {...}, "pieces_after": {...},
        "items_before": [...], "items_after": [...],
    }
    """
    from app.models.character import get_character_profile, save_character_profile
    profile = get_character_profile(character_name)

    before_pieces = dict(profile.get("equipped_pieces") or {})
    before_items = list(profile.get("equipped_items") or [])

    target_pieces = dict(before_pieces)
    target_items = list(before_items)

    applied: List[Dict[str, Any]] = []
    cleared: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    rs = list(remove_slots or [])
    # remove_slots removes the entire item, including mirrored slots.
    for slot in rs:
        iid = target_pieces.get(slot)
        if not iid:
            continue
        for s in [s for s, x in list(target_pieces.items()) if x == iid]:
            cleared.append({"slot": s, "item_id": iid})
            target_pieces.pop(s, None)

    if pieces is not None:
        # 1) Completely remove pieces absent from the target state,
        # including every mirrored slot of each affected item.
        wanted_ids = {iid for iid in pieces.values() if iid}
        for slot in list(target_pieces.keys()):
            iid = target_pieces.get(slot)
            if not iid:
                continue
            if iid in wanted_ids:
                continue  # The item stays, possibly in different slots; set it again below.
            if slot in pieces or slot in rs:
                # The slot is about to be replaced or cleared; cleanup handles it.
                continue
            for s in [s for s, x in list(target_pieces.items()) if x == iid]:
                cleared.append({"slot": s, "item_id": iid})
                target_pieces.pop(s, None)

        # 2) Deduplicate per item, then process multi-slot pieces first
        # so a single-slot piece cannot steal a mirrored slot and
        # break apart a multi-slot piece.
        item_entries: List[Dict[str, Any]] = []
        seen_ids: set = set()
        for slot, iid in pieces.items():
            if not iid or iid in seen_ids:
                continue
            seen_ids.add(iid)
            if _is_part_item(get_item(iid)):
                logger.warning("part item %s is worn through its host, skipped", iid)
                skipped.append({"item_id": iid, "slot": slot, "reason": "part_item"})
                continue
            if not has_item(character_name, iid):
                skipped.append({"item_id": iid, "slot": slot, "reason": "not_in_inventory"})
                continue
            it = get_item(iid)
            if not it or it.get("category") != "outfit_piece":
                skipped.append({"item_id": iid, "slot": slot, "reason": "not_outfit_piece"})
                continue
            item_slots_list = _clean_piece_slots((it.get("outfit_piece") or {}).get("slots"))
            if not item_slots_list:
                skipped.append({"item_id": iid, "slot": slot, "reason": "invalid_slot"})
                continue
            item_entries.append({"iid": iid, "input_slot": slot, "slots": item_slots_list})

        # Multi-slot pieces precede single-slot pieces, retaining input
        # order when slot counts match.
        item_entries.sort(key=lambda e: -len(e["slots"]))

        locked: Dict[str, str] = {}  # slot -> piece_id for the winning claim.
        for e in item_entries:
            iid = e["iid"]
            item_slots_list = e["slots"]
            blocked = next(
                (ts for ts in item_slots_list
                 if ts in locked and locked[ts] != iid),
                None)
            if blocked is not None:
                skipped.append({"item_id": iid, "slot": e["input_slot"],
                                "reason": "slot_conflict_with_multi_slot"})
                continue
            # Remove existing items occupying target slots completely,
            # including their mirrored slots.
            for ts in item_slots_list:
                occ = target_pieces.get(ts)
                if occ and occ != iid:
                    for s in [s for s, x in list(target_pieces.items()) if x == occ]:
                        cleared.append({"slot": s, "item_id": occ})
                        target_pieces.pop(s, None)
            # Clear stale mirrors from schema drift, then set current slots.
            for s in [s for s, x in list(target_pieces.items()) if x == iid and s not in item_slots_list]:
                target_pieces.pop(s, None)
            for ts in item_slots_list:
                target_pieces[ts] = iid
                locked[ts] = iid
                applied.append({"item_id": iid, "slot": ts})

    if items is not None:
        validated: List[str] = []
        seen = set()
        for iid in items:
            if not iid or iid in seen:
                continue
            if not has_item(character_name, iid):
                skipped.append({"item_id": iid, "reason": "not_in_inventory"})
                continue
            seen.add(iid)
            validated.append(iid)
        target_items = validated

    changed = (target_pieces != before_pieces) or (target_items != before_items)

    if changed:
        profile["equipped_pieces"] = target_pieces
        profile["equipped_items"] = target_items
        # Dead key from the abolished per-slot colour override: drop it here so
        # an old profile blob cleans itself up on its next outfit change.
        profile.pop("equipped_pieces_meta", None)
        stored = save_character_profile(character_name, profile)
        logger.info(
            "apply_equipped_pieces [%s] source=%s pieces=%d items=%d changed=1",
            character_name, source or "?", len(target_pieces), len(target_items))
        # History: one entry per DIRECTION, not per slot — a preset swap is a
        # single decision, and multi-slot pieces would otherwise appear twice.
        #
        # The entry is diffed against the state BEFORE, never taken from
        # `applied`: `applied` is the full target state (every slot this call
        # sets), so a mere top swap would claim "put on hoodie, slacks, shoes"
        # although slacks and shoes never came off. The character reads its
        # own log in the prompt — it must not contain actions that never
        # happened.
        def _unique(ids: Iterable[str]) -> List[str]:
            out: List[str] = []
            for iid in ids:
                if iid and iid not in out:
                    out.append(iid)
            return out

        before_ids = set(before_pieces.values()) | set(before_items)
        after_ids = set(target_pieces.values()) | set(target_items)
        newly_on = _unique(
            [i for i in target_pieces.values() if i not in before_ids]
            + [i for i in target_items if i not in before_ids])
        newly_off = _unique(
            [i for i in before_pieces.values() if i not in after_ids]
            + [i for i in before_items if i not in after_ids])
        _record_outfit_history(
            character_name, "unequip", newly_off,
            [s for s, i in before_pieces.items() if i in newly_off], source)
        # No `displaced` here: this path already writes the unequip entry
        # above, so naming the same pieces twice would only inflate the
        # log.
        _record_outfit_history(
            character_name, "equip", newly_on,
            [s for s, i in target_pieces.items() if i in newly_on], source)
        _notify_outfit_changed(character_name, source, stored=stored)

    return {
        "status": "ok",
        "changed": changed,
        "applied": applied,
        "cleared": cleared,
        "skipped": skipped,
        "pieces_before": before_pieces,
        "pieces_after": target_pieces,
        "items_before": before_items,
        "items_after": target_items,
    }


# ============================================================
# 5. OUTFIT-TYPE COMPLIANCE — removed (May 2026)
# ============================================================
# The former outfit_type compliance (apply_outfit_type_compliance,
# auto_fill_missing_slots, _piece_matches_type, _piece_is_strict_type)
# was replaced by the decency model in app/core/outfit_compliance.py.
# Plan: development_instructions/plan-outfit-system-rethink.md.
#
# Former contents:
# Compliance and automatic filling now live in app/core/outfit_compliance.py.
# Call sites use apply_outfit_compliance(character_name) when needed.
