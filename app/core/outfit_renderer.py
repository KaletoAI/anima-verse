"""Outfit renderer: the central source of outfit descriptions.

Plan: development_instructions/plan-outfit-system-rethink.md §4

One source, one cover computation, one render path. Used by the chat
appearance AND by image prompt generation (expression_regen,
image_generation).

Key design decisions:
- Per-slot colour overrides do not exist. Items are unambiguous — the colour
  sits in the item's own prompt_fragment. Plan §5, decision 2026-05-13.
- Multi-slot pieces are rendered only ONCE (at the first slot in
  VALID_PIECE_SLOTS order).
- Cover logic: `covers` swallows slots entirely, `partially_covers` phrases
  "X underneath Y".
- Open / closed (plan 2026-11-12-unified-worn-pieces Addendum A, D-A1 / D-A4):
  a closable piece worn open says so (`piece_text`, ``OPEN_WORDS``) and covers
  nothing — its `covers` count as `partially_covers`, so the piece under it
  shows in the opening. A closed piece says nothing (ruling A7): every image
  and mesh text is byte-identical to before the option. The text an LLM reads
  names both states (ruling A9, ``render_outfit(for_llm=True)``): a closed
  closable piece says ", worn closed". `covering_pieces` is the one coverage
  rule outside the text (ruling A8): an open piece covers no front slot.
"""
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.log import get_logger

logger = get_logger("outfit_renderer")


def _get_item(iid: str) -> Optional[Dict[str, Any]]:
    """Lazy item lookup."""
    if not iid:
        return None
    from app.models.inventory import get_item
    return get_item(iid)


#: What an undressed character wears — the text that REPLACES the wardrobe
#: description once `outfit_worn` is off (see render_outfit step 5). A
#: species package may declare its own (``undressed_prompt``, see
#: :func:`undressed_text`).
NO_CLOTHES_TEXT = "no clothes"


def is_free_text_wardrobe(profile: Optional[Dict[str, Any]]) -> bool:
    """Whether the character dresses by free text only: its template has no
    outfit system (``features.outfit_system_enabled: false``, e.g.
    npc-temporary). Its wardrobe is ``outfit_description`` + ``outfit_worn``."""
    name = str((profile or {}).get("template") or "").strip()
    if not name:
        return False
    try:
        from app.models.character_template import template_features
        return (template_features(name) or {}).get("outfit_system_enabled") is False
    except Exception:
        return False


def is_free_text_npc(profile: Optional[Dict[str, Any]]) -> bool:
    """A free-text wardrobe (:func:`is_free_text_wardrobe`) of a TEMPORARY NPC (template feature
    ``temporary_npc``) — the one kind of character whose figure is built from its outfit text (Ruling A13b). Other
    templates without an outfit system (human-default) keep the ordinary figure rules."""
    if not is_free_text_wardrobe(profile):
        return False
    try:
        from app.models.character_template import template_features
        return (template_features(str((profile or {}).get("template") or "").strip()) or {}).get(
            "temporary_npc") is True
    except Exception:
        return False


def undressed_text(profile: Optional[Dict[str, Any]]) -> str:
    """What an undressed character wears in every prompt: the
    ``undressed_prompt`` of a species package applying to its template, else
    ``NO_CLOTHES_TEXT``."""
    try:
        from app.core.body_slots import undressed_prompt
        return undressed_prompt(profile or {}) or NO_CLOTHES_TEXT
    except Exception:
        return NO_CLOTHES_TEXT


def is_outfit_worn(profile: Optional[Dict[str, Any]]) -> bool:
    """The binary dressed state of a free-text wardrobe (``outfit_worn``).

    THE one reading of that field — every consumer imports it from here
    instead of repeating the shapes. Both shapes really occur: the template
    field is a ``select`` whose option values are the STRINGS "true"/"false"
    (npc-temporary), while the NPC pipeline and the undress verbs write a real
    bool. A profile without the key is dressed (fail-open: an existing
    ``outfit_description`` is worn until someone says otherwise).
    """
    worn = (profile or {}).get("outfit_worn", True)
    if isinstance(worn, str):
        return worn.strip().lower() not in ("false", "0", "no", "nein", "")
    return bool(worn)


def bare_profile(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A deep copy of ``profile`` as the PLAIN (unclothed) body: nothing worn (``equipped_pieces`` {},
    ``equipped_items`` []) and, for a free-text wardrobe (``is_free_text_wardrobe``: any template without an outfit
    system — a temporary NPC, human-default — the same gate as ``body_slots.is_slot_exposed``), ``outfit_worn`` False:
    there the binary dressed state, not the pieces, decides what is covered. Without it a dressed NPC's plain body
    counted as clothed: its renders recorded no mesh-part token (``model_refs.mesh_variant``)
    and the slot's own mesh part was never built (user report 2026-12-08)."""
    from copy import deepcopy
    bare = deepcopy(dict(profile or {}))
    bare["equipped_pieces"] = {}
    bare["equipped_items"] = []
    if is_free_text_wardrobe(bare):
        bare["outfit_worn"] = False
    return bare


def set_outfit_worn(character_name: str, worn: bool) -> bool:
    """Set the binary dressed state of a FREE-TEXT wardrobe (``outfit_worn``).

    The one public writer of that switch for code that is not the character
    editor. It stores what the editor stores — the template select's option
    value, the STRING "true"/"false" — and follows the editor's save path:
    read AND write under ``keyed_lock("character_profile", name)``, the save
    through ``save_character_profile`` (whose choke point re-queues a
    temporary NPC's outfit-keyed assets: portrait, T-pose, mesh signature,
    default expression), then ``sync_topics.profile_patched`` and one
    ``apply_outfit_compliance`` round (it only reports for a free-text
    wardrobe, it never re-dresses).

    Returns True when the stored state is ``worn`` afterwards — written now,
    or already so (then nothing is written or signalled). False when there
    is no profile, the character has a piece-based wardrobe (never touched:
    it dresses through its equipped pieces) or the save failed.
    """
    if not character_name:
        return False
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    wanted = bool(worn)
    value = "true" if wanted else "false"
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name)
        if not profile or not is_free_text_wardrobe(profile):
            return False
        if is_outfit_worn(profile) == wanted:
            return True
        before = {"outfit_worn": profile.get("outfit_worn")}
        profile["outfit_worn"] = value
        if not save_character_profile(character_name, profile):
            logger.warning("set_outfit_worn(%s, %s): profile not stored",
                           character_name, wanted)
            return False
    from app.core import sync_topics
    sync_topics.profile_patched(character_name, before, {"outfit_worn": value})
    try:
        from app.core.outfit_compliance import apply_outfit_compliance
        apply_outfit_compliance(character_name)
    except Exception as e:  # noqa: BLE001 — the state is stored; a report may fail
        logger.debug("compliance after set_outfit_worn(%s) failed: %s",
                     character_name, e)
    return True


def free_text_outfit(profile: Optional[Dict[str, Any]]) -> str:
    """What a free-text wardrobe WEARS right now, as ``render_outfit`` says it.

    :func:`undressed_text` for an undressed character, ``"wearing: <text>"`` for
    a dressed one, "" when no ``outfit_description`` is set. It is the string
    the per-outfit caches sign (``model_refs.outfit_signature_raw``), so
    "did this save re-dress the character" is asked of THIS and not of the
    description alone — the dressed state changes the picture just as much
    (``npc_assets.on_outfit_description_changed``).
    """
    if not is_outfit_worn(profile):
        return undressed_text(profile)
    described = str((profile or {}).get("outfit_description") or "").strip()
    return "wearing: " + described if described else ""


def _is_open(iid: str, piece_state: Optional[Dict[str, str]]) -> bool:
    from app.core.outfit_options import OPEN
    return bool(piece_state) and piece_state.get(iid) == OPEN


def state_words(item: Optional[Dict[str, Any]], state: str, *, for_llm: bool = False) -> str:
    """The words naming a worn piece's ``state`` (``open`` / ``closed``): ``OPEN_WORDS`` when open, and — only
    ``for_llm`` (ruling A9) — ``CLOSED_WORDS`` when closed; ``""`` for an item that is not closable, and for a
    closed piece in an image / mesh text (ruling A7)."""
    from app.core.garment_set import closable_of
    from app.core.outfit_options import CLOSED_WORDS, OPEN, OPEN_WORDS
    if not closable_of(item):
        return ""
    if state == OPEN:
        return OPEN_WORDS
    return CLOSED_WORDS if for_llm else ""


def piece_text(item: Dict[str, Any], state: str, *, for_llm: bool = False) -> str:
    """The text of one worn piece in ``state`` (``open`` / ``closed``): its ``prompt_fragment``, plus
    ``", worn open"`` when open and the item is closable. Closed is the fragment alone (ruling A7: no words, every
    image / mesh text as before the option) — except ``for_llm`` (ruling A9): the text an LLM reads says
    ``", worn closed"`` for a closed closable piece. An empty fragment stays empty. A chain's / belt's linked part items
    (design G: buckle, pendant, charms — no slot, no piece of their own) are described here, once, through their host
    (``accessory_parts.host_text``), before the state words."""
    frag = ((item or {}).get("prompt_fragment") or "").strip()
    if frag and item:
        from app.core import accessory_parts
        frag = accessory_parts.host_text(item, frag)
    words = state_words(item, state, for_llm=for_llm) if frag else ""
    return f"{frag}, {words}" if words else frag


def covering_pieces(profile: Optional[Dict[str, Any]],
                    equipped_pieces: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The worn ``{slot: item id}`` that COVER the body in front: every worn piece except the ones worn open
    (``outfit_options.piece_states`` of ``profile`` over ``equipped_pieces``, default the profile's
    ``equipped_pieces``). Ruling A8: an open piece covers neither the slot it is worn on nor its ``covers`` — an
    open jacket over nothing leaves the upper body bare. The one rule behind every coverage check outside the
    outfit text: the bare-slot summary and the outfit-decision hint (``thought_context``), the wardrobe's free
    slots and body-slot exposure (``body_slots.is_slot_exposed``, and with it the exposed fragments and LoRAs of
    the image prompts). With nothing open it is the worn set itself (closed reads as before)."""
    from app.core.outfit_options import OPEN, piece_states
    pieces = (profile or {}).get("equipped_pieces") if equipped_pieces is None else equipped_pieces
    worn = {str(slot): str(iid) for slot, iid in (pieces or {}).items() if iid} if isinstance(pieces, dict) else {}
    opened = piece_states(profile, worn) if worn else {}
    return {slot: iid for slot, iid in worn.items() if opened.get(iid) != OPEN}


def collect_covered_slots(equipped_pieces: Dict[str, str],
                          piece_state: Optional[Dict[str, str]] = None) -> Set[str]:
    """All slots another piece hides entirely via `covers`. A piece worn open
    (``piece_state``, None = all closed) hides nothing — its `covers` count as
    `partially_covers` (D-A4)."""
    covered: Set[str] = set()
    for slot, iid in (equipped_pieces or {}).items():
        if not iid or _is_open(iid, piece_state):
            continue
        item = _get_item(iid)
        if not item:
            continue
        op = item.get("outfit_piece") or {}
        for c in (op.get("covers") or []):
            cs = str(c).strip().lower()
            if cs:
                covered.add(cs)
    return covered


def visible_equipped_pieces(equipped_pieces: Dict[str, str],
                            piece_state: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The VISUALLY EFFECTIVE subset of an equipped-piece set.

    Slots fully hidden via ``covers`` are dropped — a piece nobody can see
    contributes nothing to a render, so two sets differing only in covered
    pieces produce the identical image. ``partially_covers`` targets STAY:
    they appear as an "underneath" fragment and do change the image.

    This is the normalisation the render cache keys on
    (``_equipped_signature``): boxers under trousers and no boxers at all
    are ONE cache entry, one T-pose render, one mesh. A piece worn open
    (``piece_state``, None = all closed) hides nothing.
    """
    covered = collect_covered_slots(equipped_pieces, piece_state)
    return {slot: iid for slot, iid in (equipped_pieces or {}).items()
            if iid and slot not in covered}


def _resolve_partial_covers(
    equipped_pieces: Dict[str, str],
    slot_order: List[str],
    piece_state: Optional[Dict[str, str]] = None,
    for_llm: bool = False,
) -> Tuple[Dict[str, Tuple[str, str]], Set[str]]:
    """Returns (partially_covered_map, suppressed_slots).

    A piece worn open (``piece_state``) partially covers its `covers` too
    (D-A4); the covering fragment is the piece's ``piece_text`` (``for_llm`` passed on).

    - partially_covered_map: {target_slot → (covering_fragment, covering_slot)}
      means "covering_slot partially covers target_slot, its fragment reads ..."
    - suppressed_slots: slots whose fragment already sits in the "underneath"
      part of another slot — not rendered twice.
    """
    partial: Dict[str, Tuple[str, str]] = {}
    seen_items: Set[str] = set()
    for slot in slot_order:
        iid = (equipped_pieces or {}).get(slot)
        if not iid or iid in seen_items:
            continue
        seen_items.add(iid)
        item = _get_item(iid)
        if not item:
            continue
        op = item.get("outfit_piece") or {}
        is_open = _is_open(iid, piece_state)
        cov_frag = piece_text(item, "open" if is_open else "closed", for_llm=for_llm)
        targets = list(op.get("partially_covers") or [])
        if is_open:
            targets += list(op.get("covers") or [])
        for c in targets:
            cs = str(c).strip().lower()
            if cs and cov_frag:
                partial[cs] = (cov_frag, slot)
    suppressed: Set[str] = set()
    for target, (_frag, cov_slot) in partial.items():
        if (equipped_pieces or {}).get(target):
            suppressed.add(cov_slot)
    return partial, suppressed


def _iter_visible_pieces(
    equipped_pieces: Dict[str, str],
    slot_order: List[str],
    covered: Set[str],
    suppressed: Set[str],
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """Iterates the visible pieces in slot order, de-duplicating
    multi-slot pieces. Returns a list of (slot, item_id, item_dict).
    """
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    rendered: Set[str] = set()
    for slot in slot_order:
        if slot in covered or slot in suppressed:
            continue
        iid = (equipped_pieces or {}).get(slot)
        if not iid or iid in rendered:
            continue
        item = _get_item(iid)
        if not item:
            continue
        rendered.add(iid)
        out.append((slot, iid, item))
    return out


def render_outfit(
    profile: Optional[Dict[str, Any]] = None,
    *,
    character_name: str = "",
    equipped_pieces: Optional[Dict[str, str]] = None,
    equipped_items: Optional[List[str]] = None,
    back_view: bool = False,
    mesh_input: bool = False,
    portrait_only: bool = False,
    piece_state: Optional[Dict[str, str]] = None,
    for_llm: bool = False,
) -> Dict[str, str]:
    """Builds the outfit description — pieces + items + fallback for empty slots.

    ``portrait_only`` (a waist-up expression image): only pieces in the
    species' ``portrait`` clothing slots are described and only LoRAs of
    ``face``/``portrait`` body slots come along. Exposure still follows
    EVERY worn piece — an undershirt nobody sees still covers the chest.

    Inputs:
        profile: character profile. When None and character_name is given,
            it is loaded via get_character_profile.
        equipped_pieces / equipped_items: overrides — for set previews or
            other places that must NOT show the current state.
            None → from the profile.
        back_view: a render seen from behind — only LoRAs of body slots
            that declare `back: true` (see app/core/body_slots.py).
        piece_state: the open pieces ``{item_id: "open"}`` to render; None →
            the profile's (``outfit_options.piece_states`` over the rendered
            pieces). Every fragment goes through ``piece_text``.
        for_llm: the text is for an LLM (ruling A9) — every worn closable
            piece names its state, a closed one ", worn closed" too. Never
            for an image or mesh prompt: there closed stays silent (A7) and
            the default (False) keeps every such text byte for byte.

    Returns:
        {
            "pieces":   str,   # "white bustier, jeans, sneakers"
            "items":    str,   # "holding hammer, wearing aviator sunglasses"
            "fallback": str,   # "topless, bottomless" — empty slots
            "full":     str,   # assembled as the old build_equipped_outfit_prompt did
        }

    With neither pieces nor items nor fallback filled, `full=""`. Callers
    treat that as "no outfit" and may fall back to a free text. An undressed
    character (`outfit_worn` off) is NOT an empty case: `fallback` and
    `full` then carry :func:`undressed_text`, so every prompt states the
    condition instead of leaving it out.
    """
    from app.models.inventory import VALID_PIECE_SLOTS
    if profile is None and character_name:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    profile = profile or {}

    pieces = equipped_pieces if equipped_pieces is not None else (
        profile.get("equipped_pieces") or {})
    items = equipped_items if equipped_items is not None else (
        profile.get("equipped_items") or [])

    # A template without an outfit system (features.outfit_system_enabled:
    # false — e.g. npc-temporary) dresses via ``outfit_description`` ONLY.
    # Structured leftovers (pieces minted by a mis-templated edit and still
    # equipped) must never override that text — the wardrobe UI is hidden
    # for these templates, so stray pieces would be uncorrectable and the
    # rendered image would contradict the description.
    if is_free_text_wardrobe(profile):
        pieces, items = {}, []

    if piece_state is None:
        from app.core.outfit_options import piece_states
        piece_state = piece_states(profile, pieces)
    covered = collect_covered_slots(pieces, piece_state)
    partial, suppressed = _resolve_partial_covers(pieces, list(VALID_PIECE_SLOTS), piece_state, for_llm)

    # 1) Piece fragments
    shown_slots = None
    if portrait_only:
        from app.core.body_slots import portrait_piece_slots
        shown_slots = set(portrait_piece_slots(profile))
    piece_fragments: List[str] = []
    for slot, iid, item in _iter_visible_pieces(
        pieces, list(VALID_PIECE_SLOTS), covered, suppressed,
    ):
        if shown_slots is not None and slot not in shown_slots:
            continue
        frag = piece_text(item, "open" if _is_open(iid, piece_state) else "closed", for_llm=for_llm)
        if not frag:
            continue
        if slot in partial:
            frag = f"{frag} underneath {partial[slot][0]}"
        piece_fragments.append(frag)

    # 2) Item fragments (equipped_items — hand-held / accessories)
    item_fragments: List[str] = []
    seen_iids: Set[str] = set()
    for iid in items or []:
        if not iid or iid in seen_iids:
            continue
        seen_iids.add(iid)
        item = _get_item(iid)
        if not item:
            continue
        frag = (item.get("prompt_fragment") or "").strip()
        if frag:
            item_fragments.append(frag)

    # 3) Fallback parts: empty and uncovered slots. Note: underwear_top/
    #    underwear_bottom do NOT count as visible while the outer slot is
    #    occupied — otherwise the prompt describes bare skin that trousers
    #    or a top actually hide.
    def _outer_layer_covers(slot: str) -> bool:
        if slot == "underwear_top":
            return bool(pieces.get("top")) or "underwear_top" in covered
        if slot == "underwear_bottom":
            return bool(pieces.get("bottom")) or "underwear_bottom" in covered
        return False

    # Exposed-anatomy prompts come from the body-slot packages now
    # (appearance_suffix exposed fragments in the person description);
    # their LoRAs are collected here so the variant/expression path keeps
    # its single merge point.
    slot_loras: List[Dict[str, Any]] = []
    try:
        from app.core.body_slots import exposed_slot_loras
        # profile + effective pieces: the variant path calls render_outfit
        # WITHOUT character_name and may override the equipped state
        # (outfit-set previews) — exposure must follow what is RENDERED,
        # the open pieces included (an open piece covers nothing, A8).
        exposure_profile = profile
        options = profile.get("equipped_options") if isinstance(profile, dict) else None
        if piece_state or (isinstance(options, dict) and options.get("piece_state")):
            from app.core.outfit_options import with_piece_state
            exposure_profile = with_piece_state(profile, piece_state)
        slot_loras = exposed_slot_loras(character_name or "",
                                        profile=exposure_profile,
                                        equipped_pieces=dict(pieces or {}),
                                        back_view=back_view, mesh_input=mesh_input,
                                        scope="portrait" if portrait_only else "")
    except Exception:
        slot_loras = []

    fallback_parts: List[str] = []
    for slot in VALID_PIECE_SLOTS:
        if pieces.get(slot):
            continue
        if slot in covered:
            continue
        if _outer_layer_covers(slot):
            continue
        # Exposed anatomy comes from the body-slot packages
        # (appearance_suffix exposed fragments) — the pre-override legacy
        # fields no_outfit_prompt_top/bottom are retired.

    pieces_text = ", ".join(piece_fragments)
    items_text = ", ".join(item_fragments)
    fallback_text = ", ".join(fallback_parts)

    # 4) Full assembly (format of the old build_equipped_outfit_prompt):
    #    "<fallback>. wearing: <pieces>. <items>"
    if not pieces and not items:
        full = ""
    else:
        full_parts: List[str] = []
        if fallback_text:
            full_parts.append(fallback_text)
        if piece_fragments:
            full_parts.append("wearing: " + pieces_text)
        if item_fragments:
            full_parts.append(items_text)
        full = ". ".join(full_parts)

    # 5) Free-text wardrobe: a character whose profile carries an
    #    `outfit_description` wears exactly that — no slots, no pieces, no
    #    inventory. `outfit_worn` is the binary dressed state (default: yes).
    #    Only used when nothing structured is equipped, so it can never fight
    #    a real wardrobe. Every consumer of `full` (chat "You are wearing",
    #    image prompts, 3D) inherits it from this one place.
    if not full:
        full = free_text_outfit(profile)
        if not is_outfit_worn(profile):
            # Undressed is a STATEMENT, not the absence of one. Dropping the
            # wardrobe text used to leave nothing in its place, and an image
            # prompt with no clothing line at all renders whatever the model
            # feels like putting on. It goes through `fallback` as well, so
            # the image path phrases it WITHOUT an "is wearing".
            fallback_text = full

    return {
        "pieces": pieces_text,
        "items": items_text,
        "fallback": fallback_text,
        "full": full,
        "loras": slot_loras,
    }


def undressed_line(character_name: str = "",
                   profile: Optional[Dict[str, Any]] = None) -> str:
    """What an LLM is told about an UNDRESSED free-text wardrobe — "" for
    anyone dressed or dressed by pieces/items.

    :func:`undressed_text` followed by the exposed body-slot fragments
    ("<undressed text>, <exposed fragment>, …"): the image path carries those fragments in the
    person description already (``appearance_suffix``), the LLM prompts
    that name the outfit only did not — they said what is missing and not
    what is there. The clothing description is left out on purpose."""
    if profile is None and character_name:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    profile = profile or {}
    if is_outfit_worn(profile):
        return ""
    out = render_outfit(profile, character_name=character_name)
    if out.get("pieces") or out.get("items"):
        return ""
    parts = [out.get("full") or undressed_text(profile)]
    try:
        from app.core.body_slots import prompt_fragments
        parts += prompt_fragments(character_name, profile=profile)["exposed"]
    except Exception:
        pass
    return ", ".join(p for p in parts if p)


def uncovered_state(character_name: str,
                    profile: Optional[Dict[str, Any]] = None,
                    replacements: Optional[List[Tuple[str, str]]] = None
                    ) -> Tuple[bool, str]:
    """``(wears_nothing, uncovered)`` — what an LLM must know about a body
    nobody covers, for the character itself and for whoever sees it.

    ``uncovered`` is the exposed body-slot fragments of the species packages
    (comma-joined, the state replacements applied like in the person
    description — pass ``replacements`` when the caller already holds them).
    ``wears_nothing`` is true for an undressed free-text wardrobe, and for a
    wardrobe character without a single worn piece — but only when a
    package says something about that bare body (an exposed fragment or an
    ``undressed_prompt``): a species that is never "dressed" (a cat without
    its collar) is not naked in any sense a prompt should mention."""
    if profile is None and character_name:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    profile = profile or {}
    frags: List[str] = []
    try:
        from app.core.body_slots import prompt_fragments
        frags = list(prompt_fragments(character_name, profile=profile)["exposed"])
    except Exception:
        frags = []
    if frags:
        try:
            from app.core.prompt_filters import (apply_image_replacements,
                                                 collect_image_modifiers)
            if replacements is None:
                replacements = collect_image_modifiers(character_name)[0]
            frags = [apply_image_replacements(f, replacements) for f in frags]
        except Exception:
            pass
    if is_free_text_wardrobe(profile):
        nothing = not is_outfit_worn(profile)
    else:
        out = render_outfit(profile, character_name=character_name)
        declared = bool(frags)
        if not declared:
            try:
                from app.core.body_slots import undressed_prompt
                declared = bool(undressed_prompt(profile))
            except Exception:
                declared = False
        # Equipped piece ids count even when one no longer resolves to a
        # name — the slot coverage (is_slot_exposed) counts them too.
        worn = out.get("pieces") or any((profile.get("equipped_pieces") or {}).values())
        nothing = declared and not worn
    return nothing, ", ".join(f for f in frags if f)


def uncovered_summary(character_name: str,
                      profile: Optional[Dict[str, Any]] = None,
                      replacements: Optional[List[Tuple[str, str]]] = None) -> str:
    """One phrase for what is uncovered on a character ("" = nothing): the
    undressed text when nothing is worn, then the exposed fragments — what
    the others see of them ("uncovered: …") and what a package may build on
    (``chat.moment_facts``)."""
    if profile is None and character_name:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    nothing, frags = uncovered_state(character_name, profile, replacements=replacements)
    parts = [undressed_text(profile)] if nothing else []
    if frags:
        parts.append(frags)
    return ", ".join(parts)
