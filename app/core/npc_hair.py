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

A field still empty (the generator left it out, the migration found nothing) is
read off the NPC's profile picture in the background (:func:`fill_from_pictures`,
periodic sub-job ``npc_hair_from_picture``; vision task ``PICTURE_TASK``).
"""
import re
from typing import Any, Dict, List

from app.core.boot_steps import step_failed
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


# --- An empty field read off the profile picture (user ruling 2026-12-08) -------------------------------------------

#: The vision task (``llm_tasks.TASK_TYPES``, unrouted → ``image_recognition``) and its template.
PICTURE_TASK = "profile_hair_text"
#: The completion budget: one short phrase (and room for a model that thinks before it answers).
PICTURE_MAX_TOKENS = 200
#: The longest text kept (cut at the last comma inside it, never mid-phrase).
PICTURE_MAX_CHARS = 160
#: Profile key: ``{"picture": <id>, "attempts": n}`` — the picture the field was last asked from and how often that
#: failed. A picture is asked at most ``PICTURE_ATTEMPTS`` times; a new picture is a new try.
PICTURE_TRIED_KEY = "hair_appearance_picture_tried"
PICTURE_ATTEMPTS = 3


class UnusableAnswer(RuntimeError):
    """The vision LLM answered, but nothing usable (empty, a refusal, no hair word, the hair hidden): a failed TRY of
    this picture. Every other error (not routed, every provider down) is an outage and costs no try."""


def _picture_id(path) -> str:
    """The identity of a profile picture: file name, size and modification time (a re-render under the same name is
    another picture)."""
    try:
        st = path.stat()
        return f"{path.name}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return path.name


def describe_from_picture(name: str, picture) -> str:
    """The NPC's hair read off ``picture`` (its profile picture) by ONE queued vision call (``llm_call`` with the
    picture attached, task ``PICTURE_TASK``): a short English phrase, or "bald" for a head without hair. Never holds a
    lock. Only the head-hair clauses of the answer are kept (a beard, a hat, … are cut away as in :func:`extract_hair`).
    UnusableAnswer for an empty answer, a refusal, "hidden" (the hair cannot be seen) or no hair word; whatever
    ``llm_call`` raises (not routed, every provider failed) passes through."""
    from app.core.garment_hair import clean_haar_prompt
    from app.core.llm_router import llm_call
    from app.core.prompt_templates import render_task
    system, user = render_task(PICTURE_TASK)
    response = llm_call(task=PICTURE_TASK, system_prompt=system, user_prompt=user, agent_name=name,
                        max_tokens=PICTURE_MAX_TOKENS, label=f"profile_hair_text:{name}", image_path=picture)
    try:
        text = clean_haar_prompt(getattr(response, "content", "") or "").lower()
    except ValueError as e:
        raise UnusableAnswer(str(e)) from e
    if re.fullmatch(r"\W*hidden\W*", text):
        raise UnusableAnswer("the hair is hidden in the picture")
    text = ", ".join(_hair_clauses(text, head_text=True))
    if len(text) > PICTURE_MAX_CHARS:
        cut = text[:PICTURE_MAX_CHARS]
        text = (cut[:cut.rfind(",")] if "," in cut else cut.rsplit(" ", 1)[0]).strip(" ,;")
    if not text or not _names_hair(text, head_text=True):
        raise UnusableAnswer(f"the LLM answered no hair: {getattr(response, 'content', '')[:120]!r}")
    return text if hair_text({HAIR_FIELD: text}) else "bald"


def fill_from_pictures() -> int:
    """Periodic sub-job (``npc_hair_from_picture``): every LIVING temporary NPC whose ``HAIR_FIELD`` is empty and that
    has a profile picture gets the field read off that picture (:func:`describe_from_picture`), at most
    ``PICTURE_ATTEMPTS`` unusable answers per picture (``PICTURE_TRIED_KEY``). Pooled NPCs are left alone (a save
    would move them in the pool's recycling order, ``list_pooled_characters``): they are asked once they live again.
    An NPC whose finishing job is still pending (``npc_assets.is_awaiting_assets``) waits for the next run, so the
    fill re-finishes it instead of riding along in a job that may have built its body already. Nothing runs while
    media generation is off. An outage (the LLM not routed, every provider down) costs no try and ends the run: the
    next run asks again. The LLM call runs outside every lock; the save
    re-reads the profile under ``keyed_lock("character_profile")`` and writes only when the field is still empty and
    the picture unchanged. The save is an ordinary profile save, so a living NPC is re-finished like after a Hair
    edit (``npc_assets.on_outfit_description_changed``). Returns how many fields were filled."""
    from app.core.keyed_lock import keyed_lock
    from app.core.model_refs import current_profile_image
    from app.core.npc_assets import is_awaiting_assets
    from app.core.outfit_renderer import is_free_text_npc
    from app.imagegen.base import media_generation_enabled
    from app.models.character import get_character_profile, list_temporary_npcs, save_character_profile
    if not media_generation_enabled():
        return 0
    filled = 0
    for name in sorted(list_temporary_npcs()):
        try:
            profile = get_character_profile(name) or {}
            if (not is_free_text_npc(profile) or " ".join(str(profile.get(HAIR_FIELD) or "").split())
                    or is_awaiting_assets(name)):
                continue
            picture = current_profile_image(name, profile=profile)
            if picture is None:
                continue
            pid = _picture_id(picture)
            tried = profile.get(PICTURE_TRIED_KEY) if isinstance(profile.get(PICTURE_TRIED_KEY), dict) else {}
            attempts = int(tried.get("attempts") or 0) if tried.get("picture") == pid else 0
            if attempts >= PICTURE_ATTEMPTS:
                continue
            try:
                text, error = describe_from_picture(name, picture), ""
            except UnusableAnswer as e:
                text, error = "", str(e)
            except Exception as e:  # noqa: BLE001 — an outage: no try spent, the next run asks again
                logger.warning("NPC hair from profile pictures paused until the next run: %s", e)
                break
            with keyed_lock("character_profile", name):
                profile = get_character_profile(name) or {}
                if " ".join(str(profile.get(HAIR_FIELD) or "").split()):
                    continue   # filled in meanwhile (an admin, the generator)
                current = current_profile_image(name, profile=profile)
                if current is None or _picture_id(current) != pid:
                    continue   # another picture now: the next run asks that one
                if text:
                    profile[HAIR_FIELD] = text
                    profile.pop(PICTURE_TRIED_KEY, None)
                else:
                    profile[PICTURE_TRIED_KEY] = {"picture": pid, "attempts": attempts + 1}
                saved = save_character_profile(name, profile)
            if text and saved:
                filled += 1
                logger.info("NPC '%s': %s = %r (from its profile picture)", name, HAIR_FIELD, text)
            elif text:
                logger.warning("NPC '%s': the hair read off its profile picture could not be saved", name)
            else:
                logger.warning("NPC '%s': hair from its profile picture failed (try %d of %d): %s", name,
                               attempts + 1, PICTURE_ATTEMPTS, error)
        except Exception:  # noqa: BLE001 — one NPC never stops the others
            logger.exception("NPC hair from the profile picture of %s failed", name)
    return filled


def fill_one_from_picture(name: str) -> str:
    """The Base body tab's "Read from the profile picture" (user 2026-12-08: "just fill the empty ones"): ONE vision
    call for the temporary NPC ``name`` (:func:`describe_from_picture`) and the field saved at once — whatever the
    periodic job's gates say (frozen world, tries spent, a pending finishing job). The save is an ordinary profile
    save, so a living NPC is re-finished like after a Hair edit. Returns the saved text. ValueError for no temporary
    NPC or no profile picture; RuntimeError when the LLM is not routed, fails or answers unusably."""
    from app.core.keyed_lock import keyed_lock
    from app.core.model_refs import current_profile_image
    from app.core.outfit_renderer import is_free_text_npc
    from app.models.character import get_character_profile, save_character_profile
    profile = get_character_profile(name) or {}
    if not is_free_text_npc(profile):
        raise ValueError(f"{name} is no temporary NPC — its hair is a hairstyle")
    picture = current_profile_image(name, profile=profile)
    if picture is None:
        raise ValueError(f"{name} has no profile picture — set one in the Gallery first")
    text = describe_from_picture(name, picture)
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        profile[HAIR_FIELD] = text
        profile.pop(PICTURE_TRIED_KEY, None)
        if not save_character_profile(name, profile):
            raise RuntimeError("the profile could not be saved")
    logger.info("NPC '%s': %s = %r (from its profile picture, by hand)", name, HAIR_FIELD, text)
    return text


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
                    step_failed(f"NPC hair migration, {name}", "profile not saved")
        except Exception as e:  # noqa: BLE001 — one NPC never stops the others
            step_failed(f"NPC hair migration, {name}", e)
    return {"filled": filled, "hairstyles_removed": removed}
