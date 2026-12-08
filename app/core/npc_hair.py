"""The hair of a temporary NPC (Ruling A13b, user ruling 2026-12-08).

A temporary NPC owns no hairstyle item and has no species body slots: its hair
is text, the template field ``hair_appearance`` (``HAIR_FIELD``) — written by the
NPC generator (``shared/world_dev_schemas/npc_character.md``), editable in
Game-Admin, and for NPCs made before the field existed extracted once from
their ``face_appearance`` / ``character_appearance`` (``migrate_npc_hair``, a boot
migration). The plain (undressed) body wears that hair, and so every dressed
shape built on it: the garment-hair readers (``garment_hair.hair_mode``,
``body_hair_text``, ``hair_description``) and ``base_body.base_head`` read
:func:`hair_text` for a temporary NPC instead of a worn hairstyle.

``character_appearance`` and ``face_appearance`` keep naming the hair — the
pictures are made from them.
"""
import re
from typing import Any, Dict, List

from app.core.log import get_logger

logger = get_logger("npc_hair")

#: The profile field (template ``npc-temporary``) that holds the hair text.
HAIR_FIELD = "hair_appearance"

# A value that means "no hair on the head".
_BALD = re.compile(r"\b(?:bald|hairless|shaved head|shaven head|clean-shaven head|no hair)\b", re.IGNORECASE)
# Words that name the hair on the head (or a head without it).
_HEAD_HAIR = re.compile(
    r"\b(?:hair|haired|bob|bobbed|braids?|braided|plaits?|plaited|ponytails?|pigtails|bun|chignon|top-?knot|"
    r"curls|ringlets|locks|dreadlocks|dreads|cornrows|afro|mohawk|mullet|pixie(?: cut)?|crew cut|buzz ?cut|buzzed|"
    r"undercut|fringe|bangs|tonsure|bald|balding|shaved head|shaven head|hairless|close-cropped|crew-cut)\b",
    re.IGNORECASE)
# Hair that is not on the scalp: cut out of a clause before it is read.
_NOT_HEAD = re.compile(
    r"\b(?:facial|body|chest|arm|leg|nose|ear) hair\b|\b(?:eye ?brows?|eyelash(?:es)?|lashes|beard(?:ed)?|"
    r"mous?tache|mustache|stubble|sideburns|goatee)\b",
    re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"[,;.!?\n]+")


def hair_text(profile: Dict[str, Any]) -> str:
    """The hair the NPC's plain body wears: ``HAIR_FIELD`` with its whitespace collapsed; "" for an empty field and
    for a bald head ("bald", "shaved head", "no hair", …)."""
    text = " ".join(str((profile or {}).get(HAIR_FIELD) or "").split())
    return "" if not text or _BALD.search(text) else text


def _hair_clauses(text: str) -> List[str]:
    """The clauses of ``text`` that name the hair on the head; a clause with an unresolved ``{placeholder}`` is left
    out, and so is one that names only facial or body hair."""
    out: List[str] = []
    for clause in _CLAUSE_SPLIT.split(text or ""):
        clause = " ".join(clause.split())
        if not clause or "{" in clause:
            continue
        if _HEAD_HAIR.search(_NOT_HEAD.sub(" ", clause)):
            out.append(clause)
    return out


def extract_hair(profile: Dict[str, Any]) -> str:
    """The hair text of an NPC made before ``HAIR_FIELD`` existed: every head-hair clause of ``face_appearance``
    (head only — the hair is named there) and then of ``character_appearance``, de-duplicated (case-insensitive),
    joined with ", ". "bald" when a clause names a bald head and none names hair; "" when neither text names
    the hair at all."""
    clauses: List[str] = []
    seen = set()
    for key in ("face_appearance", "character_appearance"):
        for clause in _hair_clauses(str((profile or {}).get(key) or "")):
            if clause.casefold() not in seen:
                seen.add(clause.casefold())
                clauses.append(clause)
    haired = [c for c in clauses if not _BALD.search(c)]
    if haired:
        return ", ".join(haired)
    return "bald" if clauses else ""


def migrate_npc_hair() -> Dict[str, int]:
    """Boot migration (idempotent, runs on every start): every temporary NPC without ``HAIR_FIELD`` gets it
    (:func:`extract_hair`, "" when nothing is found — an admin fills it in), and every hairstyle item a temporary
    NPC owns (minted 2026-12-07 by a short-lived path) is deleted and taken off. Returns
    ``{"filled": n, "hairstyles_removed": n}``."""
    from app.core import garment_hair
    from app.core.keyed_lock import keyed_lock
    from app.core.outfit_renderer import is_free_text_npc
    from app.models import inventory
    from app.models.character import (get_character_profile, list_pooled_characters, list_temporary_npcs,
                                      save_character_profile)
    filled = removed = 0
    for name in sorted(set(list_temporary_npcs()) | set(list_pooled_characters())):
        try:
            if not is_free_text_npc(get_character_profile(name) or {}):
                continue
            for item in garment_hair.hairstyles(name):
                if inventory.delete_item(str(item.get("id") or "")):
                    removed += 1
                    logger.info("NPC '%s': hairstyle %s removed — its hair is the %s field", name, item.get("id"),
                                HAIR_FIELD)
            with keyed_lock("character_profile", name):
                profile = get_character_profile(name) or {}
                changed = False
                worn = profile.get("equipped_mesh_pieces")
                if isinstance(worn, dict) and garment_hair.HAIR_KIND in worn:
                    worn = dict(worn)
                    worn.pop(garment_hair.HAIR_KIND, None)
                    profile["equipped_mesh_pieces"] = worn
                    changed = True
                if HAIR_FIELD not in profile:
                    profile[HAIR_FIELD] = extract_hair(profile)
                    logger.info("NPC '%s': %s = %r (from its appearance)", name, HAIR_FIELD, profile[HAIR_FIELD])
                    filled += 1
                    changed = True
                if changed and not save_character_profile(name, profile):
                    logger.warning("NPC '%s': the hair migration could not be saved", name)
        except Exception:  # noqa: BLE001 — one NPC never stops the others
            logger.exception("NPC hair migration of %s failed", name)
    return {"filled": filled, "hairstyles_removed": removed}
