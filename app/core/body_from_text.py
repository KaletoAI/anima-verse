"""Slider values out of a character's description: the body of a temporary NPC without a picture, a mesher or a rigger.

World setting ``npc.body_source`` (``body_source``): with "sliders" a NEW temporary NPC gets its plain body from the
sliders (``body_shape``), with the values read here — ``npc_ops.apply_npc`` writes them once, afterwards they are the
NPC's own like any saved values. Its DRESSED figure stays what it was: one meshed shape made from the profile image and
the outfit text (``base_body._render_dressed_reference``), so face and hair are the portrait's.

Read are gender, age and height (``body_shape``), the body slots where the template has them (build, skin, eyes, hair)
and the English appearance texts. A text is read clause by clause: "heavy" says something about the body only beside a
word for the body, "dark" about the skin only beside "skin". What nothing is said about keeps its start value.
The face and the body skin are ready-made ones (``skin.skin_for``) by gender, age and origin, or by the skin tone when no origin is named.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.core import body_shape

PICTURE, SLIDERS = body_shape.PICTURE, body_shape.SLIDERS

_BODY = r"\b(?:build|built|body|frame|figure|physique|man|woman|person|male|female)\b"
_PART = (r"\b(?:hair|haired|hairstyle|beard|stubble|moustache|mustache|face|faced|nose|jaw|jawline|chin|lips?|mouth|"
         r"cheeks?|cheekbones?|brows?|eyebrows?|eyes?|eyed|ears?|forehead|neck|hands?|fingers?|voice|skin|skinned)\b")

#: (words, weight, muscle, proportions; None = not said). The first hit counts, so the more exact words come first.
_Build = Tuple[str, Optional[float], Optional[float], Optional[float]]
#: Words that speak of the body on their own (in a clause about no other part) ...
_BUILDS: Tuple[_Build, ...] = (
    (r"obese|very fat|morbidly overweight", 1.0, 0.3, 0.3),
    (r"overweight|corpulent|rotund|portly|fat|(?:pot|beer)[- ]?(?:belly|bellied)|paunch(?:y)?", 0.9, 0.35, 0.35),
    (r"burly|brawny|hulking|barrel-?chested|bulky", 0.78, 0.85, 0.45),
    (r"heavy-?set|heavily built|thick-?set|stocky|sturdy|stout|squat", 0.75, 0.6, 0.35),
    (r"chubby|plump|full-?figured|voluptuous|plus-?size", 0.78, 0.35, 0.45),
    (r"curvy|curvaceous", 0.62, 0.42, 0.6),
    (r"very muscular|bodybuilder", 0.65, 1.0, 0.75),
    (r"muscular|well-?muscled", 0.58, 0.9, 0.7),
    (r"athletic|well-?built|toned|(?<!loose )(?<!tight )(?<!close )fit", 0.48, 0.75, 0.75),
    (r"wiry|sinewy|lean", 0.25, 0.65, 0.55),
    (r"emaciated|gaunt|skeletal|scrawny|skinny|bony", 0.06, 0.25, 0.45),
    (r"petite|dainty|delicate", 0.22, 0.32, 0.55),
    (r"lanky|gangly", 0.15, 0.35, 0.6),
    (r"slender|slim|willowy|svelte", 0.25, 0.42, 0.6),
)
#: ... and words that do only beside a word for the body ("heavy build", "a thin man").
_WEAK_BUILDS: Tuple[_Build, ...] = (
    (r"heavy|large|big|broad|massive|solid|thick", 0.72, 0.6, 0.42),
    (r"thin|slight|narrow|small|light", 0.2, 0.35, 0.5),
    (r"strong|powerful", 0.55, 0.8, 0.65),
    (r"soft", 0.62, 0.3, 0.45),
    (r"average|medium|normal|ordinary", 0.5, 0.5, 0.5),
)
#: Single parts, read anywhere in the text: (words, slider, value).
_PARTS: Tuple[Tuple[str, str, float], ...] = (
    (r"(?:broad|wide)[- ]shoulder(?:s|ed)", "measure-shoulder-dist-incr", 0.6),
    (r"(?:narrow|slim|slight)[- ]shoulder(?:s|ed)", "measure-shoulder-dist-incr", -0.5),
    (r"(?:wide|broad|full) hips", "hip-scale-horiz-incr", 0.5),
    (r"narrow (?:hips|waist)", "measure-waist-circ-incr", -0.4),
    (r"(?:pot|beer|big|round) ?-?belly|pot-?bellied|paunch(?:y)?", "stomach-tone-incr", -0.8),
    (r"(?:thick|bull)[- ]neck(?:ed)?", "measure-neck-circ-incr", 0.6),
    (r"(?:big|large|huge) hands", "hand-scale-incr", 0.5),
    (r"long[- ]legs|long-legged", "measure-lowerleg-height-incr", 0.4),
)
#: Skin words before "skin", "skinned" or "complexion": (words, tone, warmth). Dark before brown before light.
_SKINS: Tuple[Tuple[str, float, float], ...] = (
    (r"ebony|black|very dark|deep brown", 0.95, 0.5),
    (r"dark brown|dark", 0.85, 0.5),
    (r"light brown", 0.5, 0.55),
    (r"brown|bronzed?", 0.66, 0.55),
    (r"tan|tanned|sun-?tanned|sun-?burnt|sun-?burned|weathered", 0.45, 0.6),
    (r"olive|golden|honey", 0.38, 0.8),
    (r"medium|beige", 0.3, 0.55),
    (r"very pale|pallid|porcelain|ashen|pale|white", 0.02, 0.35),
    (r"rosy|ruddy|pink", 0.12, 0.1),
    (r"fair|light", 0.1, 0.45),
)
_EYES: Tuple[Tuple[str, str], ...] = (
    (r"dark brown|dark|black", "dark_brown"), (r"hazel|amber|golden", "hazel"), (r"brown", "brown"), (r"green", "green"),
    (r"blue", "blue"), (r"gr[ae]y|silver|steel", "grey"))
#: Hair colour -> eyebrow colour.
_BROWS: Tuple[Tuple[str, str], ...] = (
    (r"black|raven|jet", "black"), (r"gr[ae]y|graying|greying|white|silver|salt-and-pepper", "grey"),
    (r"red|ginger|auburn|copper|strawberry", "red"), (r"dark brown|dark|brunette", "dark_brown"),
    (r"blonde?|fair|golden|platinum|sandy", "blond"), (r"brown|chestnut", "brown"))
_ORIGINS: Tuple[Tuple[str, str], ...] = (
    (r"(?:east |south-?east )?asian|japanese|chinese|korean|vietnamese|thai", "asian"),
    (r"african(?:[- ]american)?|nigerian|kenyan|ethiopian", "african"),
    (r"european|caucasian|nordic|scandinavian|slavic|mediterranean", "caucasian"))


def body_source() -> str:
    """``SLIDERS`` or ``PICTURE``: where the plain body of a new temporary NPC comes from in this world."""
    from app.core import config
    return SLIDERS if str(config.get("npc.body_source", PICTURE) or "").strip().lower() == SLIDERS else PICTURE


def _first(table: Any, text: str, noun: str = "", gap: int = 1) -> Optional[Tuple]:
    """The first row of ``table`` whose words stand in ``text``; with a ``noun``, right before it, else with up to
    ``gap`` words between ("dark blue eyes" are blue, "pale freckled skin" is pale). Such a word is no part of the body and
    no second half of the first ("a light skinned man" and "a broad-shouldered man" say nothing about the build)."""
    tails = ["" if not noun else rf"[- ]{noun}"] + ([rf"(?: (?!{_PART})\w+){{1,{gap}}} {noun}"] if noun else [])
    return next((row for tail in tails for row in table if re.search(rf"\b(?:{row[0]})\b{tail}", text)), None)


def _slot(profile: Dict[str, Any], slot: str, attribute: str) -> str:
    slots = profile.get("body_slots")
    entry = slots.get(slot) if isinstance(slots, dict) else None
    return str((entry or {}).get(attribute) or "").strip().lower() if isinstance(entry, dict) else ""


def _build(clauses: List[str], slot: str) -> Optional[_Build]:
    if slot:
        found = _first(_BUILDS, slot) or _first(_WEAK_BUILDS, slot)
        if found:
            return found
    for clause in clauses:
        clause = re.sub(r"\b(?:not|never|no)\s+(?:(?:too|very|particularly|at all)\s+)?\w+", " ", clause)   # "not fat"
        about_body = re.search(_BODY, clause) is not None
        if re.search(_PART, clause) and not about_body:
            continue
        found = _first(_BUILDS, clause) or (_first(_WEAK_BUILDS, clause, _BODY[2:]) if about_body else None)
        if found:
            return found
    return None


def describe(profile: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """``{phenotypes, details, skin}`` for the description in ``profile`` (module docstring)."""
    from app.core.template_fit import skin as skin_mod
    texts = [str(profile.get(k) or "").lower() for k in ("character_appearance", "face_appearance")]
    hair = str(profile.get("hair_appearance") or "").lower()
    text = ", ".join(t for t in texts if t)
    clauses = [c.strip() for c in re.split(r"[,;.\n]|\band\b|\bwith\b", text) if c.strip()]
    start = body_shape.start_values(profile)
    phenotypes, details = dict(start["phenotypes"]), dict(start["details"])
    build = _build(clauses, _slot(profile, "build", "type"))
    if build:
        phenotypes.update({k: v for k, v in zip(("weight", "muscle", "proportions"), build[1:]) if v is not None})
    for words, slider, value in _PARTS:
        if re.search(rf"\b(?:{words})\b", text):
            details[slider] = value
    origin = _first(_ORIGINS, text)
    if origin:
        phenotypes.update({k: 1.0 if k == origin[1] else 0.0 for _w, k in _ORIGINS})
    skin: Dict[str, Any] = {}
    # between the colour and its noun may stand one more word: "pale freckled skin"
    tone = _first(_SKINS, _slot(profile, "skin", "tone")) or _first(_SKINS, text, r"(?:skin|skinned|complexion)\b(?![- ]tight)")
    if tone:
        skin.update(tone=tone[1], warmth=tone[2])
    eyes = _first(_EYES, _slot(profile, "eyes", "color")) or _first(_EYES, text, r"(?:eyes|eyed)\b")
    if eyes:
        skin["eyes"] = eyes[1]
    brows = (_first(_BROWS, _slot(profile, "hair", "color")) or _first(_BROWS, hair)
             or _first(_BROWS, text, r"(?:hair|haired|beard)\b", gap=2))
    if brows:
        skin["brows"] = brows[1]
    if origin and origin[1] == "african" and not tone:
        skin["tone"] = 0.8
    looks = origin[1] if origin else "african" if skin.get("tone", 0.0) >= 0.6 else "caucasian"
    person = (phenotypes["gender"] >= 0.5, body_shape.age_years(profile) or 30.0, looks)
    for key, kind in (("face", skin_mod.FACES), ("body", skin_mod.BODIES)):
        ready = skin_mod.skin_for(kind, *person)
        if ready:
            skin[key] = ready
    return {"phenotypes": phenotypes, "details": details, "skin": skin}


def entry_for_npc(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The ``body_shape`` entry of a new temporary NPC, None when it gets its body from the picture: the world says so,
    it has a body already chosen, or it is no adult (``body_shape.refusal``)."""
    from app.core.template_fit import shape_body, skin as skin_mod
    if body_source() != SLIDERS or body_shape.stored(profile) or body_shape.refusal(profile):
        return None
    read = describe(profile)
    phenotypes, details = shape_body.clean_values(read["phenotypes"], read["details"])
    return {"source": SLIDERS, "template_id": shape_body.DEFAULT_TEMPLATE, "phenotypes": phenotypes, "details": details,
            "skin": skin_mod.clean(read["skin"])}
