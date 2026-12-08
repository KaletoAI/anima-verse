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

# Words that name a head WITHOUT hair.
_BALD = re.compile(r"\b(?:bald|hairless|shaved head|shaven head|clean-shaven head|no hair)\b", re.IGNORECASE)
# A field that says "nothing" outright.
_NONE = re.compile(r"^\s*(?:none|n/?a|-+|—)\s*[.!]?\s*$", re.IGNORECASE)
# Words that name the hair on the head in ANY text.
_HEAD_HAIR = re.compile(
    r"\b(?:hair|haired|hairline|hairdo|hairstyle|braids?|braided|plaits?|plaited|ponytails?|pigtails|"
    r"chignon|top-?knot|updo|ringlets|tresses|dreadlocks|dreads|cornrows|afro|mohawk|mullet|"
    r"pixie(?: cut)?|crew[- ]cut|buzz ?cut|buzzed|undercut|close-cropped|tonsure|balding|shaved sides)\b",
    re.IGNORECASE)
# Words that name hair only in a head-only text (face_appearance) — elsewhere they name food, fabric, a door, a
# "crop top", a "cropped jacket", "veins at his temples" or "a lion's mane tattoo".
_HEAD_ONLY_TEXT = re.compile(r"\b(?:bob|bobbed|bun|curls|curly|locks|fringe|bangs|crop|cropped|fade|temples|mane)\b",
                             re.IGNORECASE)
# Hair that is not on the scalp, and other features: a part of a clause naming only these is cut away.
_NOT_HEAD = re.compile(
    r"\b(?:facial|body|chest|arm|leg|nose|ear) hair\b|\b(?:eye ?brows?|eyelash(?:es)?|lashes|beard(?:ed)?|"
    r"mous?tache|mustache|stubble|sideburns|goatee|eyes?|skin|freckles?|lips?|nose|jaw|chin|cheeks?|"
    r"ribbon|scarf|hat|cap|hood)\b",
    re.IGNORECASE)
# Hair words that do not mean the hair on the scalp — cut out before a text is read for hair.
_NOT_SCALP = re.compile(
    r"\b(?:facial|body|chest|arm|leg|nose|ear) hair\b|\bhair ?(?:ribbons?|clips?|bands?|ties?|pins?|nets?|pieces?)\b",
    re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"[,;.!?\n]+")
# The joints inside one clause ("short grey hair and a thick beard", "shaved sides with a long top").
_PART_SPLIT = re.compile(r"(\s+(?:and|with)\s+)", re.IGNORECASE)


def _names_hair(text: str, *, head_text: bool) -> bool:
    text = _NOT_SCALP.sub(" ", text)
    if _HEAD_HAIR.search(text) or _BALD.search(text):
        return True
    return head_text and bool(_HEAD_ONLY_TEXT.search(text))


def hair_text(profile: Dict[str, Any]) -> str:
    """The hair the NPC's plain body wears: ``HAIR_FIELD`` with its whitespace collapsed; "" for an empty field, for
    "none" / "n/a" / "-", and for a bald head — a text naming a bald head ("bald", "shaved head", …) and no hair
    besides it ("bald on top with grey hair at the sides" is hair)."""
    text = " ".join(str((profile or {}).get(HAIR_FIELD) or "").split())
    if not text or _NONE.match(text):
        return ""
    if _BALD.search(text) and not _HEAD_HAIR.search(_BALD.sub(" ", text)) \
            and not _HEAD_ONLY_TEXT.search(_BALD.sub(" ", text)):
        return ""
    return text


def _hair_clauses(text: str, *, head_text: bool) -> List[str]:
    """The clauses of ``text`` that name the hair on the head, each cut to its parts that do (a part joined by
    "and" / "with" that names only facial hair, eyes, skin, an accessory, … goes; a part naming nothing stays with its
    neighbour: "shaved sides with a long top"). A clause with an unresolved ``{placeholder}`` is left out.
    ``head_text``: the text describes the head only (``face_appearance``) — there "bob", "bun", "curls", "locks",
    "fringe" and "bangs" are hair too."""
    out: List[str] = []
    for clause in _CLAUSE_SPLIT.split(text or ""):
        clause = " ".join(clause.split())
        if not clause or "{" in clause:
            continue
        pieces = _PART_SPLIT.split(clause)
        parts, joints = pieces[0::2], pieces[1::2]
        if not any(_names_hair(p, head_text=head_text) for p in parts):
            continue
        kept = ""
        for i, part in enumerate(parts):
            if _NOT_HEAD.search(part) and not _names_hair(part, head_text=head_text):
                continue
            kept = f"{kept}{joints[i - 1] if kept and i else ''}{part}" if kept else part
        if kept:
            out.append(kept.strip())
    return out


def extract_hair(profile: Dict[str, Any]) -> str:
    """The hair text of an NPC made before ``HAIR_FIELD`` existed: every head-hair clause of ``face_appearance``
    (head only — the hair is named there) and then of ``character_appearance``, de-duplicated (case-insensitive),
    joined with ", ". "bald" when the clauses name only a bald head; "" when neither text names the hair at all."""
    clauses: List[str] = []
    seen = set()
    for key, head_text in (("face_appearance", True), ("character_appearance", False)):
        for clause in _hair_clauses(str((profile or {}).get(key) or ""), head_text=head_text):
            if clause.casefold() not in seen:
                seen.add(clause.casefold())
                clauses.append(clause)
    if not clauses:
        return ""
    joined = ", ".join(clauses)
    return joined if hair_text({HAIR_FIELD: joined}) else "bald"


def migrate_npc_hair() -> Dict[str, int]:
    """Boot migration (idempotent, runs on every start): every temporary NPC without ``HAIR_FIELD`` gets it, and
    every hairstyle item a temporary NPC owns (minted 2026-12-07 by a short-lived path) is deleted and taken off.
    The field's text: the WORN body hairstyle's description when the NPC wears one (its plain body was built with
    exactly that head — the same text keeps it), else :func:`extract_hair`; "" when nothing is found (logged as a
    warning — an admin fills it in). Returns ``{"filled": n, "hairstyles_removed": n}``."""
    from app.core import garment_hair
    from app.core.keyed_lock import keyed_lock
    from app.core.npc_assets import quiet_profile_edits
    from app.core.outfit_renderer import is_free_text_npc
    from app.models import inventory
    from app.models.character import (get_character_profile, list_pooled_characters, list_temporary_npcs,
                                      save_character_profile)
    filled = removed = 0
    owned: Dict[str, List[Dict[str, Any]]] = {}
    for item in inventory.list_items():
        if garment_hair.is_hair_item(item):
            owned.setdefault(str(item.get("owner") or "").strip(), []).append(item)
    for name in sorted(set(list_temporary_npcs()) | set(list_pooled_characters())):
        try:
            if not is_free_text_npc(get_character_profile(name) or {}):
                continue
            items = owned.get(name, [])
            worn_text = ""
            stored = get_character_profile(name) or {}
            worn_id = (stored.get("equipped_mesh_pieces") or {}).get(garment_hair.HAIR_KIND) \
                if isinstance(stored.get("equipped_mesh_pieces"), dict) else None
            for item in items:
                if (str(item.get("id") or "") == str(worn_id or "")
                        and garment_hair.hairstyle_mode(item) == garment_hair.BODY_MODE):
                    worn_text = garment_hair.hairstyle_description(item)
            for item in items:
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
                    profile[HAIR_FIELD] = worn_text or extract_hair(profile)
                    if profile[HAIR_FIELD]:
                        logger.info("NPC '%s': %s = %r (%s)", name, HAIR_FIELD, profile[HAIR_FIELD],
                                    "its hairstyle" if worn_text else "from its appearance")
                    else:
                        logger.warning("NPC '%s': no hair found in its appearance — %s stays empty (bald) until "
                                       "an admin fills it in", name, HAIR_FIELD)
                    filled += 1
                    changed = True
                saved = True
                if changed:
                    # Never queue from here (boot, before any handler): catch_up_living rebuilds them.
                    with quiet_profile_edits():
                        saved = save_character_profile(name, profile)
                if changed and not saved:
                    logger.warning("NPC '%s': the hair migration could not be saved", name)
        except Exception:  # noqa: BLE001 — one NPC never stops the others
            logger.exception("NPC hair migration of %s failed", name)
    return {"filled": filled, "hairstyles_removed": removed}
