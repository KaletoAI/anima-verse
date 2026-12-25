"""Resolve package-declared extension groups and mesh-operation identity."""
from dataclasses import asdict
import hashlib
import json


def _revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def _applicability_context(character_name, profile):
    """``(template_name, template, active_slots)`` the slot-owned rules
    (rigs, regions) are matched against: ``template`` carries only the
    template's ``features`` (no deep copy per character and poll),
    ``active_slots`` the ``id()`` of every slot that applies."""
    from app.core.body_slots import slots_for_character
    from app.models.character_template import template_features
    template_name = (profile.get("template") or "").strip()
    template = ({"features": template_features(template_name) or {}}
                if template_name else {})
    active_slots = {id(slot) for slot in slots_for_character(character_name, profile=profile)}
    return template_name, template, active_slots


def _rule_applies(slot, rule, values, profile, template_name, template, active_slots):
    """Whether a slot-owned declaration (a rig or a region) applies.

    ``rule.templates`` None = the slot must apply to the character
    (``active_slots``); otherwise the template selector decides. Every
    ``rule.applies_to`` condition must hold: ``attributes.<key>`` and the
    slot's own attribute names read ``values`` (the slot's stored values),
    any other key the profile."""
    from app.core.body_slots import normalize_condition_value
    from app.models.character_template import fragment_applies
    if rule.templates is None:
        if id(slot) not in active_slots:
            return False
    elif not template_name or not fragment_applies({"apply_to": rule.templates}, template_name, template):
        return False
    for key, allowed in rule.applies_to.items():
        value = (values.get(key[len("attributes."):]) if key.startswith("attributes.")
                 else values.get(key) if key in slot.attributes else profile.get(key))
        if normalize_condition_value(value) not in [normalize_condition_value(v) for v in allowed]:
            return False
    return True


def rig_groups_for(character_name, profile=None, mesh_variant=None):
    """Every extension group of a character: the packages' (``package_rig_groups_for``) and, last, the core's own
    mouth channel group (``mouth_channel.group``, Ruling A203) for a HUMANOID character only
    (``mouth_channel.for_character``): an animal or any other non-humanoid has no mouth group at all — not in
    this list, so not in its fingerprint, its lights or its validation context."""
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    from app.core import mouth_channel
    groups = package_rig_groups_for(character_name, profile, mesh_variant)
    if mouth_channel.for_character(character_name, profile):
        groups = groups + [mouth_channel.group(profile)]
    return groups


def package_rig_groups_for(character_name, profile=None, mesh_variant=None):
    """Applicable PACKAGE groups, with package physics defaults and ordered chains.

    Effective motion layers are resolved separately by motion_payload.
    Conditions use profile fields or ``attributes.<key>`` for this slot.
    A slot's procedural part (``mesh_part``) counts only where the mesh was
    rendered for it: ``mesh_variant`` is the token a stored model recorded
    (``model_refs.mesh_variant``); without it the worn outfit decides, the
    same rule that token follows. Where the part does not count, the slot's
    switch reads "off" for every condition, so no part op or part-only group
    is built over clothing or over anatomy the generator drew itself.
    """
    from app.core.body_slots import is_slot_exposed, mesh_part_active, mesh_variant_token
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    from app.plugins.registry import packages
    template_name, template, active_slots = _applicability_context(character_name, profile)
    groups = []
    for slot in (slot for package in packages() for slot in package.body_slots):
        values = (profile.get("body_slots") or {}).get(slot.id) or {}
        part_on = False
        if slot.mesh_part:
            part_on = (mesh_variant_token(slot) in mesh_variant if mesh_variant is not None
                       else mesh_part_active(slot, profile) and is_slot_exposed(slot, profile))
            if not part_on:
                values = {**values, slot.mesh_part.switch: "off"}
        for rig in slot.rigs:
            if _rule_applies(slot, rig, values, profile, template_name, template, active_slots):
                group = asdict(rig)
                # The clothing slots that cover this group, and those whose full cover hides it (``cover_state``).
                group["covered_by"] = list(slot.covered_by)
                group["hide_under"] = list(rig.hide_under)
                if part_on and rig.id in slot.mesh_part.rigs:
                    part = slot.mesh_part.rigs[rig.id]
                    if rig.op == "appendage_chain":
                        group["op"] = "attached_part"
                    group["params"] = dict(part["params"])
                    for param, mapping in part["attribute_params"].items():
                        selected = values.get(mapping["attribute"])
                        if selected in mapping["values"]:
                            group["params"][param] = mapping["values"][selected]
                groups.append(group)
    ordered = []
    while groups:
        ready = sorted([g for g in groups if not g["depends_on"] or any(
            parent["id"] == g["depends_on"] for parent in ordered)], key=lambda g: g["id"])
        if not ready:
            break
        ordered.extend(ready)
        groups = [g for g in groups if g not in ready]
    return ordered


def region_declarations_for(character_name, profile=None):
    """The regions every applicable body slot declares, by the rig rules
    (``_rule_applies`` over the slot's stored values), in declaration order.

    Each entry: ``{id: "<package>:<id>", slot, bone, offset, axis, depth,
    radius, cone_deg, funnel, accepts, min_length, compress_min, exposed_only,
    interaction_kinds, from_rig, covered_by, hide_under}`` — ``accepts`` the op names,
    ``radius`` / ``depth`` already multiplied by the slot's attribute values
    (``attribute_params``; an unmapped value multiplies by 1). Exposure is NOT
    decided here: a region stays listed under clothing, and the mesh part's
    switch is read as stored (the resolver applies ``exposed_only``)."""
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    from app.plugins.registry import packages
    template_name, template, active_slots = _applicability_context(character_name, profile)
    result = []
    for package in packages():
        for slot in package.body_slots:
            if not slot.regions:
                continue
            values = (profile.get("body_slots") or {}).get(slot.id) or {}
            for region in slot.regions:
                if not _rule_applies(slot, region, values, profile, template_name, template, active_slots):
                    continue
                sizes = {"radius": region.radius, "depth": region.depth}
                for param, mapping in region.attribute_params.items():
                    selected = values.get(mapping["attribute"])
                    if selected in mapping["values"]:
                        sizes[param] *= mapping["values"][selected]
                result.append({
                    "id": f"{package.id}:{region.id}", "slot": slot.id, "bone": region.bone,
                    "offset": list(region.offset), "axis": list(region.axis),
                    "depth": sizes["depth"], "radius": sizes["radius"],
                    "cone_deg": region.cone_deg, "funnel": region.funnel,
                    "accepts": list(region.accepts_ops), "min_length": region.min_length,
                    "compress_min": region.compress_min, "exposed_only": region.exposed_only,
                    "interaction_kinds": (list(region.interaction_kinds)
                                          if region.interaction_kinds is not None else None),
                    "from_rig": region.from_rig, "covered_by": list(slot.covered_by),
                    "hide_under": list(region.hide_under)})
    return result


def exposed_only_slots():
    """Clothing slots that cover a body slot carrying an ``exposed_only`` rig
    or an ``exposed_only`` region (a channel exists only uncovered,
    ``collision_channels.exposure``) in any loaded package, sorted — the
    pieces the item editor offers the ``exposed_detail`` switch for: a piece
    that shows the detail through keeps the channel as it keeps the group.
    Never names a group or a slot itself."""
    from app.plugins.registry import packages
    return sorted({cover for package in packages() for slot in package.body_slots
                   if any(rig.exposed_only for rig in slot.rigs)
                   or any(region.exposed_only for region in slot.regions)
                   for cover in slot.covered_by})


def clothing_lift_slots():
    """``{clothing slot: default lift}`` over every loaded package rig that
    declares ``clothing_lift_default`` (the largest default when two rigs
    name the same slot) — the pieces the item editor offers
    ``outfit_piece.lift`` for, with the placeholder it shows."""
    from app.plugins.registry import packages
    result = {}
    for package in packages():
        for slot in package.body_slots:
            for rig in slot.rigs:
                for cover, value in rig.clothing_lift_default.items():
                    result[cover] = max(result.get(cover, 0.0), value)
    return dict(sorted(result.items()))


def piece_lift(own, full, partial, lift_defaults):
    """THE effective lift of one worn piece against ``lift_defaults`` ({clothing slot: default}): only the slots
    that declare a default lift; the piece's own ``outfit_piece.lift`` replaces that default; a partial cover
    counts half. ``full`` / ``partial``: the slots the piece covers fully / partly. None when no slot is hit.
    Used by ``motion_payload`` (per group) and by the chest shaping (``bust_shaping.effective_lift``, A228)."""
    hit, half = set(full) & set(lift_defaults), False
    if not hit:
        hit, half = set(partial) & set(lift_defaults), True
    if not hit:
        return None
    value = own if own is not None else max(lift_defaults[slot] for slot in hit)
    return value / 2 if half else value


def motion_damping_slots():
    """Clothing slots that cover a body slot carrying a moving rig (one with
    chains) in any loaded package, sorted — where ``outfit_piece.motion_damping``
    has an effect. Never names a group or a slot itself."""
    from app.plugins.registry import packages
    return sorted({cover for package in packages() for slot in package.body_slots
                   if any(rig.chains for rig in slot.rigs) for cover in slot.covered_by})


def piece_covering_slots(occupied, outfit_piece):
    """Every clothing slot a worn piece touches: the slots it occupies (the
    outfit's ``pieces`` mapping and its own ``slots``) plus ``covers`` and
    ``partially_covers``. Not the cover rule of extension groups (``cover_state``)."""
    piece = outfit_piece or {}
    return (set(occupied) | set(piece.get("slots") or []) | set(piece.get("covers") or [])
            | set(piece.get("partially_covers") or []))


#: The three states of an extension group (or region) under the worn pieces (``cover_state``).
EXPOSED, COVERED, HIDDEN = "exposed", "covered", "hidden"


def _slot_names(values):
    return {str(v).strip().lower() for v in values or [] if str(v).strip()}


def cover_state(group, pieces, items, *, open_ids=()):
    """THE cover rule of every model consumer: ``exposed``, ``covered`` or ``hidden``.

    ``group`` needs ``covered_by`` and may carry ``hide_under`` and ``drape_collider``; ``pieces`` is
    ``{clothing slot: item id}``, ``items`` ``{item id: item}``; ``open_ids`` the pieces worn open (they cover
    nothing, Ruling A8). Every slot name is compared after ``strip().lower()``.

    Per worn piece, ON = the slots it occupies (its keys in ``pieces`` and its ``outfit_piece.slots``), FULL = ON
    plus ``covers``, PART = ``partially_covers``. No piece touches ``covered_by`` -> exposed. Otherwise hidden when
    a piece without ``outfit_piece.exposed_detail: true``

    * sits ON a declared ``hide_under`` slot — a piece that only ``covers`` such a slot lies over it from outside
      (trousers over the underwear slot) and leaves the group covered; or, without a declared ``hide_under``
      (every ``covered_by`` slot hides), covers one of them FULLY, as before ``hide_under`` existed;
    * or, for a group with ``drape_collider``, covers a ``covered_by`` slot FULLY in a mesh mode outside
      ``garment_set.BODY_COLLIDER_MODES`` (own mesh, shell, accessory): those meshes are built without the
      group as a collider, so the group would push through them.

    Else covered (a partial cover alone is never hidden)."""
    from app.core.garment_set import BODY_COLLIDER_MODES, piece_mesh_mode
    covered_by = _slot_names(group.get("covered_by"))
    if not covered_by:
        return EXPOSED
    declared = _slot_names(group.get("hide_under"))
    hide_under = declared or covered_by
    collider = bool(group.get("drape_collider"))
    opened = {str(i) for i in open_ids or ()}
    worn = {str(slot).strip().lower(): str(iid) for slot, iid in (pieces or {}).items() if iid}
    touched = False
    for item_id in sorted(set(worn.values()) - opened):
        piece = ((items or {}).get(item_id) or {}).get("outfit_piece") or {}
        on = {slot for slot, iid in worn.items() if iid == item_id} | _slot_names(piece.get("slots"))
        full = on | _slot_names(piece.get("covers"))
        part = _slot_names(piece.get("partially_covers"))
        if (full | part) & covered_by:
            touched = True
        if piece.get("exposed_detail") is True:
            continue
        if (on if declared else full) & hide_under:
            return HIDDEN
        if collider and full & covered_by and piece_mesh_mode(piece) not in BODY_COLLIDER_MODES:
            return HIDDEN
    return COVERED if touched else EXPOSED


def cover_state_for(group, profile, *, pieces=None, items=None):
    """``cover_state`` of ``group`` on a character: ``pieces`` None = the profile's ``equipped_pieces``; the pieces
    the profile wears open (``outfit_renderer.covering_pieces``) cover nothing. A free-text wardrobe has no pieces:
    dressed (``is_outfit_worn``) and a non-empty ``covered_by`` -> covered, else exposed — never hidden (free text
    knows no underwear). Every consumer that has a profile reads this, never ``cover_state`` directly."""
    from app.core.outfit_renderer import covering_pieces, is_free_text_wardrobe, is_outfit_worn
    profile = profile or {}
    if is_free_text_wardrobe(profile):
        return COVERED if is_outfit_worn(profile) and _slot_names(group.get("covered_by")) else EXPOSED
    source = profile.get("equipped_pieces") if pieces is None else pieces
    worn = {str(slot): str(iid) for slot, iid in (source or {}).items() if iid} if isinstance(source, dict) else {}
    if not worn:
        return EXPOSED
    if items is None:
        from app.core.motion_item_cache import item_snapshot
        items = item_snapshot()
    closed = set(covering_pieces(profile, worn).values())
    return cover_state(group, worn, items, open_ids=set(worn.values()) - closed)


def pieces_of(item_ids, items):
    """``{clothing slot: item id}`` of ``item_ids`` from each piece's ``outfit_piece.slots`` (lower case); a slot two
    pieces claim goes to the smaller id."""
    out = {}
    for item_id in sorted({str(i) for i in item_ids or () if i}):
        for slot in sorted(_slot_names((((items or {}).get(item_id) or {}).get("outfit_piece") or {}).get("slots"))):
            out.setdefault(slot, item_id)
    return out


def rig_groups_unclothed(character_name, profile=None):
    """The character's groups as they would be unclothed: every slot's separate mesh part counts where
    ``mesh_part_active`` holds, whatever is worn (``rig_groups_for`` with that mesh variant)."""
    from app.core.body_slots import mesh_part_active, mesh_variant_token
    from app.plugins.registry import packages
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    variant = "".join(mesh_variant_token(slot) for package in packages() for slot in package.body_slots
                      if slot.mesh_part and mesh_part_active(slot, profile))
    return rig_groups_for(character_name, profile, variant)


def hides_exposed_detail(groups, pieces, items):
    """Whether an outfit hides its ``exposed_only`` groups: True when ``cover_state`` of ANY ``exposed_only`` group
    (``rig_groups_for``, each with ``covered_by`` / ``hide_under``) under ``pieces`` (``{clothing slot: item id}``,
    ``items`` ``{item id: item}``) is ``hidden`` (a piece on a ``hide_under`` slot without
    ``outfit_piece.exposed_detail``, see there). A covered group stays."""
    return any(group.get("exposed_only") and cover_state(group, pieces, items) == HIDDEN for group in groups)


def extension_bone_names(character_name, profile=None):
    """Validation context: full names mapped to parent and group identity.

    The bones of every group the character's slots declare with their separate mesh part off AND on — never only
    the resolution of the outfit worn now: a stored model's bones follow the mesh it was rendered for (the base
    body shows the part its unclothed inputs carry, Ruling A49; an outfit model the part its own outfit leaves
    exposed), so a model built under one outfit is not refused while another is worn."""
    from app.core.body_slots import mesh_variant_token
    from app.plugins.registry import packages
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    every_part = "".join(mesh_variant_token(slot) for package in packages() for slot in package.body_slots
                         if slot.mesh_part)
    names = {}
    for variant in ("", every_part):
        for group in rig_groups_for(character_name, profile, variant):
            for chain in group["chains"]:
                for link in chain:
                    names.setdefault(link["bone"], {"parent": link["parent"], "group": group["id"]})
    return names


# Bump an operation when its builder changes geometry for the same declaration, so only that part variant rebuilds.
# What a part looks like is the package's: it raises ``build`` of its ``part_shapes`` entry instead.
# attached_part 7: the pods hang from the root instead of 3.5 cm below it (Ruling A65);
# 8: the fillet and open borders land on the skin with the body's normals (Ruling A65b).
# 9: open borders tuck under the skin on its weights; beyond the window the part stays closed (Ruling A65c).
# 10: no seam normal from an opposite skin wall, a wider midline ridge (Ruling A65d).
# 11: the window blends out, an inner wall moves with it, a border beside its skin stays inside (Ruling A65e).
# 12: the underside ridge starts at .5 and the web reaches .55, so the lifted junction shows no midline band (Ruling A88).
# 13: skin and inner wall are told apart before the window is flattened, so a wall the flattened skin passed is no
# skin for the field below the body (Ruling A98).
# 14: only the attachment loop lands on the skin and carries thigh weights; a hole loop away from the skin is
# closed, one on the skin keeps the part's side of the weights; the thigh reweight band grows with the part (A180).
# 15: the voxel grid's margin grows with the shaft (size 1.6 cut the tip flat), only the attachment loop takes the
# skin's weights, a closed hole takes the part's own, and a tip vertex off the chain fails the build.
# inset_part 4: the skin the mesher modelled in the region is levelled onto the surface around it before the part
# is built (Ruling A77). 5: the region and the part end before the channel between the legs closes, skin left deep
# beneath fades out instead of being lifted, and slivers are mended (Ruling A77b). 6: past the part's end the skin is
# levelled on down the channel to where the legs close over it, turned faces and slivers of the levelled skin are
# mended (Ruling A77c). 7: the op reports its opening (centre and inward axis in bind space) for a channel region
# declared ``from_rig`` — a build-6 sidecar lacks it. 8: the pelvis rule — a declared share of the part's skin
# weight on the pelvis bone, blended over a band around the welded border, so the opening region stays on the pelvis
# when the legs flex (Ruling A117). 9: the fit at the border (A169) — the inward-facing skin under the region stays
# (removing it opened the outer skin and cut a strip of skin loose), the band's weights are a harmonic blend on the
# welded mesh, the part is one-sided and carries the body's roughness.
PART_BUILDS = {"attached_part": 15, "inset_part": 9}
# The same for the other operations; pair_tip 1: a geometry apex (no colour
# marker) is a tip suggestion too, and the tip override moves it. 2: the tip
# settles onto the levelled skin and the levelling is measured in the frame
# taken before it; a tip that cannot be built fails alone, its pair group is
# still built (Ruling A109). pair_protrusion 1: the colour marker's reference
# skin tone ignores cells below the darkness gate (hair across the window,
# Ruling A120). 2: without a marker the pair is located by its measured outline
# (underside crease, side, inner edge, top line; apex in the middle) before the
# crest search (Ruling A160). 3: full weight over the whole outline, then a falloff
# into the torso, long upward and short below the crease (Ruling A164).
# 4: full weight inside the measured outline itself and inward up to a narrow strip
# at the sternum, the depth gate follows the underside down to the crease (Ruling A173).
# 5: a colour pair that does not stand out of its wall is no marker; the pair is placed
# from its shape (outline, else crest) instead of failing the group.
# 6: without a marker the tip is the surface point furthest in front of the wall along its full
# normal, followed from the crest down the blur scales (outline and crest alike).
# mouth_part 1: the skin cut along the measured lip line with a closed pouch behind it (Ruling A203).
# 2: the shape key ``mouth_open`` (the jaw's turn by the computed share, the upper lip's lift, the dome).
# 3: the bone Jaw owns the turn by computed weights, the shape key keeps the lift and the dome.
# 4: the lips' cut edge is a fillet with the mouth open, faces that would stand between the open walls are removed,
# the colour is read from the hit face's own material.
# 5: teeth, gums and a tongue (step 7, Ruling A206; the character's ``mouth_teeth`` options), the jaw opens 30 deg.
# 6: the channel axis tilts -20 degrees by default (2026-11-19).
# 7: the chin edge is the under-chin step, the cut skin keeps the surface's shading, the pouch stays behind the skin
#    at rest, visible skin is never "standing", and extension bones keep the cut lips apart (Ruling A208).
# 8: the nose tip is searched within ``nose_reach`` of the head joint's midplane (Ruling A213).
# 9: the cut skin's corner normals come from the source triangle that holds each face, not from whichever
#    triangle is nearest to the corner (a sawtooth band across the lips, Ruling A218).
OP_BUILDS = {**PART_BUILDS, "pair_protrusion": 7, "pair_tip": 2, "mouth_part": 9}


#: The ops whose look a package declares (``part_shapes``, ``registry.PartShape``).
SHAPED_OPS = ("attached_part", "inset_part")
#: Why such a part is not built: the installed package says nothing about its shape (a package older than this core).
PART_SHAPE_MISSING = "The package declares no shape for this part. Update the package, then rebuild the model."


def part_shape(group_id):
    """The ``PartShape`` an active package declares for the part of rig ``group_id``, None without one."""
    from app.plugins.registry import packages
    for package in packages():
        for slot in package.body_slots:
            if group_id in slot.part_shapes:
                return slot.part_shapes[group_id]
    return None


def with_part_shape(group):
    """``group`` for its Blender job: the package's shape with the group's own ``params`` over it. Any other op as it is."""
    if group.get("op") not in SHAPED_OPS:
        return group
    shape = part_shape(group["id"])
    if shape is None:
        raise ValueError(PART_SHAPE_MISSING)

    def over(base, own):
        return {**base, **{key: over(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict)
                           else value for key, value in own.items()}}
    return {**group, "params": over(shape.params, group.get("params") or {})}


def _shape_build(group):
    """``{"shape_build": n}`` for a part whose package raised the version of its shape, else {}."""
    shape = part_shape(group["id"]) if group.get("op") in SHAPED_OPS else None
    return {"shape_build": shape.build} if shape is not None and shape.build > 1 else {}


def extension_rig_fingerprint(groups, overrides=None):
    """Versioned identity of applicable declarations and model overrides."""
    geometry = [{**_shape_build(group), **{key: group[key] for key in ("id", "op", "chains", "params", "enabled", "flip", "template_source") if key in group},
                 **({"build": OP_BUILDS[group["op"]]} if group.get("op") in OP_BUILDS else {})}
                for group in groups]
    return _revision({"version": 19, "groups": sorted(geometry, key=lambda g: g["id"]),
                      "overrides": overrides or {}})


def model_extension_overrides(profile, signature):
    """Mesh switches for one model; absent signatures use declaration defaults."""
    return ((profile.get("model3d_opts") or {}).get("extension_rig_models") or {}).get(signature) or {}


#: Shown wherever an outfit model's group is off because the base is.
BASE_OFF_REASON = "Switched off on the base body"


def _base_signature_of(signature, meta):
    """The base model an outfit model ``signature`` is built on, or None
    (no base pipeline outfit, or a base itself)."""
    meta = meta or {}
    base = meta.get("base_signature")
    if not base or meta.get("base") or base == signature:
        return None
    return base


def inherited_extension_switches(profile, signature, meta, declarations):
    """``{group_id: {"enabled": False, "reason": BASE_OFF_REASON}}`` for each
    ``pair_tip`` group of ``declarations`` the base model switched off, when
    ``signature`` is an outfit model on the base body (``meta``) — that
    switch is the outfit's whatever its own says. {} otherwise."""
    base = _base_signature_of(signature, meta)
    if not base:
        return {}
    tips = {group["id"] for group in declarations or () if group.get("op") == "pair_tip"}
    return {group_id: {"enabled": False, "reason": BASE_OFF_REASON}
            for group_id, values in model_extension_overrides(profile, base).items()
            if group_id in tips and isinstance(values, dict) and values.get("enabled") is False}


def effective_extension_overrides(profile, signature, meta, declarations):
    """``model_extension_overrides`` of ``signature``, plus — for an outfit
    model on the base body (``meta`` names a ``base_signature`` and is no base
    itself) — what it takes from the base model for its ``pair_tip`` groups
    (``declarations``: the groups the model carries): the base's ``tip``
    override of every group the outfit sets none for (its tips and colour
    discs are those of the body it was painted onto), and the base's
    ``enabled: False`` (``inherited_extension_switches``), which the
    outfit's own switch cannot turn back on — one source of truth, so a
    base switched off is off on every outfit, built before or after."""
    own = model_extension_overrides(profile, signature)
    base = _base_signature_of(signature, meta)
    if not base:
        return own
    merged = {group_id: dict(values) for group_id, values in own.items() if isinstance(values, dict)}
    for group_id, values in model_extension_overrides(profile, base).items():
        if isinstance(values, dict) and "tip" in values and "tip" not in merged.get(group_id, {}):
            merged.setdefault(group_id, {})["tip"] = values["tip"]
    for group_id in inherited_extension_switches(profile, signature, meta, declarations):
        merged.setdefault(group_id, {})["enabled"] = False
    return merged


# Millimetres: the tip offset range per direction and the colour disc's
# diameter range, its soft-edge range and defaults (Blender clamps the same,
# ``extension_bones.TIP_OFFSET_MAX_MM``). Offsets 100 mm since 2026-12-10: a
# misplaced tip (a marker in the crease under the chest) sat 60-80 mm low.
TIP_OFFSET_MAX_MM = 100.0
DISC_DIAMETER_MM = (10.0, 50.0)
DISC_SOFT_MAX_MM = 10.0
DISC_DEFAULTS = {"enabled": False, "color": "#c07a72", "diameter_mm": 28.0, "soft_mm": 3.0}


def _finite_number(value, label):
    import math
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def validate_tip_override(value):
    """Clean one ``pair_tip`` group's ``tip`` override, or None for "none".

    ``{"offsets": [{"up", "out"}, {"up", "out"}], "mirror": bool, "disc":
    {"enabled", "color", "diameter_mm", "soft_mm"}}``, one offset per chain
    (the declaration's side order; ``out`` is away from the midline). Offsets
    are clamped to +-TIP_OFFSET_MAX_MM, the diameter to DISC_DIAMETER_MM, the
    soft edge to [0, DISC_SOFT_MAX_MM]; ``mirror`` makes the second side the
    first one's. Missing values take the defaults. A result equal to the
    defaults (no offset, no mirror, the default disc switched off) is None —
    "reset". ValueError for anything malformed."""
    import re
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"offsets", "mirror", "disc"}:
        raise ValueError("tip override accepts offsets, mirror and disc only")
    mirror = value.get("mirror", False)
    if type(mirror) is not bool:
        raise ValueError("tip mirror must be a boolean")
    rows = value.get("offsets", [])
    if not isinstance(rows, list) or len(rows) > 2:
        raise ValueError("tip offsets must be a list of at most two sides")
    offsets = []
    for index in range(2):
        row = rows[index] if index < len(rows) else {}
        if not isinstance(row, dict) or set(row) - {"up", "out"}:
            raise ValueError("a tip offset accepts up and out only")
        offsets.append({key: round(max(-TIP_OFFSET_MAX_MM, min(TIP_OFFSET_MAX_MM, _finite_number(
            row.get(key, 0), f"tip offset {key}"))), 3) for key in ("up", "out")})
    if mirror:
        offsets[1] = dict(offsets[0])
    raw_disc = value.get("disc", {})
    if not isinstance(raw_disc, dict) or set(raw_disc) - set(DISC_DEFAULTS):
        raise ValueError("tip disc accepts enabled, color, diameter_mm and soft_mm only")
    disc = dict(DISC_DEFAULTS)
    if "enabled" in raw_disc:
        if type(raw_disc["enabled"]) is not bool:
            raise ValueError("tip disc enabled must be a boolean")
        disc["enabled"] = raw_disc["enabled"]
    if "color" in raw_disc:
        if not isinstance(raw_disc["color"], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", raw_disc["color"]):
            raise ValueError("tip disc color must be #rrggbb")
        disc["color"] = raw_disc["color"].lower()
    if "diameter_mm" in raw_disc:
        disc["diameter_mm"] = round(max(DISC_DIAMETER_MM[0], min(DISC_DIAMETER_MM[1], _finite_number(
            raw_disc["diameter_mm"], "tip disc diameter_mm"))), 3)
    if "soft_mm" in raw_disc:
        disc["soft_mm"] = round(max(0.0, min(DISC_SOFT_MAX_MM, _finite_number(
            raw_disc["soft_mm"], "tip disc soft_mm"))), 3)
    cleaned = {"offsets": offsets, "mirror": mirror, "disc": disc}
    if not mirror and disc == DISC_DEFAULTS and all(v == 0 for row in offsets for v in row.values()):
        return None
    return cleaned


def migrate_extension_rig_models_once():
    """Copy retired character switches to stored full models, once by content.

    Runs before the legacy model-store import, so the signature that import
    will fill (the current outfit's) receives the switches as well. Pooled
    characters keep their models and may be revived, so they are included.
    """
    import copy
    from app.core.keyed_lock import keyed_lock
    from app.core.model3d import get_model3d_dir
    from app.core.model_refs import current_outfit_state, is_state_fork
    from app.models.character import (list_available_characters, get_character_dir,
                                      get_character_profile, save_character_profile)
    migrated = 0
    for name in list_available_characters(include_pooled=True):
        with keyed_lock("character_profile", name):
            profile = get_character_profile(name) or {}
            opts = dict(profile.get("model3d_opts") or {})
            if "extension_rig" not in opts:
                continue
            old = opts.pop("extension_rig")
            if old:
                models = dict(opts.get("extension_rig_models") or {})
                directory = get_model3d_dir(name)
                for suffix in ("*.glb", "*.fbx"):
                    for path in directory.glob(suffix):
                        if path.is_file() and not is_state_fork(path.stem):
                            models[path.stem] = copy.deepcopy(old)
                if any((get_character_dir(name) / "model").glob("model.*")):
                    models[current_outfit_state(name)[2]] = copy.deepcopy(old)
                opts["extension_rig_models"] = models
            profile["model3d_opts"] = opts
            if not save_character_profile(name, profile):
                raise RuntimeError("Character profile could not be saved during extension rig migration")
            migrated += 1
    return migrated


def resolved_extension_groups(character_name, profile=None, signature=None, mesh_variant=None,
                              overrides=None):
    """Return applicable groups with enabled/flip flags, including disabled ones.

    Overrides live per signature in the model options block. They affect mesh
    operations only; package applicability and motion defaults stay independent.
    ``mesh_variant`` is the stored model's token (see ``rig_groups_for``).
    ``overrides`` replaces the signature's own (``effective_extension_overrides``).
    A ``pair_tip`` group carries its ``tip`` override as ``tip_override``.
    """
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    if overrides is None:
        overrides = model_extension_overrides(profile, signature)
    result = []
    for group in rig_groups_for(character_name, profile, mesh_variant):
        override = overrides.get(group["id"]) or {}
        result.append({**group, "enabled": override.get("enabled", True) and all(
            parent["enabled"] for parent in result if parent["id"] == group["depends_on"]),
                       "flip": override.get("flip", False),
                       **({"tip_override": override.get("tip")} if group["op"] == "pair_tip" else {})})
    return result


#: Group keys ``motion_payload`` keeps out of its rev (their effect is in the payload itself).
_REV_EXCLUDED = ("hide_under", "drape_collider", "pose_requires")


# sag_max_deg bounds the whole chain static droop for each root chain.
MOTION_FIELDS = ("length", "girth", "freq_hz", "zeta", "gravity", "spill", "flatten", "stretch", "spread", "flatten_floor", "translate", "gain", "max_deg", "sag_max_deg", "spill_max_deg", "head_sag", "squash", "axis_gain", "rest_max_deg", "straighten_deg", "freetext_clothing_gain")


def control_allowed(group, field):
    """Resolve state aliases against the optional control declaration."""
    control = {"freq": "freq_hz", "rest_deg": "rest_max_deg"}.get(field, field)
    return group.get("controls") is None or control in group["controls"]


def declared_motion_groups():
    """All loaded declarations, including character-inapplicable groups."""
    from app.plugins import registry
    return sorted([{"id": rig.id, "controls": rig.controls,
                    "poses": {pose_id: dict(values) for pose_id, values in rig.poses.items()},
                    "preview_pose": rig.preview_pose,
                    "defaults": {key: (rig.squash[0] if key == "flatten_floor" and rig.flatten_floor is None else getattr(rig, key)) for key in MOTION_FIELDS}}
                   for package in registry.packages() for slot in package.body_slots
                   for rig in slot.rigs if rig.chains], key=lambda group: group["id"])


def validate_motion_overrides(section, *, character=False):
    """Validate partial physics overrides; sliders are character-only."""
    import math
    from app.plugins.registry import RigSpec
    if not isinstance(section, dict) or set(section) - {"groups"}:
        raise ValueError("extension_motion requires a groups object")
    groups = section.get("groups", {})
    if not isinstance(groups, dict):
        raise ValueError("extension_motion.groups must be an object")
    declarations = {group["id"]: group for group in declared_motion_groups()}
    for group_id, values in groups.items():
        if not isinstance(group_id, str) or not group_id or not isinstance(values, dict):
            raise ValueError("motion group overrides must be objects with non-empty ids")
        allowed = set(MOTION_FIELDS) | ({"bounce", "weight"} if character else set())
        if set(values) - allowed:
            raise ValueError("unknown motion physics field")
        for key in values:
            if not control_allowed(declarations.get(group_id, {}), key):
                raise ValueError(f"extension_motion.{group_id}.{key} is not allowed")
        for key in ("bounce", "weight"):
            if key in values:
                value = values[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not .5 <= value <= 1.5:
                    raise ValueError(f"{key} outside allowed range")
        RigSpec.parse({"id": group_id, "op": "validation",
                       "chains": [[{"bone": "ValidationBone", "parent": "Hips"}]], **values})


def motion_payload(character_name, profile=None, *, apply_clothing=True, apply_states=True, preview_states=None,
                   preview_poses=None):
    """Package → world → attribute multipliers → raw character → bounce/weight → clothing → state; mesh-independent.

    Each package group carries its effective ``op`` (``rig_groups_for``); hair groups carry none.

    Hair: the served HairDeck fit's spring chains (``hair_motion.motion_groups``, groups ``hair_c<CC>``) are merged
    after the package groups, also for a character without any package group; none of the layers apply to them.

    Clothing: the product of the covering pieces' ``motion_damping`` (or the
    free-text gain) scales gain, max_deg, translate and spill and makes
    freq_hz/zeta stiffer by 1/sqrt(factor); the strongest covering piece's
    ``lift`` (absent = the group's ``clothing_lift_default`` for that slot,
    half for a partial cover) scales gravity and sag_max_deg by (1 - lift) and
    adds lift * rest_max_deg to the rest angle before its clamp (not for a piece that
    shapes the chest under it, A228 ``bust_shaping``: its lift is in the rest geometry).

    Leather (``garment_template.holds_body``: a template piece of a leather fabric, no jacket or cape) that fully covers a
    group holds it in its bind pose, whatever its damping, lift or the states say: the piece moves only as a whole.

    State: each active state names a pose per group (``bone_pose`` = {group: pose id}); the pose's values come from
    the group's declaration (``rigs[].poses``): rest angle = the largest, the other fields multiply, ``rigid`` =
    the largest (0 without a pose). A pose id the group does not declare (any more) is ignored.

    ``preview_poses`` (``{group id: pose id}``, the Places preview's pose pickers) applies like one more state whose
    ``bone_pose`` it is; an unknown group or pose is ignored the same way.

    Cover (``cover_state_for`` over the worn pieces; ``exposed`` without ``apply_clothing``): a pose the group
    declares ``requires: exposed`` is skipped while the group is covered or hidden and is reported in ``held``
    (``{group: {pose, state, by: [the covering pieces]}}``, only when not empty); a COVERED group with a
    ``drape_collider`` rests in its bind pose (gain, swing, sag, spill, gravity and rest angle 0) — the drape laid
    the cloth over it there."""
    import math
    from app.core import config
    from app.core.body_slots import slots_for_character
    from app.core.motion_item_cache import item_snapshot
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    from app.core import hair_motion
    # Without the core's mouth channel: its jaw bone has no motion of its own (the renderers turn it).
    from app.core import mouth_channel
    declarations = [g for g in rig_groups_for(character_name, profile) if g.get("op") != mouth_channel.OP]
    scale = profile.get("motion_gravity_scale", 1)
    try:
        scale = float(scale)
        if not math.isfinite(scale):
            scale = 1.0
        scale = max(0.0, min(3.0, scale))
    except (TypeError, ValueError):
        scale = 1.0
    # Core hair (not a package): the served HairDeck fit's spring chains, untouched by the layers below.
    hair = hair_motion.motion_groups(hair_motion.served_chains(character_name, profile),
                                     hair_motion.worn_settings(character_name, profile), gravity_scale=scale)
    if not declarations:
        # Without hair the rev stays the one a character without groups always had.
        return {"rev": _revision({"declarations": [], **({"hair": hair} if hair else {})}), "groups": dict(hair)}
    world = config.get("extension_motion.groups", {}) or {}
    equipment = (profile.get("equipped_pieces") or {}) if apply_clothing else {}
    pieces = {}
    items = item_snapshot() if equipment else {}
    for iid in sorted(set(equipment.values())):
        item = items.get(iid)
        if item and item.get("outfit_piece"):
            op = item["outfit_piece"]
            pieces[iid] = {key: op.get(key, 1 if key == "motion_damping" else [])
                           for key in ("motion_damping", "covers", "partially_covers")}
            # Absent = the group's ``clothing_lift_default`` for the slot.
            pieces[iid]["lift"] = op.get("lift")
            from app.core import bust_shaping, garment_template
            if garment_template.holds_body(garment_template.params_of(item)):
                pieces[iid]["holds"] = True
            pieces[iid]["shapes"] = bust_shaping.shapes_chest(item) and \
                bust_shaping.character_shaped(character_name, profile)
            pieces[iid]["occupied_slots"] = sorted(slot for slot, worn in equipment.items() if worn == iid)
    slots = slots_for_character(character_name, profile=profile)
    attributes = {rig.id: ((profile.get("body_slots") or {}).get(slot.id) or {})
                  for slot in slots for rig in slot.rigs}
    coverage = {rig.id: list(slot.covered_by) for slot in
                slots for rig in slot.rigs}
    from app.core.prompt_filters import BONE_POSE_FIELDS, POSE_RIGID, collect_bone_poses, valid_bone_pose_number
    if preview_states is not None:
        from app.core.prompt_filters import load_filters
        selected = set(preview_states)
        states = sorted([{"id": row["id"], "bone_pose": row.get("bone_pose") or {}}
                         for row in load_filters() if row["id"] in selected],
                        key=lambda row: row["id"])
    else:
        states = collect_bone_poses(character_name, profile.get("current_location", ""), profile=profile) if apply_states else []
    # Only the pairs a group of this character declares: an unknown one changes nothing, not even the rev.
    picked = {group["id"]: pose_id for group in declarations for group_id, pose_id in (preview_poses or {}).items()
              if group_id == group["id"] and isinstance(pose_id, str) and pose_id in (group.get("poses") or {})}
    if picked:
        states = [*states, {"id": "", "bone_pose": picked}]
    groups = {}
    held = {}
    cover_items = items if equipment else {}
    for group in declarations:
        if not group["chains"]:
            continue
        worn = cover_state_for(group, profile, pieces=equipment, items=cover_items) if apply_clothing else EXPOSED
        values = {key: group[key] for key in MOTION_FIELDS}
        values.update({key: value for key, value in world.get(group["id"], {}).items()
                       if key in MOTION_FIELDS and control_allowed(group, key)})
        inherited_floor = values["flatten_floor"] is None
        if inherited_floor:
            values["flatten_floor"] = values["squash"][0]
        floor_multiplier = 1.0
        for key, choices in group.get("attribute_profiles", {}).items():
            selected = attributes.get(group["id"], {}).get(key)
            if selected is None:
                continue
            for field, multiplier in choices.get(str(selected), {}).items():
                values[field] *= multiplier
                if field == "flatten_floor":
                    floor_multiplier *= multiplier
        # Multipliers may exceed absolute limits; enforce the physics contract.
        for key in ("gain", "flatten", "stretch", "spread", "flatten_floor", "spill", "translate", "head_sag"):
            values[key] = min(1.0, values[key])
        for key in ("max_deg", "sag_max_deg", "spill_max_deg"):
            values[key] = min(180.0, values[key])
        overrides = ((profile.get("model3d_opts") or {}).get("extension_motion") or {}).get(group["id"], {})
        overrides = {key: value for key, value in overrides.items() if control_allowed(group, key)}
        values.update({key: value for key, value in overrides.items() if key in MOTION_FIELDS})
        if inherited_floor and "flatten_floor" not in overrides:
            values["flatten_floor"] = min(1.0, values["squash"][0] * floor_multiplier)
        bounce, weight = overrides.get("bounce", 1), overrides.get("weight", 1)
        for key in ("gain", "max_deg"):
            values[key] *= bounce
        for key in ("freq_hz", "zeta"):
            values[key] *= bounce ** -.5
        for key in ("gravity", "sag_max_deg", "spill_max_deg", "flatten", "stretch", "translate"):
            values[key] *= weight
        for key in ("gain", "flatten", "stretch", "translate"):
            values[key] = min(1.0, values[key])
        for key in ("max_deg", "sag_max_deg", "spill_max_deg"):
            values[key] = min(180.0, values[key])
        free_text = any(isinstance(profile.get(key), str) and profile[key].strip()
                        for key in ("outfit_description", "outfit_worn"))
        factor = values["freetext_clothing_gain"] if apply_clothing and not pieces and free_text else 1.0
        targets = set(coverage.get(group["id"], []))
        lift_defaults = group.get("clothing_lift_default") or {}
        lift = rest_lift = 0.0
        held_still = False
        for piece in pieces.values():
            f = piece["motion_damping"]
            full = targets.intersection(set(piece["covers"]) | set(piece["occupied_slots"]))
            held_still = held_still or bool(full and piece.get("holds"))
            partial = targets.intersection(piece["partially_covers"])
            if full:
                factor *= f
            elif partial:
                factor *= 1 - (1 - f) / 2
            # Lift (``piece_lift``): the strongest piece wins. A228: a piece that shapes the chest under it
            # (``bust_shaping``) already lifts the rest geometry — it reduces the sag but raises no rest angle.
            value = piece_lift(piece["lift"], full, partial, lift_defaults)
            if value is not None:
                lift = max(lift, value)
                if not piece["shapes"]:
                    rest_lift = max(rest_lift, value)
        # The clothing factor holds the whole motion like ``bounce`` does:
        # amplitude, swing limit, follow-through and outward spill shrink,
        # the spring gets stiffer and better damped by 1/sqrt(factor).
        for key in ("gain", "max_deg", "translate", "spill"):
            values[key] *= factor
        if factor < 1:
            # Zero stops the motion anyway; the floor keeps 0 * inf out.
            for key in ("freq_hz", "zeta"):
                values[key] *= max(factor, 1e-4) ** -.5
        # Lift carries the group: less static sag and a raised rest angle.
        for key in ("gravity", "sag_max_deg"):
            values[key] *= 1 - lift
        # States NAME a pose the package declares for the group (``rigs[].poses``); its values apply as the raw
        # state values once did: the largest rest angle, the product of the multipliers, the largest ``rigid``.
        rest = None
        rigid = 0.0
        declared_poses = group.get("poses") or {}
        requires = group.get("pose_requires") or {}
        for state in states:
            pose_id = state["bone_pose"].get(group["id"])
            pose = declared_poses.get(pose_id) if isinstance(pose_id, str) else None
            if not isinstance(pose, dict):
                continue
            if requires.get(pose_id) == EXPOSED and worn != EXPOSED:
                held.setdefault(group["id"], {"pose": pose_id, "state": worn,
                                              "by": _covering_items(group, profile, equipment, cover_items)})
                continue
            for field, multiplier in pose.items():
                if field == POSE_RIGID:
                    rigid = max(rigid, min(1.0, max(0.0, float(multiplier))))
                    continue
                if field not in BONE_POSE_FIELDS or not control_allowed(group, field):
                    continue
                if not valid_bone_pose_number(multiplier, signed=field == "rest_deg"):
                    continue
                if field in ("length", "girth") and not .5 <= multiplier <= 2:
                    continue
                if field == "rest_deg":
                    rest = max(rest if rest is not None else multiplier, multiplier)
                else:
                    target = "freq_hz" if field == "freq" else field
                    values[target] = 0 if multiplier == 0 else values[target] * multiplier
        # Clamp EFFECTIVE values after all layers; finite factors may overflow.
        for field, upper in {"freq_hz": 20, "zeta": 10, "gravity": 10,
                             "gain": 1, "flatten": 1, "stretch": 1, "spread": 1, "flatten_floor": 1, "spill": 1, "translate": 1, "head_sag": 1}.items():
            values[field] = max(0.0, min(float(upper), values[field]))
        for field in ("length", "girth"):
            values[field] = max(.25, min(4., values[field]))
        values["gravity_scale"] = scale
        if worn == COVERED and group.get("drape_collider"):
            # Under cloth the drape shaped the fabric over the bind pose: the invisible part stays exactly there.
            for key in ("gain", "max_deg", "translate", "spill", "gravity", "sag_max_deg", "spill_max_deg"):
                values[key] = 0.0
            rest, rest_lift = 0.0, 0.0
        elif held_still:
            # Leather keeps the shape it was made in: the body under it neither swings, sags nor flattens in any pose.
            for key in ("gain", "max_deg", "translate", "spill", "gravity", "sag_max_deg", "spill_max_deg", "flatten", "stretch"):
                values[key] = 0.0
            rest, rest_lift = 0.0, 0.0
        groups[group["id"]] = {
            # The effective op (``rig_groups_for``: attached_part where the
            # mesh part turns the chain into one) — what a channel accepts.
            "op": group["op"],
            "bones": [link["bone"] for chain in group["chains"] for link in chain],
            **values, "scale_axis": group["scale_axis"], "rigid_tail": group["rigid_tail"],
            # 1 = a rigid shaft moving only at its root link (the active poses' largest ``rigid``; 0 without one).
            "rigid": rigid,
            "rest_deg": max(-values["rest_max_deg"], min((rest or 0) + rest_lift * values["rest_max_deg"], values["rest_max_deg"])),
        }
    groups.update(hair)
    # The cover fields act only through the result (the pose gate and the rest under cloth in ``groups``, the
    # held pose in ``held``), both part of ``inputs``: kept out of the hashed declarations, a figure without a
    # held pose keeps its rev.
    inputs = {"declarations": [{key: value for key, value in group.items() if key not in _REV_EXCLUDED}
                               for group in declarations],
              "world": world, "equipment": equipment,
              "pieces": pieces, "coverage": coverage, "attributes": attributes,
              "character": (profile.get("model3d_opts") or {}).get("extension_motion") or {},
              "gravity_scale": scale, "states": states, "groups": groups}
    if hair:
        inputs["hair"] = hair
    if held:
        inputs["held"] = held
    return {"rev": _revision(inputs), "groups": groups, **({"held": held} if held else {})}


def _covering_items(group, profile, equipment, items):
    """The worn pieces that cover ``group`` (each alone not ``exposed`` by ``cover_state_for``), sorted."""
    out = []
    for item_id in sorted({str(i) for i in (equipment or {}).values() if i}):
        own = {slot: iid for slot, iid in equipment.items() if str(iid) == item_id}
        if cover_state_for(group, profile, pieces=own, items=items) != EXPOSED:
            out.append(item_id)
    return out


def extension_metadata(character_name, profile=None, signature=None, mesh_variant=None):
    """Reserved sidecar state; P0 never claims an application succeeded.
    ``mesh_variant`` is the stored model's token (see ``rig_groups_for``)."""
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    groups = rig_groups_for(character_name, profile, mesh_variant)
    from app.core import mouth_channel
    packaged = [g for g in groups if g["op"] != mouth_channel.OP]
    overrides = model_extension_overrides(profile, signature)
    return {"fingerprint": extension_rig_fingerprint(groups, overrides),
            "groups": [g["id"] for g in groups],
            "group_ops": {g["id"]: g["op"] for g in groups},
            "group_params": {g["id"]: g["params"] for g in groups if g["op"] in PART_BUILDS},
            "attempted": False,
            # The core's mouth channel alone leaves the placeholder as it was for a character without groups.
            "status": "not_found" if packaged else "none_applicable",
            "reason": "No extension operation has run" if packaged else "",
            "metrics": {}, "per_tier": {}}
