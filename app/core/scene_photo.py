"""Scene photo — the 📷 button in the player UI (plan-chat-photos.md).

Renders ONE image of the current moment from the avatar's point of view:
the prompt is distilled from the recent room conversation (scene_photo
template), references come from the regenerate pipeline (room background +
present characters), and the result lands in the AVATAR's gallery.

Public photos announce a narrator line in the room stream. Secret photos
stay silent unless an observer notices; showing them later can reveal them.
"""
from pathlib import Path
import random
import re
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from app.core.log import get_logger
from app.core.lora_library import LoraNotAllowedError
from app.imagegen.base import MediaGenerationDisabled

logger = get_logger("scene_photo")

# Cap for the transcript lines fed into the prompt distillation.
_TRANSCRIPT_LINES = 12


class PhotoVisible(BaseModel):
    name: str = Field(max_length=200)
    screen_x: float = Field(ge=0, le=1, allow_inf_nan=False)
    screen_y: float = Field(ge=0, le=1, allow_inf_nan=False)
    depth_m: float = Field(ge=0, allow_inf_nan=False)


class PhotoCamera(BaseModel):
    pitch_deg: float = Field(ge=-90, le=90, allow_inf_nan=False)
    height_m: float = Field(ge=0, allow_inf_nan=False)
    fov_deg: float = Field(gt=0, lt=180, allow_inf_nan=False)


class PhotoView(BaseModel):
    visible: List[PhotoVisible] = Field(max_length=128)
    camera: PhotoCamera


#: The screenshot is slot 1 (``input_reference_image_1``; the people follow from slot 2), so the sentence names it by
#: its slot: the edit-prompt normaliser renders ``<ref 1>`` in the backend's dialect (``<Picture 1>``, ``<image1>``,
#: "the first image"; "The image" with one slot). The plain "The reference image" stayed unrewritten with two or more
#: slots, so the model did not know which picture was meant (docs/edit-prompts.md, change plan point 0).
_SCREENSHOT_SENTENCE = (
    "<ref 1> gives only composition, camera angle and poses; "
    "its 3D/CGI look must not be copied.")
#: Every spelling of the sentence a stored prompt may carry (the slot token as any dialect wrote it, the older
#: "The reference image") — ``with_screenshot_sentence`` drops each before it appends the current one once.
_SCREENSHOT_ANY = re.compile(
    r"(?:<ref\s*1>|<picture\s*1>|<image\s*1>|the\s+(?:reference|first)\s+image|the\s+image)"
    r" gives only composition, camera angle and poses; its 3D/CGI look must not be copied\.",
    re.IGNORECASE)
_SCREENSHOT_NEGATIVE = "3d render, cgi, video game screenshot, low poly, plastic skin, game engine"
_CAMERA_HOLDER = re.compile(r"\bselfie\b|\btaken\s+by\b", re.IGNORECASE)


def without_screenshot_sentence(prompt: str) -> str:
    """``prompt`` without the screenshot sentence in any spelling (``_SCREENSHOT_ANY``) — the form a re-render starts
    from (``image_regenerate``); prompts without it come back byte-identical."""
    if not prompt or not _SCREENSHOT_ANY.search(prompt):
        return prompt
    return re.sub(r"\n{3,}", "\n\n", _SCREENSHOT_ANY.sub("", prompt)).strip()


def with_screenshot_sentence(prompt: str) -> str:
    """``prompt`` with the screenshot sentence (``_SCREENSHOT_SENTENCE``) once at its end: every earlier copy, in any
    spelling (``_SCREENSHOT_ANY``), is removed first — a regenerate of a stored prompt never carries it twice.
    ``image_regenerate`` adds it per render, only when slot 1 really holds the screenshot."""
    return f"{_SCREENSHOT_ANY.sub('', prompt or '').strip()}\n{_SCREENSHOT_SENTENCE}".strip()


#: Below this lens height (metres over the floor) the camera is called low. Only a LOW value is put into words: the
#: clients measure from the floor under the lens, and where they cannot find it they fall back to the terrain — on an
#: upper storey that turns eye height into several metres (4.56 m on storey 1 of a 2.67 m storey, 2026-11-25). A
#: wrong fallback only ever makes the number larger, so "low" stays true; "high" is left to the pitch, which the
#: client measures without a floor.
_LOW_CAMERA_M = 1.0


def _view_framing(view: PhotoView, visible: List[PhotoVisible]) -> str:
    """Translate client geometry into framing words, never into world facts or raw numbers — an LLM copies a
    number like "4.5576 m above ground" verbatim into the image prompt, where it means nothing to the image model."""
    camera = view.camera
    angle = ("from above" if camera.pitch_deg < -20 else
             "from below" if camera.pitch_deg > 15 else "at eye level")
    shot = "wide view" if camera.fov_deg >= 60 else "close view"
    low = ", low camera close to the floor" if camera.height_m < _LOW_CAMERA_M else ""
    parts = ["Photograph from an unseen photographer at the given angle.",
             f"Camera {angle}, {shot}{low}."]
    depths = [person.depth_m for person in visible]
    nearest, farthest = (min(depths), max(depths)) if depths else (0, 0)
    midpoint = (nearest + farthest) / 2
    for person in visible:
        side = ("left" if person.screen_x < 1 / 3 else
                "right" if person.screen_x >= 2 / 3 else "centre")
        layer = ""
        if nearest != farthest:
            layer = ", front" if person.depth_m < midpoint else ", back" if person.depth_m > midpoint else ""
        parts.append(f"{person.name}: {side}{layer}.")
    if not visible:
        parts.append("No people in the frame.")
    return " ".join(parts)


def _room_transcript(avatar: str, loc: str, room: str) -> str:
    from app.models import perception_store
    lines: List[str] = []
    for r in perception_store.get_character_room_stream(avatar, loc, room, 20):
        sp = ((r.get("meta") or {}).get("speaker") or "").strip()
        txt = (r.get("content") or "").strip()
        if not sp or not txt:
            continue
        lines.append(f"{sp}: {txt}")
    return "\n".join(lines[-_TRANSCRIPT_LINES:])


def _person_descriptions(subjects: List[str], *, outfit: bool = True) -> str:
    """Text block with appearance + worn outfit per person in the frame.

    The reference image alone is often not enough (identity only) — the
    prompt must carry the description too, same semantics as everywhere
    else: reference = appearance aid, outfit/pose live in the text.
    ``outfit=False`` leaves the CURRENT outfit out — for a re-render of an
    older photo, whose people keep the references of that moment."""
    from app.core.scene_render import _appearance_text
    from app.core.outfit_renderer import render_outfit
    parts = []
    for n in subjects:
        bits = []
        try:
            a = _appearance_text(n)
            if a:
                bits.append(a)
        except Exception:
            pass
        if outfit:
            try:
                worn = (render_outfit(character_name=n) or {}).get("full") or ""
                if worn:
                    bits.append(worn)
            except Exception:
                pass
        parts.append(f"{n}" + (f" ({'; '.join(bits)})" if bits else ""))
    return "People in the frame: " + "; ".join(parts)


def _outfit_clauses(subjects: List[str]) -> str:
    """The simple form's only words about people (Magic Prompt on): one short "X is wearing …." per person in the
    frame. A person reference supplies appearance only — what someone wears NOW stays in the text (AGENTS.md)."""
    from app.core.outfit_renderer import render_outfit
    lines = []
    for n in subjects:
        try:
            worn = (render_outfit(character_name=n) or {}).get("full") or ""
        except Exception:
            worn = ""
        if worn:
            lines.append(f"{n} is wearing {worn.rstrip('.')}.")
    return " ".join(lines)


#: What each slotted picture is for, in the simple form (Magic Prompt on): one sentence per picture, always saying
#: what to take from it. Keyed by the slot role (``reference_roles``); ``{n}`` is the slot, ``{label}`` its label.
_REF_SENTENCES = {
    "composition": ("<ref {n}> is a screenshot of the scene: take the composition, camera angle and poses from it, "
                    "not its 3D look."),
    "identity": "<ref {n}> is {label}: keep face, hair and body exactly.",
    "room": "<ref {n}> is the room: use it as the place.",
    "item": "<ref {n}> is the {label}: show this object as it is.",
}
_REF_FALLBACK = "<ref {n}> is {label}: use it as a reference for {label}."


def with_ref_sentences(prompt: str, roles: Dict[str, Dict[str, str]]) -> str:
    """The simple form's slot lines: ``prompt`` (token-free) followed by one sentence per slotted picture in slot order
    (``_REF_SENTENCES``), written with the ``<ref N>`` token so the dialect normaliser renders it per backend. Every
    slot gets its sentence — a picture the text says nothing about is a picture the model guesses at."""
    from app.imagegen.edit_prompt import _slot_number
    lines = []
    for key, role in sorted((roles or {}).items(), key=lambda kv: _slot_number(kv[0])):
        n = _slot_number(key)
        if not n:
            continue
        kind = str((role or {}).get("role") or "")
        label = str((role or {}).get("label") or "").strip() or "this picture"
        lines.append(_REF_SENTENCES.get(kind, _REF_FALLBACK).format(n=n, label=label))
    return "\n".join(p for p in [(prompt or "").strip(), *lines] if p)


def simple_tool_prompt(prompt_text: str, subjects: List[str]) -> str:
    """The simple form of a TakePhoto / chat photo when Magic Prompt renders it: the tool's own words, then one
    "X is wearing …." per person in the frame — no LLM rewrite, no character blocks; the hub's Magic Prompt writes
    the rest. The reference sentences follow once the slots are known (``with_ref_sentences``)."""
    return " ".join(p for p in ((prompt_text or "").strip(), _outfit_clauses(list(subjects or []))) if p)


def _photo_route(avatar: str) -> Dict[str, Any]:
    """What the "photo" occasion resolves to for ``avatar`` right now (``explain_occasion``; never probes, never
    rotates), or {} when the lookup fails."""
    from app.imagegen.routing import explain_occasion
    try:
        return explain_occasion("photo", character=avatar) or {}
    except Exception as e:  # noqa: BLE001 — no route is no preselection
        logger.debug("scene photo: photo routing lookup failed: %s", e)
        return {}


def photo_magic_preset(avatar: str) -> Dict[str, bool]:
    """The Magic Prompt preset of the "photo" occasion for ``avatar`` right now (its resolved routing entry):
    ``{supported, default}``."""
    from app.imagegen import magic_prompt
    return magic_prompt.preset_of(_photo_route(avatar))


def _simple_form(avatar: str, magic_prompt: Optional[bool]) -> bool:
    """Whether a photo prompt takes the simple form: the dialog's choice when it made one, else the preset."""
    if magic_prompt is not None:
        return bool(magic_prompt)
    preset = photo_magic_preset(avatar)
    return bool(preset["supported"] and preset["default"])


def _pairs_among(names: List[str]) -> List[tuple]:
    """The running pair interactions INSIDE this set of names, each once, as
    ``(a, b, pose_key)`` in the order the names come in.

    A pair pose describes ONE event between two people. Listed per person it
    turns into two people striking the same pose side by side — the very
    thing the image pipeline gets wrong when it only ever sees one character
    (``expression_regen`` skips partner poses for exactly that reason). Here
    both are in the frame on purpose, so the event is named once.
    """
    from app.core.interaction_engine import get_interaction, partner_of
    seen = set()
    out: List[tuple] = []
    for name in names:
        inter = get_interaction(name)
        if not inter:
            continue
        partner = partner_of(inter, name)
        if partner not in names:
            continue
        pair = tuple(sorted((name, partner)))
        if pair in seen:
            continue
        seen.add(pair)
        out.append((name, partner, str(inter.get("pose_key") or "")))
    return out


def _people_line(names: List[str], pairs: List[tuple], hint_of: Callable[[str], str], *,
                 free_camera: bool = False) -> str:
    """The people of the frame and what they do, from the state poses: a running pair as ONE shared action
    ("A and B (pose together)"), everyone else with their own pose hint ("C (hint)", or just the name)."""
    parts = []
    paired = {n for a, b, _ in pairs for n in (a, b)}
    for a, b, pose in pairs:
        parts.append(f"{a} and {b} ({pose} together)" if pose else f"{a} and {b} together")
    for n in names:
        if n in paired:
            continue
        hint = hint_of(n) or ""
        if free_camera and _CAMERA_HOLDER.search(hint):
            hint = ""
        parts.append(f"{n} ({hint})" if hint else n)
    return "; ".join(parts)


def _mentions(text: str, name: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text or "") is not None


def with_subjects(prompt: str, subjects: List[str], pairs: List[tuple], *,
                  hint_of: Callable[[str], str], describe: Callable[[List[str]], str]) -> str:
    """``prompt`` with every person of the frame in it. A prompt from the dialog may have lost people (an LLM
    rewrite, a hand edit): each subject it does not name comes back with what they do (``_people_line``) IN FRONT —
    the people lead the prompt, the room stays the setting that ``regenerate_image`` appends — and their
    appearance/outfit (``describe``) at the end, the place ``prepare_scene_photo`` puts it. A pair in which one
    partner is still named comes back whole, so the shared action is not split. Names already in the prompt are
    left alone; a prompt naming everyone comes back byte-identical."""
    missing = [n for n in subjects if not _mentions(prompt, n)]
    if not missing:
        return prompt
    gone = set(missing)
    pairs_back = [p for p in pairs if p[0] in gone or p[1] in gone]
    back = list(dict.fromkeys([n for n in missing]
                              + [n for p in pairs_back for n in p[:2]]))
    back = [n for n in subjects if n in back]
    logger.warning("scene photo: the prompt does not name %s — they are put back", ", ".join(missing))
    lead = "In the picture: " + _people_line(back, pairs_back, hint_of) + "."
    desc = describe(missing)
    return "\n".join(p for p in (lead, (prompt or "").strip(), desc) if p)


def with_photo_subjects(prompt: str, meta: Dict[str, Any], character_names: Any = None) -> str:
    """The regenerate side of the safety net in ``take_scene_photo``: a stored or dialog prompt of a SCENE PHOTO
    (``meta["scene_photo"]``) gets every subject back that it does not name (``with_subjects``). The subjects are
    the dialog's character selection when it sent one, otherwise the ``photo_subjects`` the photo recorded at the
    shutter (``take_scene_photo`` writes them; a ``create_new`` variant inherits the source's meta). Anything else
    — no scene photo, no recorded subjects — comes back byte-identical.

    Unlike the shutter, a re-render belongs to an EARLIER moment: its people keep the reference images of that
    moment (the gallery regenerate passes its source references on), so the current pose, pair interaction and
    outfit are not put in — only the names and their appearance."""
    meta = meta or {}
    if not meta.get("scene_photo"):
        return prompt
    recorded = meta.get("photo_subjects")
    if character_names is not None:
        subjects = [str(n) for n in character_names if n]
    elif isinstance(recorded, list):
        subjects = [str(n) for n in recorded if n]
    else:
        return prompt
    if not subjects:
        return prompt
    return with_subjects(prompt, subjects, [], hint_of=lambda _n: "",
                         describe=lambda names: _person_descriptions(names, outfit=False))


def prepare_scene_photo(avatar: str, view: Optional[dict] = None, *,
                        snapshot: Optional[dict] = None,
                        magic_prompt: Optional[bool] = None) -> Dict[str, Any]:
    """Builds the photo prompt (chat-context distillation + person
    descriptions) WITHOUT generating — feeds the image-gen dialog.

    With Magic Prompt (``magic_prompt``, else the "photo" entry's switch) the
    prompt takes the SIMPLE form: the moment in one or two sentences plus one
    "is wearing" clause per person — no framing sentence, no appearance block,
    no pose lead; the image service writes the rest, and the render adds one
    sentence per slotted picture (``with_ref_sentences``)."""
    from app.models.character import (get_character_current_location,
                                      get_character_current_room)
    from app.core.room_entry import characters_in_room

    if snapshot is not None:
        loc, room = snapshot["location"], snapshot["room"]
        present, subjects = snapshot["present"], snapshot["subjects"]
    else:
        loc = get_character_current_location(avatar) or ""
        room = get_character_current_room(avatar) or ""
        if not loc:
            return {"ok": False, "error": "Avatar has no location."}

        present = [c for c in (characters_in_room(loc, room) or [])
                   if c != avatar]
        # The photographer stays behind the camera — unless they are part of
        # what there is to photograph. In a running pair the avatar is a
        # participant, and a photo of the moment that leaves out one half of it
        # is the wrong photo. The template flips to its selfie wording on its
        # own once the photographer is among the subjects.
        from app.core.interaction_engine import get_interaction
        if present and get_interaction(avatar):
            subjects = present + [avatar]
        else:
            # Alone in the room -> selfie.
            subjects = present or [avatar]
    framing = ""
    if view is not None:
        parsed_view = PhotoView.model_validate(view)
        # The server owns presence; the client only owns framing.
        allowed = set(present + [avatar])
        seen = set()
        visible = []
        for person in parsed_view.visible:
            if person.name in allowed and person.name not in seen:
                seen.add(person.name)
                visible.append(person)
        subjects = [person.name for person in visible]
        present = list(subjects)
        framing = _view_framing(parsed_view, visible)
    pairs = _pairs_among(subjects)
    from app.imagegen import magic_prompt as _magic
    route = _photo_route(avatar)
    preset = _magic.preset_of(route)
    simple = bool(magic_prompt) if magic_prompt is not None else bool(preset["supported"] and preset["default"])

    transcript = (snapshot["transcript"] if snapshot is not None
                  else _room_transcript(avatar, loc, room))

    # Prompt distillation via LLM; deterministic fallback from state poses.
    prompt = ""
    if transcript:
        try:
            from app.core.prompt_templates import render_task
            from app.core.llm_router import llm_call
            from app.core.llm_queue import Priority
            sys_p, user_p = render_task(
                "scene_photo",
                photographer=avatar,
                subjects=", ".join(subjects),
                pairs="; ".join(f"{a} and {b} are {pose} together"
                                for a, b, pose in pairs),
                transcript=transcript, framing=framing, simple=simple)
            resp = llm_call(task="image_prompt", system_prompt=sys_p,
                            user_prompt=user_p, agent_name=avatar,
                            priority=Priority.HIGH, label="scene-photo prepare")
            prompt = (getattr(resp, "content", "") or "").strip().strip('"')
            from app.imagegen.prompt_guard import is_prompt_refusal
            # Distillation intentionally compresses conversation. Reject only
            # extreme truncation (at most 40 chars), not a valid short summary.
            if is_prompt_refusal(prompt, transcript[:400], min_length_ratio=0.1):
                logger.warning("Scene photo prompt is a refusal or too short — using deterministic poses")
                prompt = ""
            elif framing and _CAMERA_HOLDER.search(prompt):
                logger.warning("Scene photo prompt contradicts the free camera — using deterministic poses")
                prompt = ""
        except Exception as e:
            logger.warning("scene photo prompt distillation failed: %s", e)
    if simple:
        if not prompt:
            prompt = (f"A candid photo of {_people_line(subjects, pairs, lambda _n: '')}."
                      if subjects else "A candid photo of the place.")
        clauses = _outfit_clauses(subjects) if subjects else ""
        if clauses:
            prompt = f"{prompt}\n{clauses}"
    else:
        if not prompt:
            from app.core.scene_render import _pose_hint
            prompt = ("Candid photograph of the current moment: "
                      + _people_line(subjects, pairs, _pose_hint, free_camera=bool(framing)))

        if framing:
            prompt = f"{prompt}\n{framing}"

        desc = _person_descriptions(subjects) if subjects else ""
        if desc:
            prompt = f"{prompt}\n{desc}"

    # The dialog's preselection: the backend the "photo" occasion resolves
    # to for this avatar right now (never probes, never rotates).
    default_backend = route.get("resolved") or ""
    return {"ok": True, "prompt": prompt, "subjects": subjects,
            "present": present, "location": loc, "room": room,
            "default_backend": default_backend,
            "magic_prompt": preset, "simple": simple}


def take_scene_photo(avatar: str,
                     prompt: str = "",
                     backend_name: str = "",
                     loras: Any = None,
                     negative_prompt: str = "",
                     character_names: Any = None,
                     use_room: bool = True,
                     pose_check: Optional[bool] = None,
                     magic_prompt: Optional[bool] = None,
                     reference_image_id: str = "",
                     user_id: str = "",
                     secret: bool = False,
                     rng: Optional[Callable[[], float]] = None,
                     snapshot: Optional[dict] = None) -> Dict[str, Any]:
    """Synchronous — the caller (route) runs it in a worker thread.

    Without overrides it prepares everything itself (one-click path);
    the image-gen dialog passes prompt/backend/LoRAs/negative explicitly."""
    if snapshot is not None:
        source_path = snapshot["source_path"]
        loc, room, subjects = snapshot["location"], snapshot["room"], snapshot["subjects"]
        if not prompt:
            prompt = prepare_scene_photo(avatar, snapshot=snapshot, magic_prompt=magic_prompt)["prompt"]
    else:
        source_path = ""
        if reference_image_id:
            from app.core.chat_ops import resolve_owned_chat_upload_path
            source_path = str(resolve_owned_chat_upload_path(reference_image_id, user_id))
        prep = prepare_scene_photo(avatar, magic_prompt=magic_prompt)
        if not prep.get("ok"):
            return prep
        loc, room = prep["location"], prep["room"]
        subjects = (list(character_names) if character_names or (source_path and character_names == [])
                    else prep["subjects"])
        from app.core.room_entry import characters_in_room
        from app.core.scene_photo_watch import discovery_chance, discover_photo
        present = list(dict.fromkeys(characters_in_room(loc, room) or []))
        subjects = list(dict.fromkeys(n for n in subjects if n in present))
        # Snapshot attention at the shutter, before potentially slow generation.
        chances = [(n, discovery_chance(n, depicted=n in subjects)) for n in present
                   if n != avatar] if secret and room else []
        if not prompt:
            prompt = prep["prompt"]

    # Everyone in the frame must reach the image prompt with what they do, whatever happened to the dialog's
    # text on the way (2026-11-25: an LLM refusal, then a rewrite of it, left only the room).
    # In the simple form (Magic Prompt) a missing person comes back by name and pose only — no appearance block.
    from app.core.scene_render import _pose_hint
    simple = _simple_form(avatar, magic_prompt)
    prompt = with_subjects(prompt, subjects, _pairs_among(subjects),
                           hint_of=_pose_hint,
                           describe=(lambda _names: "") if simple else _person_descriptions)

    # The screenshot sentence is added by regenerate_image, per backend, only when slot 1 holds the screenshot.

    # Only a backend the user PICKED is explicit. The dialog's preselection
    # (prep["default_backend"]) is display only — the one-click photo runs on
    # the "photo" chain and keeps its fallback.
    backend_name = (backend_name or "").strip()

    from app.models.character import get_character_images_dir
    out_dir = get_character_images_dir(avatar)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path = str(out_dir / f"{avatar}_photo.png")

    from app.skills.image_regenerate import regenerate_image
    try:
        ok, final_prompt, actual_path = regenerate_image(
            character_name=avatar,
            output_path=output_path,
            original_prompt=prompt,
            backend_name=backend_name,
            loras=(list(loras) if loras else None),
            character_names=subjects,
            room_id=room,
            location_id=loc,
            negative_prompt_override=(negative_prompt or "").strip(),
            create_new=True,
            use_room=bool(use_room),
            occasion="photo",
            pose_check=pose_check,
            magic_prompt=magic_prompt,
            **({"use_source_as_reference": True, "source_image_path": source_path,
                "negative_prompt_extra": _SCREENSHOT_NEGATIVE} if source_path else {}))
    except (MediaGenerationDisabled, LoraNotAllowedError):
        # Refusals, not failed renders: the world's master switch (the route
        # maps it to a 409) and an explicitly picked LoRA the library does
        # not associate with the picked backend (400) — both verbatim.
        raise
    except Exception as e:
        logger.error("scene photo generation failed: %s", e)
        return {"ok": False, "error": str(e)}
    if not ok:
        return {"ok": False, "error": "Generation failed."}

    filename = Path(actual_path).name
    from app.models.character import add_character_image_metadata
    source_meta = {}
    if source_path:
        from app.core.screenshot_sources import store_screenshot_source
        source_meta["screenshot_source"] = store_screenshot_source(avatar, filename, Path(source_path))
    add_character_image_metadata(avatar, filename, {
        "scene_photo": True, "secret": secret, "photo_subjects": subjects,
        **source_meta,
        **({"photo_id": snapshot["photo_id"]} if snapshot is not None else {})})
    if reference_image_id:
        from app.core.chat_ops import delete_screenshot_upload
        try:
            delete_screenshot_upload(reference_image_id, user_id)
        except OSError as exc:
            # The generated gallery image is already safe; daily cleanup can retry.
            logger.warning("scene photo input cleanup failed: %s", exc)
    discovered_by = list(snapshot["discovered_by"]) if snapshot is not None else []
    if secret and snapshot is None:
        roll = rng if rng is not None else random.random
        for watcher, chance in chances:
            if chance > 0 and roll() < chance and discover_photo(
                    avatar, filename, subjects, watcher, loc, room):
                discovered_by.append(watcher)
    if secret:
        return {"ok": True, "filename": filename, "character": avatar,
                "url": f"/characters/{avatar}/images/{filename}",
                "prompt": final_prompt, "discovered_by": discovered_by}
    logger.info("scene photo: %s (%d subjects, prompt: %s)",
                filename, len(subjects), final_prompt[:100])

    # Unified direct-action flow (announce_action): narrator line into the
    # room stream + chime reactions via the loop — NPCs notice the photo
    # being taken and can react. The image_url meta renders the photo
    # inline in the scene view.
    from app.core.i18n import t
    from app.core.perception import announce_action
    from app.models.character import get_character_language
    _lang = get_character_language(avatar) or "de"
    # Who is in the picture, not who is in the room: the dialog may have
    # deselected people, and in a pair the avatar photographs itself along
    # with its partner.
    _others = [n for n in subjects if n != avatar]
    if not subjects:
        _line = t("{actor} takes a photo of the surroundings.", _lang).format(actor=avatar)
    elif not _others:
        _line = t("{actor} takes a selfie.", _lang).format(actor=avatar)
    elif avatar in subjects:
        _line = t("{actor} holds up the camera and takes a photo of "
                  "themselves with {others}.", _lang).format(
            actor=avatar, others=", ".join(_others))
    else:
        _line = t("{actor} holds up the camera and takes a photo of "
                  "{others}.", _lang).format(
            actor=avatar, others=", ".join(_others))
    announce_action(avatar, _line, source="scene_photo",
                    perception_meta={"image_url":
                                     f"/characters/{avatar}/images/{filename}"},
                    **({"location_id": loc, "room_id": room} if snapshot is not None else {}))

    return {"ok": True, "filename": filename, "character": avatar,
            "url": f"/characters/{avatar}/images/{filename}",
            "prompt": final_prompt, "discovered_by": []}


def resolve_scene_photo(avatar: str, filename: str) -> str:
    """Resolve only this avatar's own generated photo, with path containment."""
    from fastapi import HTTPException
    from app.models.character import get_character_images_dir
    from app.core.upload_limits import ensure_image, max_upload_bytes
    if not filename or Path(filename).name != filename or "\\" in filename or "\x00" in filename:
        raise HTTPException(status_code=404, detail="Photo not found")
    root = get_character_images_dir(avatar).resolve()
    path = (root / filename).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Photo not found")
    limit = max_upload_bytes()
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(status_code=413, detail="Photo too large")
    ensure_image(content, filename=filename, what="photo")
    return f"/characters/{avatar}/images/{filename}"
