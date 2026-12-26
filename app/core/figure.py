"""One figure, one mode per worn piece — the pure resolver (plan
``docs/superpowers/plans/2026-11-12-unified-worn-pieces.md`` Task 4; spec
``docs/superpowers/specs/2026-11-12-unified-worn-pieces-design.md``,
builder-check ruling 1).

Every worn outfit piece has the item mode ``garment_set.mesh_mode_of``:
``in_body`` (meshed as part of the body), ``own_mesh`` / ``shell`` /
``template`` (its own garment mesh, fitted or draped on top) or
``accessory`` (built on the CPU from the plain body). Nothing is painted
onto the body's texture (A224 removed that mode). A figure is built from
two keys:

- the SHAPE key (``shape_key``): the body mesh, keyed by the in-body set.
  With nothing in the body the shape IS the base (``bsig``). Otherwise ``"ob"``
  + 8 hex over ``shape_inputs`` (the prefix and regex of
  ``base_body.OUTFIT_BODY_RE``, so the outfit body folders, collision and
  ``model3d`` keep working). Own-mesh pieces and accessories never enter it.
- the TEXTURE key (``texture_key``): the plain body's own skin texture
  (``base_body.texture_signature`` of ``base_body.skin_texture_inputs`` —
  byte-identical to the key a figure with nothing on its texture had before
  A224), ``""`` on a meshed shape.

A free-text wardrobe (a temporary NPC: ``outfit_description`` + ``outfit_worn``, no
outfit items; Ruling A13b) has no pieces at all: DRESSED it stands on ONE meshed
shape made from its outfit text (``WornSets.free_text``, ``Figure.free_text`` —
the in-body path with the text as the only "piece"), UNDRESSED on the plain body.

Pure and read-only: no locks, no writes, no hub. Off the base-body pipeline
(animals: the whole-outfit model) every worn piece is in
``off_pipeline`` (``garment_set.worn_garments`` ignores the modes there), so
the shape is the plain one. On the pipeline a worn piece without a 3D form —
a worn item that is no outfit piece, an accessory whose kind is not built —
is left out (``WornSets.unformed``).

Stored shapes (Task 5): a meshed shape is stored as an outfit body under its
shape key (``base_body.outfit_body_path``); its sidecars carry the parent
record ``outfit_body`` = ``{body_id, shape_key (== body_id), version
(SHAPE_VERSION), shape_inputs, base_signature, base_variant, built_for, views,
used_views, view_guard, view_warnings}``. ``stored_shape`` judges one;
``predicted_keys`` is what the artefact GC asks per live outfit. Bodies stored
under the old texture-keyed ids are re-keyed once at boot
(``figure_migration.rekey_bodies_once``) or left stale.

What is stored (Task 10, Ruling 5a): ``stored`` lists every stored shape and
texture body with the artefact graph's verdict; ``delete_stored`` is the
Figure tab's explicit Delete of one of them (never one an outfit would be
built on now). ``stored_unneeded`` is the subset an automatic collect keeps
although nothing predicts it.
"""
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

#: Bumped when a shape is meshed differently for the same inputs.
SHAPE_VERSION = 2
#: ``Figure.left_out`` of a worn piece on the pipeline that has no 3D form (a worn item that is no outfit piece).
NO_FORM = "No 3D form"
#: The key of a free-text wardrobe (Ruling A13b) in ``Figure.left_out`` and in the pending-change rows — the
#: outfit text is the meshed shape's only "piece". Never an item id: never passed to ``get_item``.
FREE_TEXT_KEY = "outfit_text"
#: The display name of ``FREE_TEXT_KEY`` (pending rows, labels).
FREE_TEXT_NAME = "Outfit (text)"


@dataclass(frozen=True)
class WornSets:
    """The worn pieces of a character split by mode (``worn_sets``)."""
    in_body: Tuple[str, ...]      # sorted item ids, mode in_body
    off_pipeline: Tuple[str, ...]  # sorted, every worn piece of a character off the base-body pipeline
    own: Dict[str, str]           # item id -> "clothing" | "footwear" (mode own_mesh)
    hair_in_body: bool            # garment_hair.hair_in_body: the worn hairstyle's mode is ``body``
    hair_item: str                # worn HairDeck or HAAR hairstyle id (a grafted hair mesh), "" otherwise
    #: The worn ``{slot: item id}`` the sets were resolved from — the dress
    #: texts of ``shape_inputs`` / ``texture_key`` are composed from it.
    pieces: Dict[str, str] = field(default_factory=dict)
    #: Sorted worn closable item ids worn OPEN, any mode (plan Task 11a,
    #: ``outfit_options.piece_states``) — "worn open" in their dress text, so
    #: an open in-body piece has its own shape key; all closed keys every text
    #: as before (D-A1).
    open: Tuple[str, ...] = ()
    #: Sorted worn pieces in mode ``template`` (Ruling A138) — also in ``own`` (kind ``clothing``): a draped
    #: template is grafted like an own mesh; this names which of them are templates.
    template: Tuple[str, ...] = ()
    #: Sorted worn pieces in mode ``accessory`` (Ruling A118) whose kind is built: made on the CPU from the plain
    #: body and grafted; never in ``own`` (no garment chain), never in the body shape.
    accessory: Tuple[str, ...] = ()
    #: Worn pieces on the pipeline without a 3D form (item -> reason): a worn item that is no outfit piece
    #: (``NO_FORM``), an accessory whose kind is not chosen or not built (``accessory_build`` reason). Left out.
    unformed: Dict[str, str] = field(default_factory=dict)
    #: Ruling A13b: a DRESSED free-text wardrobe (``is_dressed_free_text``) on the pipeline — its outfit text is
    #: meshed into the body shape like an in-body piece (``shape_key``).
    free_text: bool = False


def is_dressed_free_text(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> bool:
    """Whether the character's figure stands on its free-text shape (Ruling A13b): a free-text wardrobe
    of a temporary NPC (``outfit_renderer.is_free_text_npc``), dressed (``is_outfit_worn``), with a non-empty
    ``outfit_description`` and on the pipeline. Structured leftovers (``equipped_pieces``) do not count — the
    text is what it wears (``render_outfit`` drops them, and so does :func:`worn_sets`)."""
    from app.core import base_body
    from app.core.outfit_renderer import is_free_text_npc, is_outfit_worn
    profile = _profile_of(character_name, profile)
    if not is_free_text_npc(profile) or not is_outfit_worn(profile):
        return False
    if not str(profile.get("outfit_description") or "").strip():
        return False
    return base_body.is_base_pipeline(character_name, profile=profile)


def needs_plain_body(fig: "Figure") -> bool:
    """Whether the figure ``fig`` is made from or shown on the plain body. False only for a dressed temporary NPC (a
    free-text shape without any piece put onto it): its shape is meshed from its dressed picture, which is made from
    the profile image, so the plain body is built once the NPC undresses (owner's decision, review 2026-12-25)."""
    return not (fig.free_text and not is_plain(fig.shape)
                and not (fig.own or fig.template or fig.accessory or fig.hair == HAIR_HAIRDECK))


def _open_map(open_ids) -> Dict[str, str]:
    """``{item_id: "open"}`` of a set of open ids (the shape ``outfit_options`` stores)."""
    from app.core.outfit_options import OPEN
    return {str(i): OPEN for i in open_ids or ()}


def _profile_of(character_name: str, profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if profile is not None:
        return profile
    from app.models.character import get_character_profile
    return get_character_profile(character_name) or {}


def _canonical(data: Dict[str, Any]) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def worn_sets(character_name: str, *, pieces: Optional[Dict[str, str]] = None,
              profile: Optional[Dict[str, Any]] = None,
              piece_state: Optional[Dict[str, str]] = None) -> WornSets:
    """The worn pieces of ``pieces`` (``{slot: item id}``, default: the
    profile's ``equipped_pieces``) by mode. A multi-slot piece counts once.
    Own-mesh pieces are the worn garments (``garment_set.worn_garments``,
    empty off the pipeline) among ``pieces``; templates, accessories and
    in-body pieces need the pipeline as well. Off the pipeline every worn
    piece is in ``off_pipeline``; on it a worn piece without a 3D form is in
    ``unformed`` (class docstring). ``hair_item``: the worn hairstyle when it is HairDeck
    or HAAR hair (a grafted hair mesh), else ``""``. ``open``: the worn closable pieces worn open —
    ``piece_state`` (``{item_id: "open"}``), None → the profile's
    (``outfit_options.piece_states``)."""
    from app.core import base_body, garment_hair, garment_set
    from app.core.outfit_options import OPEN, piece_states
    from app.models.inventory import get_item
    profile = _profile_of(character_name, profile)
    from app.core.outfit_renderer import is_free_text_npc
    if is_free_text_npc(profile):
        pieces = {}   # Ruling A13b: the text is what it wears — structured leftovers are neither rendered nor built
    elif pieces is None:
        pieces = profile.get("equipped_pieces") or {}
    worn = {str(slot): str(iid).strip() for slot, iid in (pieces or {}).items() if iid and str(iid).strip()}
    ids = set(worn.values())
    own: Dict[str, str] = {}
    for item_id in garment_set.worn_garments(character_name, profile=profile, pieces=worn):
        kind = garment_set.garment_kind_of(get_item(item_id))
        if item_id in ids and kind in garment_set.OWN_MESH_PIECE_KINDS:
            own[item_id] = kind
    pipeline = bool(own) or base_body.is_base_pipeline(character_name, profile=profile)
    template = sorted(i for i in ids - set(own)
                      if pipeline and garment_set.mesh_mode_of(get_item(i)) == garment_set.TEMPLATE)
    # owner ruling 2 (round 2026-11-25): a bra under a worn top with cups is hidden — left out of both figures with
    # the reason, never draped, never a lower layer or a collider of anything (``garment_template.hidden_by_cups``)
    from app.core import garment_template
    hidden = garment_template.hidden_by_cups(template)
    template = [i for i in template if i not in hidden]
    own.update({item_id: garment_set.CLOTHING for item_id in template})
    # Spec § 6 (A216 review M2, A224): an accessory that can never be built as it stands — no kind chosen, or a kind
    # of a later phase — is left out with the reason; one that is merely not built yet is left off until its Build.
    from app.core import accessory_build, accessory_spec
    accessory: List[str] = []
    in_body: List[str] = []
    off: List[str] = []
    unformed: Dict[str, str] = {}
    unformed.update({item_id: garment_template.HIDDEN_BY_CUPS for item_id in hidden})
    for item_id in sorted(ids - set(own) - set(hidden)):
        item = get_item(item_id)
        mode = garment_set.mesh_mode_of(item)
        if not pipeline:
            off.append(item_id)
        elif mode is None:
            unformed[item_id] = NO_FORM
        elif mode == garment_set.ACCESSORY:
            if accessory_spec.buildable(item):
                accessory.append(item_id)
            else:
                unformed[item_id] = accessory_build.accessory_state(character_name, item_id, profile=profile,
                                                                    item=item or {})["reason"]
        else:
            in_body.append(item_id)
    mode = garment_hair.hair_mode(character_name, profile=profile)
    state = piece_states(profile, worn) if piece_state is None else (piece_state or {})
    opened = sorted(i for i in ids if state.get(i) == OPEN and garment_set.closable_of(get_item(i)))
    free_text = pipeline and is_dressed_free_text(character_name, profile=profile)
    return WornSets(in_body=tuple(in_body), off_pipeline=tuple(off), own=dict(sorted(own.items())),
                    hair_in_body=mode == garment_hair.BODY_MODE,
                    hair_item=(garment_hair.worn_hair_id(character_name, profile)
                               if mode in garment_hair.FITTED_MODES else ""),
                    pieces=dict(worn), open=tuple(opened),
                    template=tuple(template), accessory=tuple(accessory), unformed=unformed, free_text=free_text)


def _dress_texts(character_name: str, sets: WornSets, *, left_out, items: Optional[list],
                 profile: Dict[str, Any]) -> Dict[str, str]:
    """``{view: dress text}`` of every dressed view with ``left_out`` left
    out of the pieces (``base_body.dress_text(mesh_items=…)``)."""
    from app.core import base_body
    meshed = sorted({str(i) for i in left_out})
    return {view: base_body.dress_text(character_name, view, pieces=dict(sets.pieces), items=list(items or []),
                                       profile=profile, mesh_items=meshed)
            for view in base_body.dressed_views()}


def _dressed_profile(profile: Dict[str, Any], sets: WornSets, items: Optional[list]) -> Dict[str, Any]:
    """The profile wearing ``sets.pieces`` / ``items`` (as
    ``base_body._worn_profile``) with ``sets.open`` as its open pieces — the
    dress texts say "worn open" for exactly those (``outfit_renderer``)."""
    from app.core.outfit_options import with_piece_state
    dressed = with_piece_state(profile, _open_map(sets.open))
    dressed["equipped_pieces"] = dict(sets.pieces)
    dressed["equipped_items"] = list(items or [])
    return dressed


def shape_inputs(character_name: str, sets: WornSets, *, bsig: str, variant: str,
                 profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What a meshed shape is made of: the base signature and variant, the
    hair-in-body switch, the side-view switch, ``views: base_body.PICTURE_VIEWS``
    (every shape's views come from a dressed picture — user 2026-12-09; the key
    changes for every shape so every stored painted shape is built anew once)
    and the dress text of every dressed view with every piece but the in-body
    ones left out (the in-body pieces only; held items never enter the body). A
    free-text shape (Ruling A13b) also carries ``"free_text": True`` — only
    then, and on a body from sliders the portrait and the hair too; its dress text is the outfit text (``base_body.dress_text`` falls
    back to it when nothing structured is worn).

    The base variant reaches neither the pictures nor the mesh nor the rig: it only chooses extension bones, which the
    assembly makes per outfit from the shape's prerig (``base_body._build_on_shape``). So ``base_variant`` here is the
    one the shape is STORED under (``_stored_variant``), ``variant`` only while nothing is."""
    from app.core import base_body
    profile = _dressed_profile(_profile_of(character_name, profile), sets, [])
    # User 2026-12-08 / 2026-12-09: every shape's views are made from a dressed picture (``base_body.PICTURE_VIEWS``) —
    # part of every shape's key, so every stored shape painted on the plain body before is built anew once.
    extra = {"free_text": True} if sets.free_text else {}
    from app.core import body_shape
    if sets.free_text and body_shape.uses_sliders(profile):
        # The base signature of a body from sliders says nothing about the head, and this shape's head is the portrait's.
        extra.update(head=base_body.base_head(character_name, profile=profile),
                     profile_image=base_body.profile_image_id(character_name, profile))
    inputs = {**extra, "views": base_body.PICTURE_VIEWS,
              "version": SHAPE_VERSION,
              "base_signature": bsig,
              "base_variant": variant,
              "hair_in_body": sets.hair_in_body,
              "side_views": base_body.side_views_dressed(),
              "dress_text": _dress_texts(character_name, sets,
                                         left_out=(*sets.off_pipeline, *sets.own, *sets.accessory, *sets.unformed),
                                         items=[],
                                         profile=profile)}
    return {**inputs, "base_variant": _stored_variant(character_name, inputs)}


#: The base variants a shape can be stored under (``base_body.outfit_variant``).
BASE_VARIANTS = ("rigged", "covered")


def _stored_variant(character_name: str, inputs: Dict[str, Any]) -> str:
    """The base variant whose shape key holds the most of the shape ``inputs``: a rigged model, a model, dressed
    pictures or a remembered failure, nothing (``_stored_stage``). The variant of ``inputs`` when no other holds more —
    two finished shapes each keep their own. Read-only."""
    own = str(inputs["base_variant"])
    best, stage = own, _stored_stage(character_name, shape_key_of(inputs))
    for variant in BASE_VARIANTS:
        if variant == own or stage == _RIGGED:
            continue
        other = _stored_stage(character_name, shape_key_of({**inputs, "base_variant": variant}))
        if other > stage:
            best, stage = variant, other
    return best


#: ``_stored_stage`` of a finished shape.
_RIGGED = 3


def _stored_stage(character_name: str, key: str) -> int:
    """How far the shape ``key`` is stored: ``_RIGGED`` its rigged model, 2 a model, 1 dressed pictures or a remembered
    failure, 0 nothing. Read-only: no directory is created."""
    from app.core import base_body
    from app.models.character import get_character_dir
    model = base_body.outfit_body_path(character_name, key)
    if model.is_file():
        meta = base_body._ref_sidecar(model)
        return _RIGGED if meta.get("rig") == "mixamo" and not meta.get("rig_error") else 2
    refs = get_character_dir(character_name) / "model_refs"
    if base_body._image_at(refs / f"tpose_{key}") \
            or base_body._image_at(refs / base_body.DRAFT_DIR / f"{base_body.DRESSED_REFERENCE_PREFIX}{key}") \
            or (base_body._refusal_dir(character_name, base_body.SHAPE_FAILED_DIR) / f"{key}.json").is_file():
        return 1
    return 0


def shape_key_of(inputs: Dict[str, Any]) -> str:
    """``"ob"`` + the first 8 hex of sha256 over the canonical JSON of the
    shape inputs ``inputs``."""
    return "ob" + hashlib.sha256(_canonical(inputs)).hexdigest()[:8]


def shape_key(character_name: str, sets: WornSets, *, bsig: str, variant: str,
              profile: Optional[Dict[str, Any]] = None) -> str:
    """``bsig`` for the plain body (nothing in the body), else ``"ob"`` +
    the first 8 hex of sha256 over the canonical JSON of ``shape_inputs``
    — also for a dressed free-text wardrobe (``sets.free_text``, Ruling A13b)."""
    if not sets.in_body and not sets.free_text:
        return bsig
    return shape_key_of(shape_inputs(character_name, sets, bsig=bsig, variant=variant, profile=profile))


def is_plain(shape: str) -> bool:
    """Whether ``shape`` is the plain body — a base signature."""
    from app.core import base_body
    return base_body.is_base_signature(shape)


def texture_key(character_name: str, sets: WornSets, *, shape: str, bsig: str, variant: str,
                items: Optional[list] = None, profile: Optional[Dict[str, Any]] = None) -> str:
    """The texture of ``shape``: on the plain body its own skin texture —
    ``base_body.texture_signature(base_body.skin_texture_inputs(bsig, variant))``,
    byte-identical to the key of a figure with nothing on its texture before
    A224 — and ``""`` on a meshed shape (its texture is the shape's own). No
    worn piece, held item or picture enters it: nothing is painted onto a
    body. ``sets`` / ``items`` / ``profile`` are not read (the signature of
    the resolver's key functions)."""
    from app.core import base_body
    if not is_plain(shape):
        return ""
    return base_body.texture_signature(base_body.skin_texture_inputs(character_name, bsig=bsig, variant=variant,
                                                                     profile=profile))


def predicted_variant(character_name: str, sets: WornSets, items: Optional[list], *,
                      profile: Optional[Dict[str, Any]] = None) -> str:
    """The base variant a figure of ``sets`` is built from — the build's
    rule (``base_body.texture_variant``): the outfit variant for a dressed
    combination (dress text with the own-mesh pieces left out) or one with
    own-mesh pieces, else ``"rigged"``. Read-only."""
    from app.core import base_body
    profile = _profile_of(character_name, profile)
    dressed = bool(base_body.dress_text(character_name, "front", pieces=dict(sets.pieces), items=list(items or []),
                                        profile=_dressed_profile(profile, sets, items),
                                        mesh_items=sorted({*sets.own, *sets.accessory})))
    return base_body.texture_variant(character_name, dict(sets.pieces), dressed=dressed,
                                     mesh={"intended": sorted({*sets.own, *sets.accessory})}, profile=profile)


def _state_in(sets: WornSets, item_id: str) -> str:
    """``"open"`` / ``"closed"``: the state ``sets`` wear a piece in (``WornSets.open``)."""
    from app.core.outfit_options import CLOSED, OPEN
    return OPEN if item_id in sets.open else CLOSED


def predicted_keys(character_name: str, pieces: Optional[Dict[str, str]], items: Optional[list], *,
                   bsig: str, profile: Optional[Dict[str, Any]] = None,
                   piece_state: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """``(shape key, texture key)`` a figure of the outfit ``pieces`` /
    ``items`` stands on NOW — ``worn_sets`` under the items' modes, the
    variant of ``predicted_variant``, ``shape_key`` and ``texture_key``,
    — the keys a Build makes (Ruling A119: no interim shape exists any
    more). Read-only (no garment chain, no
    image): the artefact GC asks it for every live outfit. The texture key
    is ``""`` on a meshed shape. ``piece_state``: the outfit's open pieces
    (a saved set's), None → the profile's."""
    profile = _profile_of(character_name, profile)
    sets = worn_sets(character_name, pieces=dict(pieces or {}), profile=profile, piece_state=piece_state)
    variant = predicted_variant(character_name, sets, items, profile=profile)
    shape = shape_key(character_name, sets, bsig=bsig, variant=variant, profile=profile)
    return shape, texture_key(character_name, sets, shape=shape, bsig=bsig, variant=variant, items=items,
                              profile=profile)


def shape_record_current(character_name: str, key: str, *, view_shas: Dict[str, str]) -> bool:
    """Whether the parent record ``outfit_body`` of the stored model of shape ``key`` — rigged or not — names ``key``
    as ``body_id`` and ``shape_key``, ``version == SHAPE_VERSION`` and exactly the dressed view contents
    ``view_shas`` it was meshed from. Read-only."""
    from app.core import base_body
    if not base_body.is_outfit_body_signature(key):
        return False
    path = base_body.outfit_body_path(character_name, key)
    record = base_body._dict_of(base_body._ref_sidecar(path).get("outfit_body"))
    return (path.is_file() and record.get("body_id") == key and record.get("shape_key") == key
            and record.get("version") == SHAPE_VERSION and record.get("views") == view_shas)


def stored_shape(character_name: str, key: str, *, view_shas: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The sidecar of the stored shape ``key`` (an outfit body,
    ``model3d/<key>.glb``) when it is current: a rigged humanoid GLB without
    ``rig_error`` whose parent record is current for the dressed view
    contents ``view_shas`` (``shape_record_current``); else None. Read-only."""
    from app.core import base_body
    if not shape_record_current(character_name, key, view_shas=view_shas):
        return None
    meta = base_body._ref_sidecar(base_body.outfit_body_path(character_name, key))
    if meta.get("rig") != "mixamo" or meta.get("rig_error"):
        return None
    return meta


# --- The wanted and the delivered figure (Task 6, ruling 2) ----------------------
#
# The WANTED figure is what the worn pieces call for under their item modes:
# the in-body set meshed into ``shape``, every own-mesh piece fitted on top,
# every accessory grafted, the hair as its method says; a worn piece without
# a 3D form (``WornSets.unformed``) is left out of both figures. The DELIVERED
# figure is what is shown NOW — in the Figure tab's 3D view and in the game
# alike (Ruling A119, replacing the interim rule of ruling 2 / A11): it is
# always assembled on the NEWEST current body, and of the worn pieces only the
# ones whose own result is ready for that body are worn; every other piece is
# simply LEFT OFF (``left_out``, item -> reason) — never put into an interim
# body shape, never taken from an older model of another outfit, body or
# figure (A224 ruling 4: only a previously delivered PIECE mesh may stay —
# an accessory's build for this body, rule 2b).
# Judged at the call:
#
# 1. Body: the wanted shape when it is stored and current (``stored_shape``
#    of its current views, ``base_body.shape_view_shas``), else the plain
#    body — then every wanted in-body piece is left off (``LEFT_OFF_SHAPE``).
# 2. Own-mesh pieces: worn when the accepted fit exists — on the plain body
#    ``garment_store.accepted_fit`` on the base model in the worn state; on a
#    meshed shape that base fit and no fit refused on the shape
#    (``garments.body_fit``: an accepted or still-to-be-made CPU fit counts).
#    Else left off with the reason (the chain's failure, no fit yet, or
#    ``FIT_REFUSED``). A clothing piece worn OPEN whose open mesh is missing
#    is grafted with its CLOSED mesh (ruling F13 b, ``shown_closed``). A left
#    off piece stays in the outfit model's mesh set, so the garment
#    assembly grafts it on the CPU as soon as its fit is accepted
#    (``garment_assembly.effective_mesh_items``) — no hub job, no rebuild.
# 3. Hair (the worn hairstyle): hair in the body is in the plain body by
#    construction (its head is part of ``base_body.base_identity``); put-on
#    hair (HairDeck / HAAR) without a fit on the delivered body shows
#    ``"bald"`` (``hair_style`` "").
# 2b. Accessories: worn when their CPU build for the plain body is current;
#    else, when a build of other settings holds for this body
#    (``accessory_build.previous_record``), that one is worn with the note
#    ``accessory_build.REASON_OUTDATED``; else left off with the build's
#    reason ("not built", the refusal).
# 4. Texture: ``texture_key`` of the delivered body — the plain body's skin
#    texture, ``""`` on a meshed shape. Until the outfit model of this exact
#    figure is built, the plain body itself is served
#    (``model3d.find_model3d_serving`` match ``"base"``) with the ready
#    own-mesh pieces put on by the garment assembly
#    (``garment_assembly.bare_meta_of``); never an older model of another
#    outfit, body or figure.

#: ``Figure.left_out`` of an in-body piece while its body shape is not built (Ruling A119).
LEFT_OFF_SHAPE = "Body shape not built"
#: ``Figure.left_out`` of an own-mesh piece fitted on an earlier body, not yet on the newest one (Ruling A131): the
#: Build refits it from its kept source on the CPU after the new body.
LEFT_OFF_NEW_BODY = "Waiting for the new body"
#: ``Figure.left_out`` of an own-mesh piece whose kept mesh is not fitted on the delivered body yet and needs only a
#: CPU fit (Ruling A134: e.g. the body was rebuilt under the same signature — ``garments.cpu_refit_suffices``).
LEFT_OFF_REFIT = "Not fitted on this body yet — the next Build fits it on the CPU (0 hub jobs)"
#: ``Figure.notes`` of a piece worn open shown with its closed mesh until its open mesh is built (ruling F13 b).
SHOWN_CLOSED = "Shown closed until its open mesh is built"
#: The note of a worn-open piece's ONE pending change while its open mesh is missing (ruling F13 b).
OPEN_MESH_MISSING = "worn open — open mesh missing"
#: ``Figure.hair``. ``HAIR_HAIRDECK`` names a GRAFTED hair mesh — HairDeck or HAAR (the value predates HAAR
#: and is part of stored figures, so it is kept).
HAIR_BODY, HAIR_HAIRDECK, HAIR_BALD = "body", "hairdeck", "bald"
#: ``pending_changes`` keys of the body and the hair.
BODY_KEY, HAIR_KEY = "body", "hair"
#: The plain body's pending change (plan 2026-11-12-unified-worn-pieces ruling 8a, amended decision E1):
#: ``BASE_OUTDATED`` is the ``note`` of the ``body`` change and ``figure_build.Step.manual`` (only a manual Build
#: or the ``base_refresh`` improvement refreshes an outdated base); ``BASE_MISSING`` is only the ``body`` change's
#: ``note`` (a Build of either kind creates it).
BASE_OUTDATED = "Base body outdated — Build to refresh"
BASE_MISSING = "No base body yet — the Build creates it"
#: The ``body`` change's ``note`` of a base model without a rig (``base_body.unrigged_model``): nothing stands on it.
BASE_UNRIGGED = "The base body has no working rig — Build to repair it"
#: The ``body`` change's ``note`` while a refreshed base waits for its rig (``base_body.pending_base``).
BASE_KEPT = "The new base body has no working rig — the previous one stays in use, Build to repair it"
#: The wanted / delivered words of a piece in ``pending_changes``.
LEFT_OUT = "left_out"
#: ``delivered`` of a template piece worn with an earlier drape (``garment_template.worn_meanwhile``): due, not left off.
OUTDATED_DRAPE = "outdated"
#: Why a wanted own-mesh piece is not on the figure delivered (Ruling A23 c, T15-F1): its fit on the wanted body
#: shape was refused — a cached failure keyed by the fit's inputs and the shape (``garment_store.body_failure``).
FIT_REFUSED = "Fit refused — {reason}"


def _strip_refused(reason: str) -> str:
    """``reason`` without the fit paths' own "fit refused — " prefix (never "Fit refused — fit refused — …")."""
    from app.core.fit_attempts import strip_prefix
    return strip_prefix(reason)


@dataclass(frozen=True)
class Figure:
    """A figure of a character (block above)."""
    signature: str                  # mesh-input signature of the worn outfit
    bsig: str                       # the plain body
    shape: str                      # bsig (plain body) or "ob…"
    texture: str                    # "tex…" (the plain body's skin) or "" (a meshed shape)
    in_body: Tuple[str, ...]        # meshed into ``shape``
    own: Tuple[str, ...]            # own-mesh pieces grafted (fit on ``shape`` exists)
    left_out: Dict[str, str] = field(default_factory=dict)   # item -> reason (Ruling A119: not ready, not worn)
    notes: Dict[str, str] = field(default_factory=dict)      # item -> a note on how it is shown
    hair: str = HAIR_BODY           # "body" | "hairdeck" | "bald"
    #: The worn ``{slot: item id}`` the figure was resolved from (the dress
    #: texts of its shape and texture are composed from it).
    pieces: Dict[str, str] = field(default_factory=dict)
    #: The worn closable pieces worn open (``WornSets.open``), sorted.
    open: Tuple[str, ...] = ()
    #: Pieces worn open grafted with their CLOSED mesh until the open one is
    #: built (ruling F13 b), sorted — a subset of ``open`` and ``own``.
    shown_closed: Tuple[str, ...] = ()
    #: The worn put-on hairstyle's id (HairDeck / HAAR — ``WornSets.hair_item`` when hair is not in the body),
    #: "" for hair in the body or none — two figures that differ only in the worn put-on hairstyle differ here.
    hair_style: str = ""
    #: Ruling A23 (T15-F1), never recorded (``as_dict``) nor compared: the wanted own-mesh pieces whose fit on the
    #: delivered body shape is refused (item -> reason) — left off (Ruling A119), the Figure tab offers the refit.
    fit_refused: Dict[str, str] = field(default_factory=dict, compare=False)
    #: The body shape those fits were refused on (Ruling A31: the Figure tab names it) — "" without a refusal.
    fit_refused_on: str = field(default="", compare=False)
    #: Ruling A138: the pieces of ``own`` that are draped templates (``garment_template``), sorted. Recorded only
    #: when one is worn, so a figure without templates records what it recorded before.
    template: Tuple[str, ...] = ()
    #: Ruling A118: the worn accessories — in a WANTED figure every worn one, in a DELIVERED figure the built ones
    #: (an unbuilt one is in ``left_out``). Recorded only when one is worn.
    accessory: Tuple[str, ...] = ()
    #: Every worn piece of a character off the base-body pipeline (``WornSets.off_pipeline``); recorded only then.
    off_pipeline: Tuple[str, ...] = ()
    #: Ruling A13b: the shape is the free-text wardrobe's (``WornSets.free_text``) — in a WANTED figure when the
    #: dressed free-text shape is called for, in a DELIVERED one when that shape is built. Recorded only when true.
    free_text: bool = False

    def as_dict(self) -> Dict[str, Any]:
        """The JSON form an outfit model sidecar records as ``figure`` —
        ``open`` only when a piece is open (an all-closed figure records
        what it recorded before the open / closed option, D-A1),
        ``shown_closed`` only when a piece stands in closed, ``hair_style`` only
        when a put-on hairstyle is shown (a figure with hair in the body or
        bald records what it recorded before hairstyles)."""
        out = {"signature": self.signature, "bsig": self.bsig, "shape": self.shape, "texture": self.texture,
               "in_body": list(self.in_body), "own": list(self.own),
               "left_out": dict(self.left_out), "notes": dict(self.notes),
               "hair": self.hair, "pieces": dict(self.pieces)}
        if self.open:
            out["open"] = list(self.open)
        if self.shown_closed:
            out["shown_closed"] = list(self.shown_closed)
        if self.hair_style:
            out["hair_style"] = self.hair_style
        if self.template:
            out["template"] = list(self.template)
        if self.accessory:
            out["accessory"] = list(self.accessory)
        if self.off_pipeline:
            out["off_pipeline"] = list(self.off_pipeline)
        if self.free_text:
            out["free_text"] = True
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Figure":
        def ids(key: str) -> Tuple[str, ...]:
            return tuple(sorted(str(i) for i in data.get(key) or [] if isinstance(i, str) and i))

        def texts(key: str) -> Dict[str, str]:
            value = data.get(key)
            return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}

        return cls(signature=str(data.get("signature") or ""), bsig=str(data.get("bsig") or ""),
                   shape=str(data.get("shape") or ""), texture=str(data.get("texture") or ""),
                   in_body=ids("in_body"), own=ids("own"), left_out=texts("left_out"),
                   notes=texts("notes"), hair=str(data.get("hair") or HAIR_BODY),
                   pieces=texts("pieces"), open=ids("open"), shown_closed=ids("shown_closed"),
                   hair_style=str(data.get("hair_style") or ""), template=ids("template"),
                   accessory=ids("accessory"), off_pipeline=ids("off_pipeline"),
                   free_text=bool(data.get("free_text")))

    def due_drapes(self) -> Tuple[str, ...]:
        """The template pieces worn with an earlier drape until the next Build (their ``notes`` say why)."""
        return tuple(i for i in self.template if i in self.notes)

    def state_of(self, item_id: str) -> str:
        """Where a worn piece is in this figure: ``in_body`` / ``own_mesh`` /
        ``template`` / ``accessory`` / ``left_out`` (``""`` when not worn or off the pipeline)."""
        from app.core import garment_set
        if item_id in self.template and item_id in self.own:
            return garment_set.TEMPLATE
        if item_id in self.accessory:
            return garment_set.ACCESSORY
        if item_id in self.in_body:
            return garment_set.IN_BODY
        if item_id in self.own:
            return garment_set.OWN_MESH
        return LEFT_OUT if item_id in self.left_out else ""


def shape_plan(character_name: str, fig: "Figure", items: Optional[list], *,
               profile: Optional[Dict[str, Any]] = None) -> Tuple[WornSets, str, Optional[Dict[str, Any]]]:
    """``(worn sets, variant, shape inputs)`` the meshed shape of ``fig`` is
    made of — the WANTED figure (``_wanted``'s rule for its pieces and held
    ``items``; Ruling A119: the delivered shape is always a wanted one); the inputs are None when no piece is in the body. The caller compares
    ``shape_key_of(inputs)`` with ``fig.shape`` (the worn modes may have
    changed since ``fig`` was resolved)."""
    profile = _profile_of(character_name, profile)
    sets = worn_sets(character_name, pieces=dict(fig.pieces), profile=profile, piece_state=_open_map(fig.open))
    variant = predicted_variant(character_name, sets, _items_of(profile, items), profile=profile)
    if not sets.in_body and not sets.free_text:
        return sets, variant, None
    return sets, variant, shape_inputs(character_name, sets, bsig=fig.bsig, variant=variant, profile=profile)


def built_figure(meta: Dict[str, Any]) -> Optional[Figure]:
    """The figure an outfit model was built as (its sidecar key ``figure``),
    None when it records none (built before Task 6)."""
    data = meta.get("figure") if isinstance(meta, dict) else None
    return Figure.from_dict(data) if isinstance(data, dict) else None


def _items_of(profile: Dict[str, Any], items: Optional[list]) -> list:
    if items is not None:
        return list(items)
    worn = profile.get("equipped_items")
    return list(worn) if isinstance(worn, list) else []


def _signature(character_name: str, pieces: Dict[str, str], items: list, profile: Dict[str, Any],
               open_ids=()) -> str:
    """The mesh-input signature of ``pieces`` / ``items`` with the open pieces ``open_ids``
    (``model_refs.current_outfit_state``'s rule)."""
    from app.core import model_refs
    return model_refs.mesh_signature(dict(pieces), list(items), character_name,
                                     model_refs.mesh_variant(character_name, dict(pieces), profile),
                                     model_refs.mesh_items_token(character_name, dict(pieces), profile),
                                     piece_state=_open_map(open_ids) or None, profile=profile)


def _wanted(character_name: str, *, profile: Dict[str, Any], pieces: Optional[Dict[str, str]],
            items: Optional[list], piece_state: Optional[Dict[str, str]] = None) -> Tuple[Figure, WornSets, str]:
    """``(wanted figure, its worn sets, variant)``; ``piece_state`` None → the profile's open pieces."""
    from app.core import base_body
    if pieces is None:
        pieces = profile.get("equipped_pieces") or {}
    items = _items_of(profile, items)
    sets = worn_sets(character_name, pieces=dict(pieces), profile=profile, piece_state=piece_state)
    bsig = base_body.base_signature(character_name, profile=profile)
    variant = predicted_variant(character_name, sets, items, profile=profile)
    shape = shape_key(character_name, sets, bsig=bsig, variant=variant, profile=profile)
    texture = texture_key(character_name, sets, shape=shape, bsig=bsig, variant=variant, items=items,
                          profile=profile)
    hair = HAIR_BODY if sets.hair_in_body else HAIR_HAIRDECK if sets.hair_item else HAIR_BALD
    figure = Figure(signature=_signature(character_name, sets.pieces, items, profile, sets.open), bsig=bsig,
                    shape=shape, texture=texture, in_body=sets.in_body, own=tuple(sorted(sets.own)),
                    left_out=dict(sets.unformed), off_pipeline=sets.off_pipeline,
                    hair=hair,
                    pieces=dict(sets.pieces), open=sets.open,
                    hair_style=sets.hair_item if hair == HAIR_HAIRDECK else "",
                    template=tuple(sets.template), accessory=tuple(sets.accessory), free_text=sets.free_text)
    return figure, sets, variant


def wanted_figure(character_name: str, *, profile: Optional[Dict[str, Any]] = None,
                  pieces: Optional[Dict[str, str]] = None, items: Optional[list] = None,
                  piece_state: Optional[Dict[str, str]] = None) -> Figure:
    """The figure the worn pieces (``pieces`` / ``items``, default the
    profile's ``equipped_pieces`` / ``equipped_items``) call for under their
    item modes and open pieces (``piece_state``, None → the profile's) —
    nothing judged as built or not. Read-only."""
    return _wanted(character_name, profile=_profile_of(character_name, profile), pieces=pieces, items=items,
                   piece_state=piece_state)[0]


def _shape_stored(character_name: str, shape: str, bsig: str) -> bool:
    """Whether the meshed shape ``shape`` is stored and current
    (``stored_shape`` against its views made from the current plain body)."""
    from app.core import base_body
    return stored_shape(character_name, shape, view_shas=base_body.shape_view_shas(character_name, shape, bsig)) \
        is not None


def _not_fitted_reason(character_name: str, item_id: str, *, base_sha: str, profile: Dict[str, Any],
                       state: Optional[str] = None) -> str:
    """Why an own-mesh piece has no fit (in ``state``, None: the worn one): its chain's persisted failure
    (``base_body.MESH_ITEM_CHAIN_FAILED``), else ``LEFT_OFF_NEW_BODY`` when it was fitted on an earlier body
    (Ruling A131), else ``LEFT_OFF_REFIT`` when a CPU fit alone makes it (Ruling A134), else ``NO_MESH_FIT`` /
    ``BASE_MODEL_MISSING``."""
    from app.core import base_body, garments
    try:
        failure = garments.cached_failure(character_name, item_id, profile=profile, state=state)
    except Exception:  # noqa: BLE001 — a reason, never a failure of the resolver
        failure = None
    if failure and failure.get("step") and failure.get("error"):
        return base_body.MESH_ITEM_CHAIN_FAILED.format(step=failure["step"], error=failure["error"])
    from app.core import garment_store
    if garment_store.fitted_on_earlier_body(character_name, item_id,
                                            base_body.base_signature(character_name, profile=profile)):
        return LEFT_OFF_NEW_BODY
    if base_sha and garments.cpu_refit_suffices(character_name, item_id, profile=profile, state=state):
        return LEFT_OFF_REFIT   # Ruling A134: same rule as the Wardrobe's piece status (garment_set.piece_status)
    return base_body.NO_MESH_FIT if base_sha else base_body.BASE_MODEL_MISSING


def _fit_on(character_name: str, item_id: str, *, shape: str, base_sha: str,
            profile: Dict[str, Any], state: Optional[str] = None) -> Tuple[bool, str]:
    """``(fitted, reason)`` of a garment (own-mesh piece or HairDeck hair) on
    the delivered ``shape`` (rule 2 of the block above) — for a clothing
    piece in ``state`` (the figure's open set; None: the profile's): a piece
    worn open needs its OPEN fit (plan Task 11b)."""
    from app.core import garment_store, garments
    if not item_id:
        return False, ""
    base_fit = (garment_store.accepted_fit(character_name, item_id, base_model_sha=base_sha, profile=profile,
                                           state=state)
                if base_sha else None)
    if base_fit is None:
        return False, _not_fitted_reason(character_name, item_id, base_sha=base_sha, profile=profile,
                                         state=state)
    if is_plain(shape):
        return True, ""
    on_shape = garments.body_fit(character_name, item_id, body_id=shape,
                                 body_sha=garments.body_sha256(character_name, shape), base_fit=base_fit,
                                 profile=profile, build=False)
    if on_shape.get("fit") is not None or on_shape.get("pending"):
        return True, ""
    return False, str(on_shape.get("error") or "") or "not fitted on this body"


def _mesh_delivered(character_name: str, item_id: str, kind: str, *, open_: bool, base_sha: str,
                    profile: Optional[Dict[str, Any]] = None) -> Tuple[bool, bool]:
    """``(delivered, closed_stand_in)`` of an own-mesh piece's mesh on the base
    model ``base_sha`` (Ruling A119: not delivered → left off): an accepted fit in the
    worn state; a clothing piece worn OPEN without its open fit counts with
    its CLOSED fit, ``closed_stand_in`` True (ruling F13 b). Read-only."""
    from app.core import garment_set, garment_store
    from app.core.outfit_options import CLOSED, OPEN
    if not base_sha:
        return False, False

    def fitted(state: str) -> bool:
        return garment_store.accepted_fit(character_name, item_id, base_model_sha=base_sha, profile=profile,
                                          state=state) is not None

    if fitted(OPEN if open_ else CLOSED):
        return True, False
    if open_ and kind != garment_set.FOOTWEAR and fitted(CLOSED):
        return True, True
    return False, False


def figure_served(character_name: str, signature: str = "") -> bool:
    """Whether the character has a figure to show (Ruling A15 b): an outfit model is served for the worn
    outfit (``model3d.find_model3d_serving``: the current model of exactly this figure, Ruling A119).
    ``signature`` (``base_body.prepare_outfit_figure``, an outfit rebuild or batch): a stored model of THAT
    outfit counts (stale ones too); another outfit than the worn one has nothing else to show."""
    from app.core import model3d
    try:
        if signature:
            if model3d.find_model3d(character_name, signature, include_stale=True) is not None:
                return True
            from app.core.model_refs import current_outfit_state
            if signature != current_outfit_state(character_name)[2]:
                return False
        return model3d.find_model3d_serving(character_name)[0] is not None
    except Exception:  # noqa: BLE001 — nothing to show, never a failure of the plan
        logger.debug("Served model of %s unreadable", character_name, exc_info=True)
        return False


def _delivered(character_name: str, *, profile: Dict[str, Any], pieces: Optional[Dict[str, str]] = None,
               items: Optional[list] = None,
               piece_state: Optional[Dict[str, str]] = None) -> Tuple[Figure, Figure]:
    """``(wanted, delivered)`` (block above, Ruling A119). The open pieces are
    a text input, so the delivered figure has the wanted ``open``."""
    from dataclasses import replace
    from app.core import base_body
    from app.core.outfit_options import CLOSED
    items = _items_of(profile, items)
    wanted, sets, variant = _wanted(character_name, profile=profile, pieces=pieces, items=items,
                                    piece_state=piece_state)
    bsig = wanted.bsig
    base_sha = base_body.base_model_sha256(character_name, bsig)
    left_out: Dict[str, str] = dict(sets.unformed)
    notes: Dict[str, str] = {}
    # 1. The body: the wanted shape when it is built, else the plain body — its in-body pieces are left off.
    free_text = False
    if is_plain(wanted.shape) or _shape_stored(character_name, wanted.shape, bsig):
        shape, in_body, shape_variant = wanted.shape, tuple(wanted.in_body), variant
        free_text = wanted.free_text
    else:
        shape, in_body = bsig, ()
        shape_variant = predicted_variant(character_name, replace(sets, in_body=(), free_text=False), items,
                                          profile=profile)
        left_out.update({item_id: LEFT_OFF_SHAPE for item_id in wanted.in_body})
        if wanted.free_text:   # Ruling A13b: the outfit text is left off with the plain body until its shape is built
            left_out[FREE_TEXT_KEY] = LEFT_OFF_SHAPE
    meshed = not is_plain(shape)
    # 2. Own-mesh pieces: worn when their fit on that body exists (a clothing piece worn open whose open mesh is
    # missing stands in closed, F13 b), else left off with the reason.
    fit_refused: Dict[str, str] = {}
    own: List[str] = []
    closed: set = set()
    draped: List[str] = []
    for item_id, kind in sorted(sets.own.items()):
        if item_id in sets.template:
            # Ruling A138: a template is draped on the plain body (CPU); until its drape of the current key is
            # stored it is worn with an earlier one that still holds (``worn_meanwhile``), else left off with the
            # reason (no parameters, not draped yet, the drape failed).
            from app.core import garment_template
            under = garment_template.lower_layers(sets.own, item_id)
            drape = garment_template.drape_state(character_name, item_id, base_sha=base_sha, lower=under)
            ready = drape["state"] == "ready"
            if ready or garment_template.worn_meanwhile(character_name, item_id, base_sha=base_sha, lower=under,
                                                        now=drape.get("tsig")):
                own.append(item_id)
                draped.append(item_id)
                if not ready:   # still due: ``_pending`` lists it with this note
                    notes[item_id] = garment_template.OUTDATED if drape["state"] == "missing" else drape["reason"]
            else:
                left_out[item_id] = drape["reason"]
            continue
        has, stand_in = _mesh_delivered(character_name, item_id, kind, open_=item_id in sets.open,
                                        base_sha=base_sha, profile=profile)
        if not has:
            left_out[item_id] = _not_fitted_reason(character_name, item_id, base_sha=base_sha, profile=profile,
                                                   state=_state_in(sets, item_id))
            continue
        if meshed:
            state = CLOSED if stand_in else _state_in(sets, item_id)
            fitted, reason = _fit_on(character_name, item_id, shape=shape, base_sha=base_sha, profile=profile,
                                     state=state)
            if not fitted:
                fit_refused[item_id] = reason
                left_out[item_id] = FIT_REFUSED.format(reason=_strip_refused(reason))
                continue
        own.append(item_id)
        if stand_in:
            closed.add(item_id)
    # 2b. Accessories (Ruling A118): worn when their CPU build for this body is current; otherwise (not built, due,
    # failed, refused by the gate) worn with the build of other settings that holds for this body (A224 ruling 4,
    # note ``REASON_OUTDATED``), else left off with the build's reason.
    accessory: List[str] = []
    if sets.accessory:
        from app.core import accessory_build
        for item_id in sets.accessory:
            state = accessory_build.accessory_state(character_name, item_id, profile=profile)
            if state["state"] == "current":
                accessory.append(item_id)
                # A225: the earrings' drop not on this build — shown without it, the row says why.
                pend = state.get("pendant")
                if pend and not isinstance((state.get("record") or {}).get("pendant"), dict):
                    notes[item_id] = ((state.get("record") or {}).get("pendant_error") or pend["reason"]
                                      or accessory_build.REASON_PENDANT)
                # Design G: a linked part not on this build — the note goes on the HOST (a part is never worn).
                missing = [r for r in accessory_build.part_rows(state, None, state.get("record")) if not r["on_figure"]]
                if missing and item_id not in notes:
                    notes[item_id] = missing[0]["reason"] or accessory_build.REASON_PART
            elif state.get("previous"):
                accessory.append(item_id)
                notes[item_id] = accessory_build.REASON_OUTDATED
            else:
                left_out[item_id] = state["reason"]
    shown_closed = tuple(sorted(closed))
    notes.update({item_id: SHOWN_CLOSED for item_id in shown_closed})
    # 3. Hair.
    hair = wanted.hair
    hair_style = wanted.hair_style
    if hair == HAIR_HAIRDECK and not _fit_on(character_name, sets.hair_item, shape=shape, base_sha=base_sha,
                                             profile=profile)[0]:
        hair, hair_style = HAIR_BALD, ""
    # 4. The texture of that body (the plain body's skin, "" on a meshed shape).
    texture = texture_key(character_name, sets, shape=shape, bsig=bsig, variant=shape_variant, items=items,
                          profile=profile)
    delivered = Figure(signature=wanted.signature, bsig=bsig, shape=shape, texture=texture,
                       in_body=tuple(sorted(in_body)), own=tuple(own),
                       left_out=left_out, notes=notes, hair=hair, pieces=dict(sets.pieces), open=sets.open,
                       shown_closed=shown_closed, hair_style=hair_style, fit_refused=fit_refused,
                       fit_refused_on=shape if fit_refused else "", template=tuple(sorted(draped)),
                       accessory=tuple(sorted(accessory)), off_pipeline=wanted.off_pipeline, free_text=free_text)
    return wanted, delivered


def delivered_figure(character_name: str, *, profile: Optional[Dict[str, Any]] = None,
                     pieces: Optional[Dict[str, str]] = None, items: Optional[list] = None,
                     piece_state: Optional[Dict[str, str]] = None) -> Figure:
    """The figure that would be delivered NOW for the worn pieces (default:
    the profile's; ``pieces`` / ``items`` / ``piece_state`` judge another
    outfit, e.g. a stored model's manifest) — Ruling A119 applied (block
    above: the newest body, only ready pieces worn). Read-only: no chain, no fit, no image runs here."""
    return _delivered(character_name, profile=_profile_of(character_name, profile), pieces=pieces, items=items,
                      piece_state=piece_state)[1]


# --- Memo for serving paths (Ruling 6b) ------------------------------------------
#
# ``delivered_figure`` reads fits, stored shapes and their views; the serving
# paths (stale checks, model info, the Wardrobe, tile freshness) ask it per
# request. ``delivered_figure_cached`` memoises it per (character, profile
# content — the base signature, the worn pieces and the hair method follow
# from it —, the judged pieces and items, the content of the worn items —
# their modes and texts —, the disk generation). The disk generation
# (``invalidate``) moves with every write that can change a figure: a garment
# record (``garment_store.write_record``: fits, refusals), a model or
# sidecar publication (``model3d._publish_model_bytes``: shapes, the base),
# a base-body ref write and a render pass (``base_body._atomic_write`` /
# ``_render_views``). Deletions are not counted: an entry lives at most
# ``MEMO_TTL_S``. Producers (builds, triggers, the GC) call
# ``delivered_figure`` itself, never the memo.

#: The longest a memoised figure is served.
MEMO_TTL_S = 30.0
_MEMO_MAX = 512
_memo: Dict[Tuple[Any, ...], Tuple[float, "Figure"]] = {}
_memo_lock = threading.Lock()
_generation = [0]


def invalidate() -> None:
    """A write that can change a delivered figure happened (block above)."""
    with _memo_lock:
        _generation[0] += 1
        _memo.clear()
    from app.core import read_scope
    read_scope.clear()   # the reads of this context's scope may predate the write


def delivered_figure_cached(character_name: str, *, profile: Optional[Dict[str, Any]] = None,
                            pieces: Optional[Dict[str, str]] = None, items: Optional[list] = None,
                            piece_state: Optional[Dict[str, str]] = None) -> "Figure":
    """``delivered_figure`` memoised for serving paths (block above)."""
    from app.models.inventory import get_item
    profile = _profile_of(character_name, profile)
    worn = pieces if pieces is not None else (profile.get("equipped_pieces") or {})
    ids = sorted({str(v) for v in (worn or {}).values() if v})
    # The worn hairstyle's mode and text decide the hair.
    mesh = profile.get("equipped_mesh_pieces")
    ids = sorted({*ids, *(str(v) for v in (mesh.values() if isinstance(mesh, dict) else ()) if v)})
    from app.core import body_shape
    key = (character_name, _generation[0], body_shape.view_key(), hashlib.sha1(_canonical(profile)).hexdigest(),
           _canonical({"pieces": pieces, "items": items, "piece_state": piece_state}),
           hashlib.sha1(_canonical({i: get_item(i) for i in ids})).hexdigest())
    now = time.monotonic()
    with _memo_lock:
        hit = _memo.get(key)
        if hit is not None and now - hit[0] < MEMO_TTL_S:
            return hit[1]
    fig = delivered_figure(character_name, profile=profile, pieces=pieces, items=items, piece_state=piece_state)
    with _memo_lock:
        if key[1] == _generation[0]:
            if len(_memo) >= _MEMO_MAX:
                _memo.clear()
            _memo[key] = (now, fig)
    return fig


def pending_changes(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """The "N changes" of the Figure tab's header, derived (never stored):
    ``[{key, name, wanted, delivered}]`` — one per worn piece whose delivered
    state differs from what its mode calls for (a piece left off until it is
    ready, Ruling A119, with ``note`` = its ``left_out`` reason; a piece
    shown with its previous accessory build counts as delivered; a template
    piece worn with an earlier drape is listed, ``OUTDATED_DRAPE``), then ``body`` when the plain body is missing or was
    rendered with older prompts (``base_body.OLDER_PROMPTS``) or its front
    from another reference (``base_body.front_reference_state``, Ruling A74b;
    its ``note`` = ``BASE_MISSING`` / ``BASE_UNRIGGED`` / ``BASE_KEPT`` / ``BASE_OUTDATED``, ruling 8a amended by decision E1; the front's entry also carries ``front``, the
    method the front is made from now — ``reference`` / ``text``, Ruling A86), then ``hair`` (named
    after the worn hairstyle) when the hair is not delivered as its mode says
    or another hairstyle than the worn one is shown. Read-only.

    Open / closed (plan Task 11a): ``{key: "<item_id>:state", name, wanted,
    delivered}`` (``"open"`` / ``"closed"``) for a worn closable piece whose
    state differs between the wanted figure and the figure the served model
    was built as (``served_figure``; a piece it shows closed for open,
    ``shown_closed``, counts as closed) — after the piece-list changes. A
    piece worn open whose open mesh is missing has ONE change (ruling F13 b):
    this state entry with ``note`` ``OPEN_MESH_MISSING`` — its piece entry
    (in the body meanwhile) is folded into it."""
    profile = _profile_of(character_name, profile)
    wanted, delivered = _delivered(character_name, profile=profile)
    return _pending(character_name, wanted, delivered, profile)


def _open_mesh_missing(wanted: "Figure", delivered: "Figure") -> Dict[str, str]:
    """``{item: "closed" | "left_out"}`` of the worn-open own-mesh pieces whose open mesh is missing: shown
    closed meanwhile (``shown_closed``), or left off (no mesh of either state, Ruling A119). A template piece
    (also in ``own``) and an accessory have no open/closed meshes — open is a parameter of their one build — so
    they are never counted: a template left out keeps its own change row with the reason (a failed drape)."""
    from app.core.outfit_options import CLOSED
    out: Dict[str, str] = {}
    for item_id in wanted.open:
        if item_id in wanted.template or item_id in wanted.accessory:
            continue
        if item_id in wanted.own and item_id in delivered.shown_closed:
            out[item_id] = CLOSED
        elif item_id in wanted.own and item_id in delivered.left_out:
            out[item_id] = LEFT_OUT
    return out


def _pending(character_name: str, wanted: "Figure", delivered: "Figure",
             profile: Dict[str, Any]) -> List[Dict[str, str]]:
    """``pending_changes`` of an already resolved ``(wanted, delivered)``."""
    from app.core import base_body
    from app.models.inventory import get_item
    out: List[Dict[str, str]] = []
    open_missing = _open_mesh_missing(wanted, delivered)
    for item_id in sorted({*wanted.in_body, *wanted.own, *wanted.accessory}):
        if item_id in open_missing:
            continue  # its one change is the state entry below
        want, have = wanted.state_of(item_id), delivered.state_of(item_id)
        if want != have:
            change = {"key": item_id, "name": str((get_item(item_id) or {}).get("name") or item_id),
                      "wanted": want, "delivered": have}
            if item_id in delivered.left_out:   # Ruling A119: why the piece is left off
                change["note"] = delivered.left_out[item_id]
            out.append(change)
        elif item_id in delivered.due_drapes():
            out.append({"key": item_id, "name": str((get_item(item_id) or {}).get("name") or item_id),
                        "wanted": want, "delivered": OUTDATED_DRAPE, "note": delivered.notes[item_id]})
    if wanted.free_text != delivered.free_text:
        # Ruling A13b: the free-text wardrobe's one row — its outfit text is the shape's only "piece".
        from app.core import garment_set
        change = {"key": FREE_TEXT_KEY, "name": FREE_TEXT_NAME,
                  "wanted": garment_set.IN_BODY if wanted.free_text else "",
                  "delivered": garment_set.IN_BODY if delivered.free_text else LEFT_OUT}
        if FREE_TEXT_KEY in delivered.left_out:
            change["note"] = delivered.left_out[FREE_TEXT_KEY]
        out.append(change)
    out.extend(_state_changes(character_name, wanted, open_missing))
    from app.core.model_refs import find_ref_image
    if not needs_plain_body(wanted):
        pass  # a dressed temporary NPC: neither a missing nor an outdated plain body is a change of its figure
    elif (find_ref_image(character_name, "tpose", wanted.bsig) is None
            or not base_body.base_model_sha256(character_name, wanted.bsig)):
        out.append({"key": BODY_KEY, "name": "Plain body", "wanted": "built", "delivered": "missing",
                    "note": BASE_MISSING})
    elif base_body.unrigged_model(character_name, wanted.bsig):
        out.append({"key": BODY_KEY, "name": "Plain body", "wanted": "built", "delivered": "missing",
                    "note": BASE_UNRIGGED})
    elif base_body.pending_base_error(character_name, wanted.bsig) and base_body.base_refresh_plan(
            character_name, profile=profile, missing=True)["model"]:
        out.append({"key": BODY_KEY, "name": "Plain body", "wanted": "built", "delivered": "outdated", "note": BASE_KEPT})
    elif (not base_body.prompts_current(character_name, wanted.bsig, profile=profile)
            or base_body.older_prompt_views(character_name, wanted.bsig, profile=profile)):
        out.append({"key": BODY_KEY, "name": "Plain body", "wanted": "built",
                    "delivered": base_body.OLDER_PROMPTS, "note": BASE_OUTDATED})
    elif not (front_ref := base_body.front_reference_state(
            character_name, wanted.bsig, profile=profile))["current"]:
        # Ruling A74b: the front was made from another reference — only a Build you start refreshes it (8a).
        # Ruling A86: ``front`` = what the front is made from now — the Figure tab offers the front's Regenerate
        # ("reference" the profile image, "full_body" the full-body reference — Ruling A87 —, "text").
        out.append({"key": BODY_KEY, "name": "Plain body", "wanted": "built",
                    "delivered": front_ref["reason"], "note": BASE_OUTDATED,
                    "front": (base_body.SOURCE_FULL_BODY
                              if front_ref["wanted"].get("source") == base_body.SOURCE_FULL_BODY
                              else front_ref["wanted"]["method"])})
    from app.core.garment_hair import worn_hairstyle
    hairstyle = worn_hairstyle(character_name, profile)
    hair_name = str((hairstyle or {}).get("name") or "Hair")
    if wanted.hair != delivered.hair or wanted.hair_style != delivered.hair_style:
        out.append({"key": HAIR_KEY, "name": hair_name, "wanted": wanted.hair, "delivered": delivered.hair})
    return out


#: The suffix of a piece's open / closed entry in ``pending_changes``.
STATE_KEY_SUFFIX = ":state"


def served_figure(character_name: str) -> Optional[Figure]:
    """The figure the model served for the worn outfit was built as
    (``model3d.find_model3d_serving`` — the current model or the plain body, Ruling A119 — and
    its sidecar ``figure``); None without a model or a record."""
    from app.core import model3d
    try:
        path, _match = model3d.find_model3d_serving(character_name)
    except Exception:  # noqa: BLE001 — a pending change, never a failure
        return None
    return built_figure(model3d._read_sidecar(path)) if path is not None else None


def _state_changes(character_name: str, wanted: Figure,
                   open_missing: Optional[Dict[str, str]] = None) -> List[Dict[str, str]]:
    """The open / closed entries of ``pending_changes``: worn closable pieces
    of ``wanted`` whose state the served model's figure does not show (a
    piece that model does not wear is not a state change; one it shows
    closed for open, ``shown_closed``, is closed there). ``open_missing``
    (``_open_mesh_missing``): pieces worn open whose open mesh is missing —
    always an entry, ``delivered`` how it is shown meanwhile ("closed" /
    "in_body"), with ``note`` ``OPEN_MESH_MISSING`` (ruling F13 b)."""
    from app.core import garment_set
    from app.core.outfit_options import CLOSED, OPEN
    from app.models.inventory import get_item
    closable = sorted(i for i in {str(v) for v in wanted.pieces.values() if v}
                      if garment_set.closable_of(get_item(i)))
    if not closable:
        return []
    open_missing = open_missing or {}
    built = served_figure(character_name) if any(i not in open_missing for i in closable) else None
    worn_there = {str(v) for v in built.pieces.values() if v} if built is not None else set()
    out: List[Dict[str, str]] = []
    for item_id in closable:
        name = str((get_item(item_id) or {}).get("name") or item_id)
        if item_id in open_missing:
            out.append({"key": item_id + STATE_KEY_SUFFIX, "name": name, "wanted": OPEN,
                        "delivered": open_missing[item_id], "note": OPEN_MESH_MISSING})
            continue
        if built is None:
            continue
        want = OPEN if item_id in wanted.open else CLOSED
        have = OPEN if item_id in built.open and item_id not in built.shown_closed else CLOSED
        if item_id in worn_there and want != have:
            out.append({"key": item_id + STATE_KEY_SUFFIX, "name": name, "wanted": want, "delivered": have})
    return out


def stored_unneeded(character_name: str) -> List[Dict[str, Any]]:
    """What is stored but not needed now (Ruling 5a; the Figure tab lists
    it, only an explicit Delete or cleanup removes it): every outfit body and
    head plain-body set (decision E2, 2026-11-28) the artefact GC calls
    ``STORED_NOT_NEEDED`` (an outfit body of the current or a head base —
    old-id bodies the boot re-key left stale included — or a non-current plain
    body of an owned hairstyle's head) and every texture body it calls
    ``OUTDATED_TEXTURE`` or ``STORED_NOT_NEEDED``. Per entry ``{key, kind
    ("shape" | "texture" | "base"), bytes (with the fits on a body),
    built_for, outfits, last_used}``:
    ``built_for`` = the record's outfit (a texture: the first live outfit
    built on it; a base: ""), ``last_used`` = the record's ``last_used`` if
    recorded, else the newest file mtime (UTC ISO). Read-only, newest first."""
    from datetime import datetime, timezone
    from app.core import artefact_graph
    analysis = artefact_graph.analyse(character_name, explicit=True, automatic=True)
    groups: Dict[Tuple[str, str], List[Any]] = {}   # (kind, key) -> the nodes freed with it
    for node in analysis.nodes:
        if node.kind == "body" and node.reason == artefact_graph.STORED_NOT_NEEDED:
            groups.setdefault(("shape", node.key), []).insert(0, node)
        elif node.kind == "base" and node.reason == artefact_graph.STORED_NOT_NEEDED:
            groups.setdefault(("base", node.key), []).append(node)
        elif node.kind == "texture" and node.reason in (artefact_graph.OUTDATED_TEXTURE,
                                                        artefact_graph.STORED_NOT_NEEDED):
            groups.setdefault(("texture", str(node.parents.get("texture_signature") or node.key)), []).append(node)
        elif node.kind == "body_fit" and node.protected == artefact_graph.STORED:
            groups.setdefault(("shape", str(node.parents.get("body_id") or "")), []).append(node)
    root = artefact_graph._char_dir(character_name)
    out: List[Dict[str, Any]] = []
    for (kind, key), group in groups.items():
        head = group[0]
        if kind == "shape" and head.kind != "body":
            continue  # fits of a body that is not listed
        if kind == "shape":
            record = artefact_graph._body_record(root, key)
            outfits = [str(head.parents.get("built_for") or "")]
        elif kind == "base":
            record, outfits = {}, []
        else:
            record, outfits = {}, list(head.parents.get("built_on") or [])
        mtime = max(n.newest_mtime() for n in group)
        last = record.get("last_used") if isinstance(record.get("last_used"), str) else ""
        out.append({"key": key, "kind": kind, "bytes": sum(n.size() for n in group),
                    "built_for": outfits[0] if outfits else "", "outfits": outfits,
                    "last_used": last or datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds"),
                    "_mtime": mtime})
    out.sort(key=lambda e: e["_mtime"], reverse=True)
    return [{k: v for k, v in e.items() if k != "_mtime"} for e in out]


#: ``delete_stored`` (409): the body is the shape a live outfit would be built on now.
SHAPE_NEEDED = "Not deleted: an outfit would be built on this body now — see why it is kept."
#: ``delete_stored`` (409): a run works on it.
STORED_RUNNING = "Not deleted: a run works on it now — delete it after the run."
#: ``delete_stored`` (409): a Build of the character runs (it holds ``figure_build.build_lock``).
BUILD_RUNNING = "Not deleted: a Build runs now — delete it after the Build."
#: ``delete_stored`` (409): the worn figure stands on this body shape now (Ruling A64).
SHAPE_CURRENT = "Not deleted: the figure stands on this body shape now — it is deleted only once nothing is worn on it."
#: ``delete_stored`` (409): a head plain-body set of another owned hairstyle (decision E2, 2026-11-28).
HEAD_BASE_KEPT = (
    "Not deleted: this is the plain body of another owned hairstyle — "
    "wearing that hairstyle again uses it. It is removed when the improvement “Clean up orphaned derived files” runs "
    "(a standing one runs by itself) or when the character no longer has that hairstyle."
)
#: ``stored`` reason of a stored plain-body set for another owned hairstyle's head (decision E2).
HEAD_BASE_REASON = "Plain body of another owned hairstyle"
#: ``stored`` reasons that mean "stored, not needed now" (Ruling 5a: only an explicit Delete removes them).
_UNNEEDED_REASONS = ("stored, not needed now", "outdated: a live outfit was built on it, none would use it now")
#: The artefact graph's body verdicts that mean an outfit would be built on the shape NOW (or that cannot be
#: told): such a shape is never deleted. Any other verdict of a shape that is neither worn nor in a run — "named by a
#: live outfit model" included, a shape kept only because an outfit MODEL was once built on it (its history) — is
#: deletable (Ruling A64); its outfit models go with it and are built anew when that outfit is worn again.
_SHAPE_NEEDED_REASONS = ("shape of a live outfit", "shape of its outfit not computable", "base unknown")


#: ``stored`` reason of a shape whose views are stored but that was never meshed (a run superseded mid-way): never
#: needed by itself, deletable — wearing its combination again renders and meshes it anew.
SHAPE_SUPERSEDED = "superseded, not meshed"
#: ``stored`` reason of a shape whose outfit can still be produced but is neither worn nor a saved outfit set (round
#: 2026-11-25, Arvid's six body shapes): kept for reuse, deletable — wearing that combination again meshes it anew.
SHAPE_NOT_WORN = "shape of an outfit that is neither worn nor saved as an outfit set"


def saved_set_pieces(outfit: Dict[str, Any]) -> Dict[str, str]:
    """``{slot: item id}`` a saved outfit set puts on: every slot of each of its outfit pieces (``outfit_piece.slots``
    — what ``apply_equipped_pieces`` fills when the set is worn)."""
    from app.models.inventory import get_item
    out: Dict[str, str] = {}
    for item_id in outfit.get("pieces") or []:
        item = get_item(str(item_id)) or {}
        if item.get("category") != "outfit_piece":
            continue
        for slot in (item.get("outfit_piece") or {}).get("slots") or []:
            out.setdefault(str(slot), str(item_id))
    return out


def needed_shapes(character_name: str, *, profile: Optional[Dict[str, Any]] = None,
                  wanted: Optional["Figure"] = None) -> Set[str]:
    """The body shapes a Delete must keep (round 2026-11-25): the one the worn figure stands on and the one each saved
    outfit set would stand on when worn (``predicted_keys`` of its pieces, its open pieces and its hairstyle on the
    profile's other items) — every other shape of a merely producible combination is spare. Plain keys (``base…``)
    are left out. Raises when the profile or a set cannot be judged (the caller keeps the old rule)."""
    from app.core.garment_hair import HAIR_KIND
    from app.core.outfit_options import PIECE_STATE_KEY, clean_piece_state_map
    from app.core import outfit_bodies
    profile = _profile_of(character_name, profile)
    wanted = wanted or wanted_figure(character_name, profile=profile)
    out = {wanted.shape}
    items = _items_of(profile, None)
    for outfit in outfit_bodies._saved_outfits(character_name):
        trial = profile
        hairstyle = str(outfit.get("hairstyle") or "").strip()
        if hairstyle:
            worn = profile.get("equipped_mesh_pieces")
            trial = {**profile, "equipped_mesh_pieces": {**(worn if isinstance(worn, dict) else {}),
                                                         HAIR_KIND: hairstyle}}
        options = outfit.get("options") if isinstance(outfit.get("options"), dict) else {}
        state = clean_piece_state_map(options.get(PIECE_STATE_KEY)) if PIECE_STATE_KEY in options else None
        shape, _texture = predicted_keys(character_name, saved_set_pieces(outfit), items, bsig=wanted.bsig,
                                         profile=trial, piece_state=state)
        out.add(shape)
    return {k for k in out if k and not is_plain(k)}


def _shape_meshed(root, key: str) -> bool:
    """Whether the body shape ``key`` has its model (``model3d/<key>.<ext>``) — else only its views are stored."""
    from app.core.model3d import MODEL_EXTS
    return any((root / "model3d" / f"{key}{ext}").is_file() for ext in MODEL_EXTS)


def stored(character_name: str) -> List[Dict[str, Any]]:
    """Every stored body shape (``ob…``), texture body (texture key) and
    non-current head plain-body set (``base…``) of the character — the Figure
    tab's "Stored bodies and textures" (plan 2026-11-12-unified-worn-pieces
    Task 10; decision E2, 2026-11-28). Per entry ``{key, kind ("shape" |
    "texture" | "base"), bytes (a body: with its fits), built_for (an outfit
    signature, "" when none), built_for_name, outfits, hairstyles (for "base":
    the owned hairstyle names of its head), last_used, reason
    (the artefact graph's verdict, or ``HEAD_BASE_REASON`` for "base"),
    unneeded (Ruling 5a: stored, not needed now), deletable (``delete_stored``
    would remove it), refusal (why not: "running" a run works on it ·
    "current" the worn figure stands on it · "needed" an outfit would be built
    on it now · "head_base" plain body of another owned hairstyle · ""
    deletable), history (a shape kept only because an outfit model was built on
    it — deletable, Ruling A64), spare (round 2026-11-25: a shape of a
    combination that is neither worn nor a saved outfit set — ``needed_shapes``
    — or one never meshed: deletable, ``unneeded``), meshed (a shape has its
    model; one with views only reads ``SHAPE_SUPERSEDED``), running (a run
    works on it), current (the worn figure's shape or texture, wanted or
    delivered)}``. A shape is deletable unless it runs, is current or its
    verdict is one of ``_SHAPE_NEEDED_REASONS`` while ``needed_shapes`` names
    it ("shape of a live outfit" alone no longer keeps it: every combination
    ever built whose items are owned is one — reason ``SHAPE_NOT_WORN``);
    nothing is deleted automatically (Ruling 5a); when the worn figure cannot
    be resolved, only an unreachable shape is. A texture body is deletable when
    no root reaches it and no run works on it. A head plain-body set is never
    deletable per entry (``refusal: "head_base"`` — the improvement
    ``artefact_cleanup`` removes it). The current ones first, then newest first. Read-only; only the
    current plain body (a base) is not listed."""
    from datetime import datetime, timezone
    from app.core import artefact_graph, outfit_bodies
    analysis = artefact_graph.analyse(character_name, explicit=True, automatic=True)
    heads: Dict[Tuple[str, str], Any] = {}
    groups: Dict[Tuple[str, str], List[Any]] = {}
    for node in analysis.nodes:
        if node.kind == "body":
            heads.setdefault(("shape", node.key), node)
            groups.setdefault(("shape", node.key), []).append(node)
        elif node.kind == "base" and node.reason == artefact_graph.STORED_NOT_NEEDED:
            heads.setdefault(("base", node.key), node)
            groups.setdefault(("base", node.key), []).append(node)
        elif node.kind == "texture":
            key = ("texture", str(node.parents.get("texture_signature") or node.key))
            heads.setdefault(key, node)
            groups.setdefault(key, []).append(node)
    for node in analysis.nodes:
        if node.kind == "body_fit" and ("shape", str(node.parents.get("body_id") or "")) in groups:
            groups[("shape", str(node.parents["body_id"]))].append(node)
    current: set = set()
    current_known = False
    needed: Optional[Set[str]] = None
    profile: Optional[Dict[str, Any]] = None
    try:
        profile = _profile_of(character_name, None)
        wanted, delivered = _delivered(character_name, profile=profile)
        current = {k for k in (wanted.shape, wanted.texture, delivered.shape, delivered.texture) if k}
        current_known = True
        needed = needed_shapes(character_name, profile=profile, wanted=wanted)
    except Exception:  # noqa: BLE001 — a marker, never a failure (then only the graph's verdict decides)
        logger.debug("Stored bodies of %s: the worn figure or a saved set not judged", character_name, exc_info=True)
    base_hairstyles: Dict[str, List[str]] = {}
    if any(kind == "base" for kind, _ in heads):
        try:
            from app.core import base_body, garment_hair
            prof = profile if profile is not None else _profile_of(character_name, None)
            for h_text, names in garment_hair.owned_head_names(character_name, prof).items():
                bsig = base_body.stored_base_of_head(character_name, h_text, profile=prof)
                if bsig:
                    base_hairstyles.setdefault(bsig, []).extend(names)
        except Exception:  # noqa: BLE001 — labels only, never a failure of the list
            logger.debug("Stored head-base names of %s unavailable", character_name, exc_info=True)
    root = artefact_graph._char_dir(character_name)
    saved = outfit_bodies._saved_outfits(character_name)
    out: List[Dict[str, Any]] = []
    for (kind, key), head in heads.items():
        group = groups[(kind, key)]
        if kind == "shape":
            record = artefact_graph._body_record(root, key)
            outfits = [str(head.parents.get("built_for") or "")] if head.parents.get("built_for") else []
        elif kind == "base":
            record, outfits = {}, []
        else:
            record = {}
            outfits = list(head.parents.get("outfits") or head.parents.get("built_on") or [])
        mtime = max(n.newest_mtime() for n in group)
        last = record.get("last_used") if isinstance(record.get("last_used"), str) else ""
        reachable = any(n.reachable for n in group if n.kind == head.kind)
        running = any(n.protected == "running" for n in group)
        is_current = kind != "base" and key in current
        history = (kind == "shape" and reachable and current_known and not is_current
                   and head.reason not in _SHAPE_NEEDED_REASONS)
        meshed = kind != "shape" or _shape_meshed(root, key)
        # Round 2026-11-25: a producible combination's shape is kept only when it is worn or a saved set's; a shape
        # never meshed (views only — a run superseded mid-way) is never needed by itself.
        spare = (kind == "shape" and reachable and needed is not None and not is_current and not history
                 and ((head.reason == "shape of a live outfit" and key not in needed) or not meshed))
        reason = HEAD_BASE_REASON if kind == "base" else head.reason
        if kind == "shape" and not meshed and not is_current and not running:
            reason = SHAPE_SUPERSEDED
        elif spare:
            reason = SHAPE_NOT_WORN
        if kind == "base":
            refusal = "head_base"
        elif running:
            refusal = "running"
        elif is_current:
            refusal = "current"
        elif reachable and not history and not spare:
            refusal = "needed"
        else:
            refusal = ""
        built_for = outfits[0] if outfits else ""
        entry: Dict[str, Any] = {
            "key": key, "kind": kind, "bytes": sum(n.size() for n in group),
            "built_for": built_for,
            "built_for_name": outfit_bodies.outfit_label(character_name, built_for, saved=saved)
            if built_for else "",
            "outfits": outfits,
            "last_used": last or (datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds")
                                  if mtime else ""),
            "reason": reason,
            "unneeded": kind == "base" or head.reason in _UNNEEDED_REASONS or spare or reason == SHAPE_SUPERSEDED,
            "deletable": not refusal, "refusal": refusal, "history": history,
            "spare": spare, "meshed": meshed,
            "running": running, "current": is_current,
            "_mtime": mtime,
        }
        if kind == "base":
            entry["hairstyles"] = sorted(base_hairstyles.get(key, []))
        out.append(entry)
    out.sort(key=lambda e: e["_mtime"], reverse=True)
    out.sort(key=lambda e: not e["current"])
    return [{k: v for k, v in e.items() if k != "_mtime"} for e in out]


def delete_stored(character_name: str, key: str) -> Dict[str, Any]:
    """The Figure tab's Delete of ONE stored body shape or texture body — an
    explicit collect (Ruling 5a). A base key (``base…``): refused with
    ``LookupError`` ``HEAD_BASE_KEPT`` (409 — the improvement "Clean up orphaned
    derived files", a standing one too, removes it, or the loss of that hairstyle;
    ``UnknownBody`` when nothing of it is stored). A texture key:
    ``outfit_bodies.delete_texture`` (``LookupError`` ``TEXTURE_NEEDED`` while
    a live outfit would be built on it, ``UnknownBody`` when nothing of it is
    stored). A shape (``ob…``): only while ``stored`` calls it deletable —
    ``LookupError`` ``SHAPE_NEEDED`` while an outfit would be built on it,
    ``SHAPE_CURRENT`` while the worn figure stands on it, ``STORED_RUNNING``
    while a run works on it; a shape kept only by an outfit model built on it
    (``history``) goes, that model with it; then ``outfit_bodies.delete`` (the
    body and its fits, ``artefact_graph.delete_body``). Judged and deleted
    under the character's Build lock (``figure_build.build_lock``, Ruling 10a),
    taken without waiting: ``LookupError`` ``BUILD_RUNNING`` while a Build
    holds it — so no Build plans on the body between the check and the delete.
    ``ValueError`` for a key of none of those shapes. Returns the delete report."""
    from app.core import base_body, figure_build, outfit_bodies
    base = base_body.is_base_signature(key)
    texture = base_body.is_texture_signature(key)
    if not base and not texture and not base_body.is_outfit_body_signature(key):
        raise ValueError(f"not a stored body or texture key: {str(key)[:40]!r}")
    lock = figure_build.build_lock(character_name)
    if not lock.acquire(blocking=False):
        raise LookupError(BUILD_RUNNING)
    try:
        if base:
            entry = next((e for e in stored(character_name) if e["kind"] == "base" and e["key"] == key), None)
            if entry is None:
                raise outfit_bodies.UnknownBody(f"No stored body {key}")
            raise LookupError(HEAD_BASE_KEPT)
        if texture:
            report = outfit_bodies.delete_texture(character_name, key)
        else:
            entry = next((e for e in stored(character_name) if e["kind"] == "shape" and e["key"] == key), None)
            if entry is None:
                raise outfit_bodies.UnknownBody(f"No stored body {key}")
            if not entry["deletable"]:
                raise LookupError({"running": STORED_RUNNING, "current": SHAPE_CURRENT}.get(entry["refusal"],
                                                                                          SHAPE_NEEDED))
            report = outfit_bodies.delete(character_name, key)
    finally:
        lock.release()
    invalidate()
    return report


def delete_preview(character_name: str, key: str) -> Dict[str, Any]:
    """What the Delete of ONE stored body shape or texture body would do — the in-app confirmation's content
    (Ruling A64), read-only: ``{key, kind, built_for_name, deletable, refusal, reason, history, files (paths
    relative to the character folder, every one inside it), bytes, outfit_models (names of the outfit models
    deleted with a shape), running (keys a run protects — skipped)}``. Nothing becomes due by the delete itself:
    a deletable entry is one no outfit would be built on now; an outfit that needs it later meshes or paints it
    anew. ``UnknownBody`` when nothing of it is stored, ``ValueError`` for a key of neither shape (a path, ``..``)."""
    from app.core import artefact_graph, base_body, outfit_bodies
    texture = base_body.is_texture_signature(key)
    if not texture and not base_body.is_outfit_body_signature(key):
        raise ValueError(f"not a stored body or texture key: {str(key)[:40]!r}")
    kind = "texture" if texture else "shape"
    entry = next((e for e in stored(character_name) if e["kind"] == kind and e["key"] == key), None)
    if entry is None:
        raise outfit_bodies.UnknownBody(f"No stored body {key}")
    files = (artefact_graph.texture_files(character_name, key) if texture
             else artefact_graph.delete_body_preview(character_name, key))
    saved = outfit_bodies._saved_outfits(character_name)
    names = [outfit_bodies.outfit_label(character_name, sig, saved=saved) or sig for sig in files["outfit_models"]]
    return {"key": key, "kind": kind, "built_for_name": entry["built_for_name"], "deletable": entry["deletable"],
            "refusal": entry["refusal"], "reason": entry["reason"], "history": entry["history"],
            "files": files["files"], "bytes": files["bytes"], "outfit_models": names, "running": files["running"]}
