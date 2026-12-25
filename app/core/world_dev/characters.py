"""World Dev tools: creating and changing a character, forms of address, secrets."""
from __future__ import annotations

import copy
import json
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app.core import world_dev_completeness as completeness
from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _bool, _is_num, _only_keys, _str
from app.core.world_dev.common import _cap_lines, _real_rooms, _short, _warn_suffix
from app.core.world_dev.registry import _Step, _tool, ToolRefusal
from app.core.world_dev.systems import _rule_refs

logger = get_logger("world_dev_tools")


# ── Character writes ─────────────────────────────────────────────────────

#: Keys of a create_character draft besides the template fields.
_CHAR_DRAFT_SPECIAL = {"character_name", "template", "outfits", "body_slots",
                       "home_location", "home_room", "daily_schedule", "wear",
                       "known_places"}
#: update_character patch keys for home and daily schedule -> the draft key
#: world_dev_apply._apply_home_and_schedule reads.
#: Exactly one spelling each (the tool signature's); the draft spellings
#: home_location / daily_schedule are refused in a patch, so two spellings
#: of one value can never silently override each other.
_HOME_PATCH_KEYS = {"home": "home_location", "home_room": "home_room",
                    "schedule": "daily_schedule", "known_places": "known_places"}
#: Draft keys of the home group -> the patch / argument key to use instead.
_HOME_DRAFT_SPELLINGS = {"home_location": "home", "daily_schedule": "schedule"}
_OUTFIT_KEYS = {"name", "outfit", "pieces"}
#: Outfit keys of the old outfit-type model: no reader exists any more (an
#: outfit is chosen by the wardrobe and outfit compliance, never by place or
#: activity) — refused with their own text, never dropped in silence.
_DEAD_OUTFIT_KEYS = ("locations", "activities", "excluded_locations")
_PIECE_KEYS = {"item_id", "slots", "name", "prompt_fragment", "description",
               "covers", "partially_covers"}


def character_templates() -> List[Dict[str, Any]]:
    """The templates create_character offers, by name: ``[{name, label,
    outfits}]`` — the selectable character templates without the
    temporary-NPC feature (a temporary NPC comes from the NPC pipeline,
    npc_ops, which owns its slot, home and rhythm); ``outfits`` says whether
    the template has the outfit system (``features.outfit_system_enabled``
    not false), i.e. whether a character of it can be given outfits."""
    from app.core.world_dev_apply import _template_has_wardrobe
    from app.models.character_template import get_template, list_templates
    out = []
    for t in list_templates("character"):
        tmpl = get_template(t["name"]) or {}
        if (tmpl.get("features") or {}).get("temporary_npc"):
            continue
        out.append({"name": t["name"], "label": str(t.get("label") or t["name"]),
                    "outfits": _template_has_wardrobe(t["name"])})
    return sorted(out, key=lambda t: t["name"])


def _templates_line(templates: List[Dict[str, Any]]) -> str:
    return ", ".join(f"{t['name']} ({'outfits' if t['outfits'] else 'no outfits'})"
                     for t in templates)


def _refuse_outfits(template: str, templates: List[Dict[str, Any]]) -> None:
    """A template without the outfit system takes no outfits — refused before
    any write (apply_character would only drop them with a warning)."""
    with_outfits = [t["name"] for t in templates if t["outfits"]]
    raise ToolRefusal(f"template {template!r} has no outfit system — a character of "
                      f"it cannot be given outfits; templates with outfits: "
                      + (", ".join(with_outfits) or "none"))


def _template_fields(template: str) -> Dict[str, Dict[str, Any]]:
    """Every field of the (merged) character template by key; {} when the
    template does not exist."""
    from app.models.character_template import get_template
    out: Dict[str, Dict[str, Any]] = {}
    for section in (get_template(template) or {}).get("sections", []) or []:
        for field in section.get("fields", []) or []:
            key = str(field.get("key") or "")
            if key:
                out[key] = field
    return out


def _field_store(field: Dict[str, Any]) -> str:
    """Where a template field's value lives: "soul" (a soul section file),
    "config", "status" (a stat inside profile.status_effects) or
    "profile"."""
    if field.get("source_file"):
        return "soul"
    store = str(field.get("store") or "")
    if store == "config":
        return "config"
    if store == "status_effects":
        return "status"
    return "profile"


def _settable_fields(template: str) -> Dict[str, Dict[str, Any]]:
    """Every field of the template the free tools may set: all except
    readonly ones and the identity keys (character_name, template); soul
    fields included."""
    return {k: f for k, f in _template_fields(template).items()
            if not f.get("readonly") and k not in ("character_name", "template")}


def _check_stat_value(key: str, value: Any) -> None:
    """A stat is a whole number 0-100 (the range every stat reader clamps
    to)."""
    # Range first: the whole-number test converts, which a huge integer
    # (10**400) would overflow.
    if not _is_num(value) or not 0 <= value <= 100 or float(value) != int(value):
        raise ToolRefusal(f"'{key}' must be a whole number 0-100")


def _write_char_fields(name: str, prof: Dict[str, Any], cfg: Dict[str, Any],
                       stats: Dict[str, Any]) -> None:
    """One read-modify-write of a character's profile and config under the
    profile lock: profile keys set, ``status_effects`` merged with
    ``stats`` (whole numbers), config keys set — raw JSON values, numbers
    stay numbers. A save that reports False is a ValueError."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import (get_character_config, get_character_profile,
                                      save_character_config, save_character_profile)
    if not (prof or cfg or stats):
        return
    with keyed_lock("character_profile", name):
        if prof or stats:
            profile = copy.deepcopy(get_character_profile(name) or {})
            profile.update(copy.deepcopy(prof))
            if stats:
                cur = profile.get("status_effects")
                merged = dict(cur) if isinstance(cur, dict) else {}
                merged.update({k: int(v) for k, v in stats.items()})
                profile["status_effects"] = merged
            # Soul values are injected on read; they never go back through a
            # profile save (the MD file is the source).
            template = str(profile.get("template") or "")
            for k, f in _template_fields(template).items():
                if f.get("source_file"):
                    profile.pop(k, None)
            if not save_character_profile(name, profile):
                raise ValueError(f"the profile of {name} was not stored")
        if cfg:
            config = copy.deepcopy(get_character_config(name) or {})
            config.update(copy.deepcopy(cfg))
            if not save_character_config(name, config):
                raise ValueError(f"the config of {name} was not stored")


def _same_option(value: Any, option: Any) -> bool:
    """A value matches a select option only with the option's own JSON type
    (the number 2 for importance, never the string "2"; never a bool)."""
    if isinstance(option, str):
        return isinstance(value, str) and value == option
    if _is_num(option):
        return _is_num(value) and float(value) == float(option)
    return False


def _expression_set_keys() -> List[str]:
    from app.core.expression_sets import sets_payload
    return sorted(sets_payload())


def _animation_set_keys() -> List[str]:
    from app.core.animation_sets import available_sets
    return list(available_sets())


# A select field's ``source`` -> the values the editor offers for it.
_SELECT_SOURCES: Dict[str, Callable[[], List[str]]] = {
    "expression_sets": _expression_set_keys,
    "animation_sets": _animation_set_keys,
}


def _select_values(field: Dict[str, Any]) -> Optional[List[Any]]:
    """The values a select field takes: its fixed option values (no
    ``source``), the resolved source list (``source`` set), None when it
    has neither or names a source this tool cannot resolve."""
    source = field.get("source")
    if source:
        resolve = _SELECT_SOURCES.get(str(source))
        return list(resolve()) if resolve else None
    options = [o["value"] for o in field.get("options") or []
               if isinstance(o, dict) and "value" in o]
    return options or None


_LEAD_TOKEN = re.compile(r"\{([A-Za-z0-9_]+)\}")


def _appearance_lead_error(key: str, field: Dict[str, Any], value: Any) -> Optional[str]:
    """If ``field`` declares a non-empty ``lead`` prefix and ``value`` is a
    non-empty string, require ``value`` to begin with that lead (case-
    insensitive after stripping) and contain every ``{token}`` in it.
    Returns a refusal message on mismatch, else None."""
    lead = str(field.get("lead") or "")
    if not lead.strip() or not isinstance(value, str) or not value.strip():
        return None
    norm_val = value.strip().lower()
    norm_lead = lead.strip().lower()
    tokens = _LEAD_TOKEN.findall(lead)
    if norm_val.startswith(norm_lead) and all(f"{{{t}}}".lower() in norm_val for t in tokens):
        return None
    if tokens:
        names = (tokens[0] if len(tokens) == 1
                 else ", ".join(tokens[:-1]) + f" and {tokens[-1]}")
        why = (f" — the server fills them from {names}; "
               f"never write {names} as words")
    else:
        why = ""
    example = lead + ("distinctive details, ..." if lead.endswith(" ")
                      else " distinctive details, ...")
    return f'{key} must start with the placeholders "{lead}"{why}. Example: "{example}"'


def _check_field_value(key: str, field: Dict[str, Any], value: Any) -> None:
    """The template field type decides what a value may be:
    text/textarea -> string; number -> number; select with fixed options (no
    ``source``, no ``allow_custom``) -> one of the option values in the
    option's JSON type; fixed options + ``allow_custom`` -> any string; a
    select with a ``source`` -> "" (derived automatically) or one of the
    source's values; a select with neither -> refused (its values come from
    live backends); season_day -> a "<season>:<day>" of this world's
    calendar ("" clears it). A field type this tool does not know is refused
    rather than stored unchecked. A stat (store status_effects) is a whole
    number 0-100."""
    if _field_store(field) == "status":
        _check_stat_value(key, value)
        return
    kind = str(field.get("type") or "")
    if kind in ("text", "textarea"):
        if not isinstance(value, str):
            raise ToolRefusal(f"'{key}' must be a string")
        err = _appearance_lead_error(key, field, value)
        if err:
            raise ToolRefusal(err)
        return
    if kind == "number":
        if not _is_num(value):
            raise ToolRefusal(f"'{key}' must be a number")
        return
    if kind == "select":
        values = _select_values(field)
        if values is None:
            raise ToolRefusal(f"'{key}' cannot be checked here — set it in the "
                              "character editor")
        if field.get("source"):
            if not isinstance(value, str) or (value and value not in values):
                raise ToolRefusal(f"'{key}' must be one of: "
                                  + ", ".join(json.dumps(v, ensure_ascii=False)
                                              for v in [""] + list(values)))
            return
        if not field.get("allow_custom"):
            if not any(_same_option(value, o) for o in values):
                raise ToolRefusal(f"'{key}' must be one of: "
                                  + ", ".join(json.dumps(o, ensure_ascii=False)
                                              for o in values))
            return
        if not isinstance(value, str):
            raise ToolRefusal(f"'{key}' must be a string")
        return
    if kind == "season_day":
        from app.core.game_time import get_calendar, parse_season_day
        if not isinstance(value, str) or (value.strip()
                                          and parse_season_day(value) is None):
            seasons = ", ".join(f"{s.key} 1-{s.days}" for s in get_calendar().seasons)
            raise ToolRefusal(f"'{key}' must be \"<season>:<day>\" of this world's "
                              f"calendar ({seasons}), e.g. \"spring:14\"")
        return
    raise ToolRefusal(f"'{key}' (field type {kind or 'unknown'}) cannot be set "
                      "with this tool")


def _check_str_list(value: Any, what: str) -> None:
    if value is not None and (not isinstance(value, list)
                              or not all(isinstance(v, str) for v in value)):
        raise ToolRefusal(f"'{what}' must be a list of strings")


def _storable_piece_slots(profile: Dict[str, Any]) -> List[str]:
    """The clothing slots a new outfit piece of this (would-be) profile may
    name: the character's slots (``body_slots.piece_slots_for_profile``: the
    species', else the core ones) that the catalog can store — it keeps only
    core slots (``inventory._clean_piece_slots``), so a species slot outside
    them could never be stored. One list for describe_template and
    _check_outfits."""
    from app.core.body_slots import piece_slots_for_profile
    from app.models.inventory import VALID_PIECE_SLOTS
    return [s for s in piece_slots_for_profile(profile) if s in VALID_PIECE_SLOTS]


_NO_STORABLE_SLOTS = ("this template has no clothing slots the catalog can store "
                      "— give existing pieces by item_id only")


def _check_outfits(outfits: Any, allowed: Sequence[str]) -> None:
    """Shape of the draft's outfits; a piece is either a NEW piece {slots,
    name, ...} or an existing catalog piece {item_id}. A new piece's slots
    come from ``allowed`` (``_storable_piece_slots`` of the character)."""
    from app.models.inventory import get_item
    if not isinstance(outfits, list):
        raise ToolRefusal("'outfits' must be a list of outfit objects")
    for i, outfit in enumerate(outfits):
        where = f"outfits[{i}]"
        if not isinstance(outfit, dict):
            raise ToolRefusal(f"{where} must be an object")
        for key in _DEAD_OUTFIT_KEYS:
            if key in outfit:
                raise ToolRefusal(f"{where}: outfits are not bound to places or "
                                  f"activities — leave out '{key}'")
        _only_keys(outfit, _OUTFIT_KEYS, where)
        try:
            _str(outfit, "name", required=True)
            _str(outfit, "outfit")
        except ToolRefusal as exc:
            raise ToolRefusal(f"{where}: {exc}")
        pieces = outfit.get("pieces")
        if pieces is None:
            continue
        if not isinstance(pieces, list):
            raise ToolRefusal(f"{where}.pieces must be a list of piece objects")
        for j, piece in enumerate(pieces):
            pw = f"{where}.pieces[{j}]"
            if not isinstance(piece, dict):
                raise ToolRefusal(f"{pw} must be an object")
            _only_keys(piece, _PIECE_KEYS, pw)
            try:
                if piece.get("item_id") is not None:
                    iid = _str(piece, "item_id", required=True)
                    item = get_item(iid)
                    if not item or item.get("category") != "outfit_piece":
                        raise ToolRefusal(f"no outfit piece with item_id {iid!r}")
                    if set(piece) - {"item_id"}:
                        raise ToolRefusal("an existing piece is given by item_id "
                                          "alone")
                    continue
                _str(piece, "name", required=True)
                for key in ("prompt_fragment", "description"):
                    _str(piece, key)
                _check_str_list(piece.get("slots"), "slots")
                slots = [s.strip().lower() for s in piece.get("slots") or []]
                if not allowed:
                    raise ToolRefusal(_NO_STORABLE_SLOTS)
                if not slots or any(s not in allowed for s in slots):
                    raise ToolRefusal("'slots' must name at least one of "
                                      + ", ".join(allowed))
                for key in ("covers", "partially_covers"):
                    _check_str_list(piece.get(key), key)
            except ToolRefusal as exc:
                raise ToolRefusal(f"{pw}: {exc}")


def _starting_outfit_name(wear: Any, outfits: Any) -> Optional[str]:
    """The stored name of the outfit a new character starts in: ``wear``
    names one of ``outfits`` (case-insensitive); without ``wear`` the
    first outfit; None without outfits. Refused: a ``wear`` that is no
    string, names no outfit, or comes without outfits."""
    names = [str(o.get("name") or "").strip() for o in outfits or []
             if isinstance(o, dict)]
    if wear is None:
        return names[0] if names else None
    if not isinstance(wear, str) or not wear.strip():
        raise ToolRefusal("'wear' must be the name of one of data.outfits")
    if not names:
        raise ToolRefusal("'wear' names an outfit of data.outfits — there are none")
    for n in names:
        if n.casefold() == wear.strip().casefold():
            return n
    raise ToolRefusal(f"'wear' {wear!r} is none of the outfits: "
                      + ", ".join(json.dumps(n, ensure_ascii=False) for n in names))


def _wear_starting_outfit(name: str, outfit_name: str) -> Tuple[str, List[str], List[str]]:
    """Dress a just-created character in its outfit set ``outfit_name``
    (inside the create step: ``delete_character`` takes the equip and its
    outfit-history rows back). Under the profile lock, like the wardrobe
    route; ``apply_equipped_pieces`` takes no places lock, so the lock
    order holds. Its answer is not trusted — it reports the pieces applied
    even when the profile save returned False — so the worn state is read
    again: a piece it applied that is not worn is a ValueError (the render
    timers its outfit-change notice armed are disarmed first). Returns
    (outfit name, worn slots in the character's slot order, warnings for
    every piece of the set that is not worn — the ones the apply skipped,
    and the ones it never saw because another piece of the set has the same
    first slot (``outfit_set_pieces_by_slot`` keeps one piece per slot))."""
    from app.core.body_slots import piece_slots_for_profile
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_outfits, get_character_profile
    from app.models.inventory import (apply_equipped_pieces, get_equipped_pieces,
                                      get_item, outfit_set_pieces_by_slot)
    with keyed_lock("character_profile", name):
        target = next((o for o in get_character_outfits(name)
                       if str(o.get("name") or "").strip() == outfit_name), None)
        if target is None:
            raise ValueError(f"the starting outfit {outfit_name!r} was not stored")
        result = apply_equipped_pieces(
            name, pieces=outfit_set_pieces_by_slot(target),
            remove_slots=list(target.get("remove_slots") or []), source="world_dev")
        worn = get_equipped_pieces(name)
        order = piece_slots_for_profile(get_character_profile(name) or {})
    if any(worn.get(a.get("slot")) != a.get("item_id")
           for a in result.get("applied") or []):
        # apply_equipped_pieces notified the outfit change although nothing
        # was stored: the render timers it armed would render a character
        # that wears nothing. Disarm them (the history row it wrote is the
        # create step's, taken back by its delete_character inverse).
        from app.core.model_refs import cancel_character_timers
        cancel_character_timers(name)
        raise ValueError("the starting outfit was not stored")
    slots = [s for s in order if s in worn] + sorted(s for s in worn if s not in order)
    warnings = [f"starting outfit {outfit_name}: piece {s.get('item_id')} not worn "
                f"({s.get('reason')})" for s in result.get("skipped") or []]
    reported = {str(s.get("item_id")) for s in result.get("skipped") or []}
    worn_ids = set(worn.values())
    for pid in target.get("pieces") or []:
        if pid in worn_ids or pid in reported:
            continue
        reported.add(pid)
        has_slot = bool(((get_item(pid) or {}).get("outfit_piece") or {}).get("slots"))
        warnings.append(f"starting outfit {outfit_name}: piece {pid} not worn ("
                        + ("another piece of the outfit takes its slot" if has_slot
                           else "it declares no slot") + ")")
    return outfit_name, slots, warnings


def _place_compliance(name: str) -> List[str]:
    """The one outfit-compliance run of a just-created character, AFTER it
    is dressed (``apply_character(place_compliance=False)`` skipped the run
    on placement, which judged the character before its starting outfit
    was on and left a wrong "missing" notification behind). Only for a
    character that stands somewhere. The auto-filled slots are the
    character's own and go with the create step's ``delete_character``
    inverse. It writes NO violation notice (``notify=False``): a notice can
    evict the oldest row of the bounded notification window, which no
    inverse brings back — a remaining violation comes back as a warning for
    the tool line instead."""
    from app.models.character import get_character_current_location
    if not get_character_current_location(name):
        return []
    from app.core.outfit_compliance import apply_outfit_compliance
    try:
        res = apply_outfit_compliance(name, notify=False)
    except Exception as e:  # noqa: BLE001 — the character is created
        logger.warning("WorldDev: outfit compliance for %s failed: %s", name, e)
        return []
    slots = sorted({str(v.get("slot")) for v in res.get("violations") or []
                    if v.get("reason") in ("no_inventory_piece",
                                           "forced_piece_not_equipped",
                                           "outfit_not_worn")})
    if not slots:
        return []
    return [f"outfit does not fit the {res.get('decency') or 'current'} place — "
            f"missing: {', '.join(slots)}"]


def _check_outfit_refs_reveal(outfits: Any) -> None:
    """An existing catalog piece that reveals a secret on pickup is refused:
    handing it over would mark the secret known (outside every undo)."""
    from app.models.inventory import get_item
    for i, outfit in enumerate(outfits or []):
        for j, piece in enumerate((outfit or {}).get("pieces") or []):
            if isinstance(piece, dict) and piece.get("item_id"):
                item = get_item(str(piece["item_id"]).strip()) or {}
                if item.get("reveals_secret"):
                    raise ToolRefusal(f"outfits[{i}].pieces[{j}]: piece "
                                      f"{piece['item_id']!r} reveals a secret when "
                                      "handed over — it cannot be given here")


# ── Body slots (declared by species packages, read through body_slots) ──

#: Longest body-slot schema get_character returns (one line per slot).
MAX_BODY_SCHEMA_CHARS = 4000


def _on_base_pipeline(profile: Dict[str, Any], name: str = "") -> bool:
    """Whether a character with this profile is on the base-body pipeline
    (``base_body.is_base_pipeline``). ``name`` "" = a draft that is not
    stored yet (describe_template, create_character): the check then reads
    the profile only — no per-character config exists, and a temporary-NPC
    template is refused by those tools anyway."""
    from app.core import base_body
    return bool(base_body.is_base_pipeline(name, profile=profile))


def _mesh_part_switch(spec) -> Optional[str]:
    """The attribute that switches the slot's separately built mesh part, if
    the slot declares one."""
    return spec.mesh_part.switch if getattr(spec, "mesh_part", None) else None


def _body_specs(profile: Dict[str, Any],
                name: str = "") -> List[Tuple[Any, Dict[str, Dict[str, Any]]]]:
    """(spec, settable attributes) of every body slot that applies to a
    character with this profile and has at least one settable attribute —
    the package declarations (body_slots.slots_for_character), never a
    hard-coded slot list. Settable = what the character editor shows
    (``body_slots.editable_attributes``); a slot's mesh-part switch only for
    a character on the base-body pipeline: there a switch only marks the
    figure due (the run's Build builds it), off it the switch would start a
    mesh regeneration no journal row can take back. The schema, the check
    and the completeness gaps all read this one set. ``name`` is the stored
    character, "" for a draft (see :func:`_on_base_pipeline`)."""
    from app.core.body_slots import editable_attributes, slots_for_character
    specs = slots_for_character("", profile=profile)
    on_pipeline: Optional[bool] = None
    out = []
    for spec in specs:
        attrs = editable_attributes(spec)
        switch = _mesh_part_switch(spec)
        if switch in attrs:
            if on_pipeline is None:
                on_pipeline = _on_base_pipeline(profile, name)
            if not on_pipeline:
                attrs = {k: v for k, v in attrs.items() if k != switch}
        if attrs:
            out.append((spec, attrs))
    return out


def _attr_applies(decl: Dict[str, Any], slot_vals: Dict[str, Any],
                  profile: Dict[str, Any]) -> bool:
    """The attribute's own ``applies_to`` (an ``attributes.<key>`` condition
    reads the sibling attribute of the same slot, any other key the profile
    field) — same comparison as body_slots._slot_applies."""
    from app.core.body_slots import normalize_condition_value as norm
    for key, allowed in (decl.get("applies_to") or {}).items():
        value = (slot_vals.get(key[len("attributes."):])
                 if key.startswith("attributes.") else profile.get(key))
        if norm(value) not in [norm(a) for a in allowed or []]:
            return False
    return True


def _check_body_slots(raw: Any, profile: Dict[str, Any], template: str,
                      name: str = "") -> Dict[str, Dict[str, str]]:
    """Validate a body_slots draft/patch against the slots that apply to a
    character with ``profile``; every invalid slot, attribute or value is
    REFUSED (before any write) instead of skipped. Returns the clean
    {slot: {attribute: value}} (values stripped). A mesh-part switch off the
    base-body pipeline gets its own refusal (it is no settable attribute
    there, see :func:`_body_specs`). ``name``: the stored character, ""
    for a draft."""
    if not isinstance(raw, dict):
        raise ToolRefusal("'body_slots' must be an object {slot: {attribute: value}}")
    specs = {spec.id: (spec, attrs) for spec, attrs in _body_specs(profile, name)}
    if raw and not specs:
        raise ToolRefusal(f"template {template!r} has no body slots for this character")
    clean: Dict[str, Dict[str, str]] = {}
    for slot_id, values in raw.items():
        if str(slot_id) not in specs:
            raise ToolRefusal(f"body slot {slot_id!r} does not apply to this character — "
                              "slots: " + ", ".join(sorted(specs)))
        spec, attrs = specs[str(slot_id)]
        if not isinstance(values, dict) or not values:
            raise ToolRefusal(f"body_slots.{slot_id} must be a non-empty object "
                              "{attribute: value}")
        out: Dict[str, str] = {}
        switch = _mesh_part_switch(spec)
        for key, value in values.items():
            decl = attrs.get(key)
            if decl is None and key == switch:
                # Before the generic refusal: off the pipeline the switch is
                # not in the settable set, and "cannot be set here" would not
                # say why.
                raise ToolRefusal(f"body_slots.{slot_id}.{key} switches a separately "
                                  "built part — only for a character on the "
                                  "base-body pipeline")
            if decl is None:
                raise ToolRefusal(f"body_slots.{slot_id}: attribute {key!r} cannot be "
                                  "set here — attributes: " + ", ".join(sorted(attrs)))
            if not isinstance(value, str) or not value.strip():
                raise ToolRefusal(f"body_slots.{slot_id}.{key} must be a non-empty "
                                  "string (values cannot be cleared here)")
            text = value.strip()
            options = [str(o) for o in (decl.get("options") or [])]
            if options and not decl.get("allow_custom") and text not in options:
                raise ToolRefusal(f"body_slots.{slot_id}.{key} must be one of: "
                                  + ", ".join(options))
            out[key] = text
        clean[spec.id] = out
    return clean


def _missing_body_attrs(name: str) -> List[str]:
    """"slot.attribute" of every applicable, settable attribute of a stored
    character that has no value (attribute conditions that do not hold are
    left out)."""
    from app.models.character import get_character_profile
    prof = get_character_profile(name) or {}
    vals = prof.get("body_slots") if isinstance(prof.get("body_slots"), dict) else {}
    out = []
    for spec, attrs in _body_specs(prof, name):
        slot_vals = vals.get(spec.id) if isinstance(vals.get(spec.id), dict) else {}
        for key, decl in attrs.items():
            if _attr_applies(decl, slot_vals, prof) and not str(slot_vals.get(key) or "").strip():
                out.append(f"{spec.id}.{key}")
    return out


def _body_schema(prof: Dict[str, Any], name: str = "") -> List[str]:
    """One line per applicable slot: every settable attribute with its
    current value ("-" = unset) and what it takes. ``name``: the stored
    character, "" for a draft."""
    vals = prof.get("body_slots") if isinstance(prof.get("body_slots"), dict) else {}
    lines = []
    for spec, attrs in _body_specs(prof, name):
        slot_vals = vals.get(spec.id) if isinstance(vals.get(spec.id), dict) else {}
        parts = []
        for key, decl in attrs.items():
            if not _attr_applies(decl, slot_vals, prof):
                continue
            options = [str(o) for o in (decl.get("options") or [])]
            takes = ("|".join(options) + ("|other" if decl.get("allow_custom") else "")
                     if options else "text")
            cur = str(slot_vals.get(key) or "").strip() or "-"
            parts.append(f"{key}={cur} [{takes}]")
        if parts:
            lines.append(f"{spec.id}: " + "; ".join(parts))
    return lines


def _check_home_values(data: Dict[str, Any]) -> None:
    """home_location / home_room strings, daily_schedule a list of slot
    objects ({hour, location?, role?, sleep?}). A slot the apply would skip
    with a warning is refused here instead (gap 24): an hour that is no whole
    number 0-23, a slot with neither place, role nor sleep, a sleep slot that
    also names a place or role, and an hour given twice. A whitespace-only
    location is refused with its own message (it names no place), and so
    are a blank home / home_room and an empty schedule list: each would be
    accepted and do nothing, so the model would get no signal."""
    for key, shown in (("home_location", "home"), ("home_room", "home_room")):
        if _str(data, key) == "":
            raise ToolRefusal(f"'{shown}' must not be empty — name a place or "
                              "leave the key out")
    slots = data.get("daily_schedule")
    if slots is None:
        return
    if not isinstance(slots, list):
        raise ToolRefusal("'schedule' must be a list of {hour, location?, role?, "
                          "sleep?} objects")
    if not slots:
        raise ToolRefusal("'schedule' must not be empty — leave the key out")
    seen: Dict[int, int] = {}
    for i, slot in enumerate(slots):
        if not isinstance(slot, dict):
            raise ToolRefusal(f"schedule[{i}] must be an object")
        _only_keys(slot, {"hour", "location", "role", "sleep"}, f"schedule[{i}]")
        raw_hour = slot.get("hour")
        if not (_is_num(raw_hour) and raw_hour == int(raw_hour)
                and 0 <= int(raw_hour) <= 23):
            raise ToolRefusal(f"schedule[{i}]: 'hour' must be a whole number 0-23")
        hour = int(raw_hour)
        try:
            location = _str(slot, "location")
            role = _str(slot, "role")
            sleep = _bool(slot, "sleep")
        except ToolRefusal as exc:
            raise ToolRefusal(f"schedule[{i}]: {exc}")
        if isinstance(slot.get("location"), str) and location == "":
            raise ToolRefusal(f"schedule[{i}]: 'location' is blank — name a place "
                              "or leave the key out")
        if sleep:
            if location or role:
                raise ToolRefusal(f"schedule[{i}]: a sleep slot takes no location "
                                  "or role")
        elif not location and not role:
            raise ToolRefusal(f'schedule[{i}] needs a location, a role or '
                              '"sleep": true')
        if hour in seen:
            raise ToolRefusal(f"schedule[{i}] repeats hour {hour} of "
                              f"schedule[{seen[hour]}]")
        seen[hour] = i


def _check_home_targets(data: Dict[str, Any], current_home: Any = None) -> None:
    """Refuse a home, home room or schedule place that does not exist BEFORE
    anything is written (the apply would only skip it with a warning and
    leave an empty journal step). ``current_home``: the stored home a room
    alone refers to (update_character)."""
    from app.core.world_dev_apply import _resolve_room_id, _resolve_world_location
    home = None
    if data.get("home_location"):
        home = _resolve_world_location(data["home_location"])
        if home is None:
            raise ToolRefusal(f"home {data['home_location']!r} is no place of this "
                              "world — use find_locations")
    elif data.get("home_room"):
        home = _resolve_world_location(current_home) if current_home else None
        if home is None:
            raise ToolRefusal("'home_room' needs a home — send 'home' as well")
    if data.get("home_room") and not _resolve_room_id(home, data["home_room"]):
        rooms = [str(r.get("name")) for r in _real_rooms(home) if r.get("name")]
        raise ToolRefusal(f"room {data['home_room']!r} is not a room of "
                          f"{home.get('name')} — rooms: " + (", ".join(rooms) or "none"))
    for i, slot in enumerate(data.get("daily_schedule") or []):
        place = slot.get("location")
        if isinstance(place, str) and place.strip() \
                and _resolve_world_location(place) is None:
            raise ToolRefusal(f"schedule[{i}]: {slot['location']!r} is no place of "
                              "this world — use find_locations")


def _check_known_places(value: Any) -> List[str]:
    """known_places: a non-empty list of place ids or exact names, each a
    place of this world. Returns the location ids, deduplicated, in the order
    sent."""
    from app.core.world_dev_apply import _resolve_world_location
    if not isinstance(value, list):
        raise ToolRefusal("'known_places' must be a list of place ids or names")
    if not value:
        raise ToolRefusal("'known_places' must not be empty — known places are only "
                          "added here, never removed")
    ids: List[str] = []
    for i, raw in enumerate(value):
        if not isinstance(raw, str) or not raw.strip():
            raise ToolRefusal(f"known_places[{i}] must be a place id or name (a string)")
        loc = _resolve_world_location(raw)
        if loc is None:
            raise ToolRefusal(f"known_places[{i}]: {raw!r} is no place of this world "
                              "— use find_locations")
        if str(loc["id"]) not in ids:
            ids.append(str(loc["id"]))
    return ids


def _stored_known_ids(name: str) -> List[str]:
    """The character's known place ids as STORED (the str view of
    models.character.get_known_locations) — read through
    ``stored_known_locations``, never the defaulting config reader, which
    auto-creates a whole default config for an empty one (a write no
    journal row records)."""
    from app.models.character import stored_known_locations
    raw = stored_known_locations(name)[1]
    return [str(v) for v in raw if v] if isinstance(raw, list) else []


def _add_known_places(name: str, ids: List[str]) -> Tuple[List[str], List[str]]:
    """Add ids to the character's known places (add-only, stored order kept,
    the new ones appended in the order given) — the tool's own locked
    read-modify-write rather than models.character.add_known_location,
    because the journal needs exact bytes. Reads and writes ONLY the stored
    ``known_locations`` key (``character.stored_known_locations`` /
    ``write_known_locations``): the rest of the stored config, its absent
    defaults and ``updated_at`` stay as they are, so the undo
    (remove_known_places) gives back the same bytes. A failed save, or an id
    missing when read back, is a ValueError. Returns the stored list as read
    back and the ids this call added (those not known before, in the order
    given)."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import stored_known_locations, write_known_locations
    with keyed_lock("character_profile", name):
        existing = stored_known_locations(name)[1]
        known = [str(v) for v in existing if v] if isinstance(existing, list) else []
        missing = [i for i in ids if i not in known]
        if missing:
            # Appended to the stored list AS IT IS (membership on the str
            # view): the undo removes exactly the added ids, so a normalised
            # copy would change entries the journal does not record.
            if not write_known_locations(name, (list(existing) if isinstance(existing, list)
                                                else []) + missing):
                raise ValueError(f"the known places of {name} were not stored")
        stored = _stored_known_ids(name)
    if any(i not in stored for i in ids):
        raise ValueError(f"the known places of {name} were not stored")
    return stored, missing


def _place_names(ids: List[str], cap: int = 8) -> str:
    """Place names for a result line (the id of a place without a name), at
    most cap of them."""
    from app.models.world import get_location_by_id
    names = [str((get_location_by_id(loc_id) or {}).get("name") or loc_id)
             for loc_id in ids[:cap]]
    return ", ".join(names) + (" …" if len(ids) > cap else "")


def _known_places_line(cfg: Dict[str, Any]) -> str:
    """The get_character overview line of the known places."""
    known = cfg.get("known_locations")
    ids = [str(v) for v in known if v] if isinstance(known, list) else []
    return (f"known places: {len(ids)}" + (f" ({_place_names(ids)})" if ids else ""))


#: Budget of describe_template (a whole template schema is longer than an
#: ordinary read result; it is read once before creating).
MAX_TEMPLATE_SCHEMA_CHARS = 8000


def _unknown_fields_text(keys: List[str], template: str) -> str:
    """The refusal of keys no settable field of the template has; it points
    to describe_template."""
    names = ", ".join(f"'{k}'" for k in keys)
    return (f"unknown character field{'s' if len(keys) > 1 else ''} {names} — "
            f'describe_template{{"template": {json.dumps(template, ensure_ascii=False)}}} '
            "lists the fields")


def _field_takes(field: Dict[str, Any]) -> str:
    """What a template field takes, in the words describe_template uses —
    the same rules _check_field_value enforces."""
    store = _field_store(field)
    if store == "status":
        return "whole number 0-100"
    if store == "soul":
        return "soul text"
    kind = str(field.get("type") or "")
    if kind in ("text", "textarea"):
        lead = str(field.get("lead") or "")
        if lead.strip():
            return f'text, starts with "{lead}"'
        return "text"
    if kind == "number":
        return "number"
    if kind == "season_day":
        return '"<season>:<day>"'
    if kind == "select":
        values = _select_values(field)
        if values is None:
            return "editor only"
        quoted = [json.dumps(v, ensure_ascii=False) for v in values]
        if field.get("source"):
            return "one of " + " | ".join([json.dumps("")] + quoted)
        if field.get("allow_custom"):
            return "one of " + " | ".join(quoted) + " or another string"
        return "one of " + " | ".join(quoted)
    return "editor only"


#: Longest field hint describe_template shows (its first sentence, cut).
MAX_FIELD_HINT_CHARS = 90

#: A first sentence shorter than this (a bare range such as "0-100%.") says
#: nothing on its own, so the hint runs on to the next sentence end.
MIN_FIELD_HINT_SENTENCE = 12

#: Words whose trailing dot does not end a sentence.
_HINT_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "approx.")


def _hint_sentence_end(hint: str, start: int) -> int:
    """Index just past the first real sentence end in hint at or after start
    — a ". " that is not an abbreviation's dot and leaves no parenthesis or
    double quote open; len(hint) when there is none."""
    pos = hint.find(". ", start)
    while pos >= 0:
        head = hint[:pos + 1]
        word = head.rsplit(" ", 1)[-1].lstrip("(\"'").lower()
        if (word not in _HINT_ABBREVIATIONS
                and head.count("(") <= head.count(")")
                and head.count('"') % 2 == 0):
            return pos + 1
        pos = hint.find(". ", pos + 1)
    return len(hint)


def _field_hint(field: Dict[str, Any]) -> str:
    """The first sentence of a field's editor hint (run on to the second
    when the first is shorter than MIN_FIELD_HINT_SENTENCE), at most
    MAX_FIELD_HINT_CHARS; "" without one."""
    hint = " ".join(str(field.get("hint") or "").split())
    if not hint:
        return ""
    end = _hint_sentence_end(hint, 0)
    if end < MIN_FIELD_HINT_SENTENCE:
        end = _hint_sentence_end(hint, end)
    hint = hint[:end]
    if len(hint) > MAX_FIELD_HINT_CHARS:
        hint = hint[:MAX_FIELD_HINT_CHARS - 1].rstrip() + "…"
    return hint


def _visible_when_note(field: Dict[str, Any]) -> str:
    """" (only when <field>=<v1|v2>)" for a field the editor shows only under
    a condition; "" without one."""
    cond = field.get("visible_when")
    if not isinstance(cond, dict) or not cond:
        return ""
    if cond.get("field"):
        values = "|".join(str(v) for v in cond.get("values") or [])
        return f" (only when {cond['field']}={values})"
    if cond.get("feature"):
        return f" (only when the template has the feature {cond['feature']})"
    return ""


@_tool("describe_template", False, "describe_template{template?, gender?}",
       "the fields a character template takes (key, where it is stored, allowed "
       "values, default) and its body slots for a gender — read it before "
       "create_character", pinned=True)
def _describe_template(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"template", "gender"}, "describe_template")
    template = _str(args, "template") or "human-roleplay"
    gender = _str(args, "gender")
    templates = character_templates()
    offered = {t["name"]: t for t in templates}
    if template not in offered:
        raise ToolRefusal(f"template {template!r} cannot be created here — "
                          "templates: " + _templates_line(templates))
    fields = _template_fields(template)
    if gender is not None:
        if "gender" not in fields:
            raise ToolRefusal(f"template {template!r} has no gender field")
        _check_field_value("gender", fields["gender"], gender)
    info = offered[template]
    head = (f"template {template} ({info['label']}) — "
            f"{'outfits' if info['outfits'] else 'no outfits'}; keys work in "
            "create_character data and in update_character patch (soul fields "
            'there as "soul:<key>")')
    # The body block comes right after the header: it is short, and a
    # budget cut takes the field entries from the end, never the slots.
    would_be: Dict[str, Any] = {"template": template}
    if gender is not None:
        would_be["gender"] = gender
    body = _body_schema(would_be)
    if not body:
        top = [head, "body slots: none"]
    else:
        top = [head, f"body slots for gender={gender}:" if gender is not None else
               "body slots (gender not given — slots that depend on it are left out):",
               *body]
    if info["outfits"]:
        storable = _storable_piece_slots(would_be)
        top.append("outfit slots: " + (", ".join(storable) if storable
                                       else "none the catalog can store "
                                            "(existing pieces by item_id only)"))
    top.append("fields:")
    # One entry per field: its line, plus the hint indented below it, so a
    # cut never separates the two.
    lines: List[str] = []
    for key, field in _settable_fields(template).items():
        store = _field_store(field)
        line = f"- {key} [{store}]: {_field_takes(field)}"
        default = field.get("default")
        if store != "soul" and default not in (None, "", [], {}):
            shown = json.dumps(default, ensure_ascii=False)
            if len(shown) < 60:
                line += f" — default {shown}"
        line += _visible_when_note(field)
        hint = _field_hint(field)
        lines.append(line + (f"\n    {hint}" if hint else ""))
    shown = "\n".join(top)
    return "\n".join([shown] + _cap_lines(
        lines, "the rest is cut — a key not listed is still checked when it is set",
        budget=MAX_TEMPLATE_SCHEMA_CHARS, used=len(shown) + 1, max_lines=len(lines)))


def _refuse_foreign_sweep_rows(name: str) -> None:
    """The undo of a create is delete_character, which sweeps every row
    under the name (notifications titled with it, rows of a character_name
    column, ...). Rows that already exist under a name nobody holds are not
    this create's: the undo would delete them, so the create is refused up
    front. The row list is the one the cross-turn delete snapshots
    (world_dev_undo.character_rows), so both read the same sweep."""
    rows = wu.character_rows(name)
    if rows:
        counts = ", ".join(f"{tbl}: {len(r)}" for tbl, r in sorted(rows.items()))
        raise ToolRefusal(f"rows under the name {name!r} already exist without a "
                          f"character ({counts}) — undoing this create would delete "
                          "them; choose another name")


@_tool("create_character", True,
       "create_character{data, home?, home_room?, schedule?:[{hour, location?, role?, sleep?}], "
       "known_places?:[place]}",
       "new character (the fields of its character template, plus outfits); home = a place id or name; "
       "known_places = further places it may travel to")
def _create_character(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.character_name import validate_character_name
    from app.core.body_slots import editable_attributes
    from app.core.world_dev_apply import (_get_generable_fields,
                                          _template_has_wardrobe, apply_character)
    from app.models.character import character_row_exists
    from app.models.character_template import get_template
    _only_keys(args, {"data", "home", "home_room", "schedule", "known_places"},
               "create_character")
    data = args.get("data")
    if not isinstance(data, dict):
        raise ToolRefusal("'data' must be an object with the character fields")
    draft = {k: copy.deepcopy(v) for k, v in data.items() if v is not None}
    if "name" in draft and "character_name" not in draft:
        draft["character_name"] = draft.pop("name")
    for arg, key in (("home", "home_location"), ("home_room", "home_room"),
                     ("schedule", "daily_schedule"), ("known_places", "known_places")):
        if args.get(arg) is not None:
            if draft.get(key) is not None:
                # Two spellings of one value: refuse instead of letting one
                # silently win.
                raise ToolRefusal(f"'{arg}' is given twice (as argument and as "
                                  f"data.{key}) — send it once")
            draft[key] = copy.deepcopy(args[arg])
    raw_name = _str(draft, "character_name", required=True)
    from app.core import variant_gate
    refused = variant_gate.refuses(raw_name, {"age": draft.get("age")})
    if refused:
        raise ToolRefusal(variant_gate.refusal_text(raw_name, refused))
    # No template given = the full NPC template; human-default is a minimal
    # template (no memory, relationships or outfits) and only on request.
    template = _str(draft, "template") or "human-roleplay"
    tmpl = get_template(template)
    if tmpl is None:
        raise ToolRefusal(f"no character template {template!r}")
    # Only the templates character_templates() offers.
    templates = character_templates()
    if (template not in {t["name"] for t in templates}
            or (tmpl.get("features") or {}).get("temporary_npc")):
        raise ToolRefusal(f"template {template!r} cannot be created here — "
                          "templates: " + _templates_line(templates))
    draft["template"] = template
    if draft.get("outfits") and not _template_has_wardrobe(template):
        _refuse_outfits(template, templates)
    fields = _template_fields(template)
    settable = _settable_fields(template)
    unknown = sorted(k for k in draft if k not in _CHAR_DRAFT_SPECIAL and k not in settable)
    if unknown:
        raise ToolRefusal(_unknown_fields_text(unknown, template))
    for key, value in draft.items():
        if key in fields and key not in _CHAR_DRAFT_SPECIAL:
            _check_field_value(key, fields[key], value)
    if draft.get("outfits") is not None:
        _check_outfits(draft["outfits"], _storable_piece_slots({"template": template}))
        _check_outfit_refs_reveal(draft["outfits"])
        seen_outfits: set = set()
        for i, outfit in enumerate(draft["outfits"]):
            key_name = str(outfit.get("name") or "").strip().casefold()
            if key_name in seen_outfits:
                raise ToolRefusal(f"outfits[{i}]: the name {outfit.get('name')!r} "
                                  "is given twice")
            seen_outfits.add(key_name)
    # The starting outfit (D6): one of data.outfits by name, default the
    # first; worn right after the apply, inside the create step.
    wear_name = _starting_outfit_name(draft.pop("wear", None), draft.get("outfits"))
    if draft.get("body_slots") is not None:
        # Checked against the profile the character will have (template,
        # gender, ... of the draft): an invalid slot, attribute or value is
        # refused here instead of being skipped by the apply.
        would_be = {k: v for k, v in draft.items() if k not in _CHAR_DRAFT_SPECIAL}
        would_be.update(template=template, body_slots=draft["body_slots"])
        draft["body_slots"] = _check_body_slots(draft["body_slots"], would_be, template)
    _check_home_values(draft)
    _check_home_targets(draft)
    # Added by this tool after the apply (the apply knows only home and
    # schedule places), inside the create step.
    known_ids = (_check_known_places(draft.pop("known_places"))
                 if "known_places" in draft else [])
    # THE name rule (CharacterNameError is a ValueError -> refused), then
    # "taken" by the name it would be stored under.
    name = validate_character_name(raw_name)
    if character_row_exists(name):
        raise ToolRefusal(f"a character {name!r} already exists — use update_character")
    draft["character_name"] = name
    _refuse_foreign_sweep_rows(name)
    # Written by this tool right after the apply, in the same journal step
    # (covered by delete_character): every config key (raw JSON — the apply
    # would store str(value)), every stat (into status_effects) and the
    # profile keys the apply does not take (not llm_generable). Soul,
    # outfit, body-slot and home keys stay with the apply.
    generable_profile, _ = _get_generable_fields(template)
    extra_prof: Dict[str, Any] = {}
    extra_cfg: Dict[str, Any] = {}
    extra_stats: Dict[str, Any] = {}
    for key in list(draft):
        if key in _CHAR_DRAFT_SPECIAL or key not in settable:
            continue
        store = _field_store(settable[key])
        if store == "config":
            extra_cfg[key] = draft.pop(key)
        elif store == "status":
            extra_stats[key] = draft.pop(key)
        elif store == "profile" and key not in generable_profile:
            extra_prof[key] = draft.pop(key)

    step.prepare()
    # The backup can take seconds: a character of that name created by
    # someone else meanwhile is refused here, before any journal row exists.
    if character_row_exists(name):
        raise ToolRefusal(f"a character {name!r} already exists — use update_character")
    _refuse_foreign_sweep_rows(name)
    inverse = {"op": "delete_character", "name": name, "items": []}
    step.begin("character", name, inverse)
    # Set by apply_character once it has confirmed, under the profile lock,
    # that the name is still free and is about to store the new row. Only
    # then is a row found after a failure THIS apply's character; without
    # it the row is a foreign one (a race after the re-check above) and must
    # never be claimed — a discard would delete it.
    # The claim is DURABLE: it is written into the journal row before the
    # profile save, and every new catalog piece the moment add_item returns
    # its id — so the undo of a row left pending by a crash knows whether
    # the character (and which pieces) are this create's
    # (world_dev_undo._undo_delete_character).
    claimed: List[bool] = []
    new_items: List[str] = []

    def claimed_inverse() -> Dict[str, Any]:
        return {**inverse, "claimed": True, "items": list(new_items)}

    def on_claim() -> None:
        step.attach(name, claimed_inverse())
        claimed.append(True)

    def on_item(item_id: str) -> None:
        new_items.append(str(item_id))
        if claimed:
            step.attach(name, claimed_inverse())

    def reconcile():
        if not claimed or not character_row_exists(name):
            return None
        # The catalog items the failed apply created (recorded as add_item
        # returned them; the undo deletes only those held nowhere).
        inv = claimed_inverse()
        return (name, inv, {"name": name, "items": inv["items"]})

    with step.writing(reconcile):
        result = apply_character(draft, created_by="world_dev", must_be_new=True,
                                 on_claim=on_claim, on_item=on_item,
                                 place_compliance=False,
                                 body_attributes=editable_attributes)
        # An explicit chat_mode is written here, after the apply's
        # rp_first default, so it wins.
        _write_char_fields(name, extra_prof, extra_cfg, extra_stats)
        worn = (_wear_starting_outfit(name, wear_name) if wear_name is not None
                else None)
        compliance_warnings = _place_compliance(name)
        known = _add_known_places(name, known_ids)[0] if known_ids else None
        items = [str(i) for i in result.get("created_items") or []]
        step.attach(name, {**claimed_inverse(), "items": items})
    outfits = result.get("outfits") or []
    reused = sum(int(o.get("pieces_reused") or 0) for o in outfits)
    from app.models.character import get_character_config
    cfg = get_character_config(name) or {}
    home = str(cfg.get("home_location") or "")
    line = (f'created character "{name}" (template {template}'
            + (f", {len(outfits)} outfit(s), {len(items)} new piece(s)"
               + (f", {reused} existing" if reused else "") if outfits else "")
            + (f", wearing {worn[0]} ({', '.join(worn[1]) or 'no pieces'})"
               if worn else "")
            + ")" + (f" home {home}" + (f" / {cfg.get('home_room')}"
                                        if cfg.get("home_room") else "")
                     if home else "")
            + (f"; knows {len(known)} place(s): {_place_names(known)}" if known else "")
            + _warn_suffix([str(w) for w in result.get("warnings") or []]
                           + (worn[2] if worn else [])
                           + compliance_warnings)
            + _retired_suffix(name)
            # No silent gap: what the new character still lacks (Task 9).
            + completeness.suffix(completeness.character_gaps(name)))
    step.complete({"name": name, "items": items}, line)
    return line


def _retired_suffix(name: str) -> str:
    """Says that the age gate of a world variant keeps the new character out of the world."""
    from app.core import variant_gate
    reason = variant_gate.inactive_reason(name)
    return f"; {variant_gate.RETIRED_TEXT.format(name=name, reason=reason)}" if reason else ""


def _soul_norm(text: str) -> str:
    """A soul section's text with its line ends made one kind (CRLF / CR ->
    LF) and its trailing whitespace dropped: what update_character compares
    to tell a real change from a rewrite that would only touch line ends,
    the final newline or trailing spaces."""
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip()


@_tool("update_character", True, "update_character{name, patch}",
       "change fields of a character; 'soul:<field>' = the whole new text of a "
       "soul section (trailing whitespace is normalised to one newline); home / home_room / schedule; body_slots (merged per "
       "attribute); outfits (NEW outfits added); known_places (places added to "
       "the ones it knows)")
def _update_character(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import soul_writer
    from app.core.keyed_lock import keyed_lock
    from app.core.linked_characters import LOCKED_PROFILE_FIELDS, soul_owner
    from app.core.world_dev_apply import (_apply_home_and_schedule,
                                          _apply_one_outfit, _template_has_wardrobe)
    from app.models.character import (character_row_exists, get_character_config,
                                      get_character_outfits, get_character_profile,
                                      get_known_locations, save_character_config,
                                      save_character_profile, stored_known_locations)
    _only_keys(args, {"name", "patch"}, "update_character")
    name = _str(args, "name", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object of character fields")
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    prof0 = get_character_profile(name) or {}
    template = str(prof0.get("template") or "human-default")
    fields = _template_fields(template)
    soul_map = {k: str(f["source_file"]) for k, f in fields.items()
                if f.get("source_file")}
    linked = bool(str(prof0.get("linked_to") or "").strip())

    prof_patch: Dict[str, Any] = {}
    cfg_patch: Dict[str, Any] = {}
    stat_patch: Dict[str, int] = {}  # stat -> whole number (status_effects)
    soul_patch: Dict[str, str] = {}  # rel path -> full new text
    home_data: Dict[str, Any] = {}
    outfits_patch: Optional[List[Dict[str, Any]]] = None
    body_raw: Any = None
    for key, value in patch.items():
        if key.startswith("soul:"):
            fk = key[len("soul:"):]
            rel = soul_map.get(fk)
            if not rel:
                raise ToolRefusal(f"no soul field {fk!r} in template {template} — "
                                  "soul fields: " + (", ".join(sorted(soul_map)) or "none"))
            if not isinstance(value, str):
                raise ToolRefusal(f"'{key}' must be the whole new text (a string)")
            owner = soul_owner(name, rel)
            if owner != name:
                raise ToolRefusal(f"{rel} of {name} is shared with {owner} — "
                                  f"change it on {owner}")
            soul_patch[rel] = value
        elif key == "wear":
            raise ToolRefusal("the worn outfit of an existing character is its own "
                              "state — change it in the wardrobe")
        elif key == "outfits":
            if not _template_has_wardrobe(template):
                _refuse_outfits(template, character_templates())
            _check_outfits(value, _storable_piece_slots(prof0))
            _check_outfit_refs_reveal(value)
            outfits_patch = copy.deepcopy(value)
        elif key == "body_slots":
            body_raw = value
        elif key in _HOME_PATCH_KEYS:
            home_data[_HOME_PATCH_KEYS[key]] = value
        elif key in _HOME_DRAFT_SPELLINGS:
            raise ToolRefusal(f"send '{key}' as '{_HOME_DRAFT_SPELLINGS[key]}'")
        elif key in fields:
            field = fields[key]
            if field.get("source_file"):
                raise ToolRefusal(f"'{key}' is a soul section — send it as "
                                  f"'soul:{key}' with the whole new text")
            if key in ("character_name", "template") or field.get("readonly"):
                raise ToolRefusal(f"'{key}' cannot be changed here")
            if linked and key in LOCKED_PROFILE_FIELDS:
                raise ToolRefusal(f"'{key}' of a linked character is its leader's "
                                  "— change it there")
            if value is None:
                raise ToolRefusal(f"'{key}' must not be null")
            _check_field_value(key, field, value)
            store = _field_store(field)
            if store == "config":
                cfg_patch[key] = copy.deepcopy(value)
            elif store == "status":
                stat_patch[key] = int(value)
            else:
                prof_patch[key] = copy.deepcopy(value)
        else:
            raise ToolRefusal(_unknown_fields_text([key], template))
    if outfits_patch is not None:
        # Outfits are only ADDED: a name the character has already (or one
        # given twice) is refused, so nothing that existed is ever replaced
        # and the undo removes exactly what this call added.
        taken = {str(o.get("name") or "").strip().casefold()
                 for o in get_character_outfits(name)}
        seen: set = set()
        for i, outfit in enumerate(outfits_patch):
            key_name = str(outfit.get("name") or "").strip().casefold()
            if key_name in taken:
                raise ToolRefusal(f"outfits[{i}]: {name} has an outfit "
                                  f"{outfit.get('name')!r} already — outfits are only "
                                  "added here, never replaced; use another name")
            if key_name in seen:
                raise ToolRefusal(f"outfits[{i}]: the name {outfit.get('name')!r} "
                                  "is given twice")
            seen.add(key_name)
        if not outfits_patch:
            raise ToolRefusal("'outfits' must not be empty")
    body_clean: Dict[str, Dict[str, str]] = {}
    if body_raw is not None:
        # Checked against the profile as it will be after this patch (a
        # gender change can make a slot apply), the stored values merged
        # with the new ones.
        would_be = copy.deepcopy(prof0)
        would_be.update(copy.deepcopy(prof_patch))
        merged = copy.deepcopy(would_be.get("body_slots")
                               if isinstance(would_be.get("body_slots"), dict) else {})
        if isinstance(body_raw, dict):
            for slot_id, values in body_raw.items():
                if isinstance(values, dict):
                    merged.setdefault(str(slot_id), {})
                    if isinstance(merged[str(slot_id)], dict):
                        merged[str(slot_id)].update(values)
        would_be["body_slots"] = merged
        body_clean = _check_body_slots(body_raw, would_be, template, name)
        if not body_clean:
            raise ToolRefusal("'body_slots' must not be empty")
    known_ids = (_check_known_places(home_data.pop("known_places"))
                 if "known_places" in home_data else [])
    _check_home_values(home_data)

    def refuse_non_list_known() -> None:
        # The per-place inverse (remove_known_places) restores a list, or
        # removes the key when there was none; a stored value of another type
        # — a JSON null included, although the readers take it as empty —
        # could not be restored exactly.
        if known_ids and not isinstance(
                (get_character_config(name) or {}).get("known_locations", []), list):
            raise ToolRefusal(f"the stored known places of {name!r} are no list — "
                              "they cannot be changed here")

    refuse_non_list_known()
    if home_data and not any(home_data.get(k) for k in home_data):
        raise ToolRefusal("home / home_room / schedule must not be empty — "
                          "they cannot be cleared here")
    if home_data:
        _check_home_targets(home_data,
                            (get_character_config(name) or {}).get("home_location"))
    from app.core import variant_gate
    refused = variant_gate.refuses(name, {**prof0, **prof_patch})
    if refused:
        raise ToolRefusal(variant_gate.refusal_text(name, refused))

    step.prepare()
    lines: List[str] = []

    def group_step() -> _Step:
        # One journal step per group: the call's own step first, then one
        # more row per further group (same tool and arguments).
        return step if step.seq is None else _Step(step.ctx, step.tool, step.args, step)

    def picked(record: Dict[str, Any], keys) -> Dict[str, Any]:
        return {k: (copy.deepcopy(record[k]) if k in record else wu.ABSENT)
                for k in keys}

    # Lock order: character_profile -> soul_file (both re-entrant).
    with keyed_lock("character_profile", name):
        if not character_row_exists(name):
            raise ToolRefusal(f"no character {name!r} — use find_characters")
        # Again under the lock, before any group writes: a foreign writer may
        # have stored a non-list since the check above.
        refuse_non_list_known()
        # Soul sections first: a profile save (below) creates missing soul
        # files from their scaffold, which must not become a section's
        # "before" text.
        # Before and after are the RAW file text (soul_writer.read_raw), so
        # the undo puts back the very bytes (a CRLF file stays CRLF, a file
        # without a final newline keeps none). A text that differs from the
        # stored one only in its line ends is no change the agent asked for:
        # it is neither written nor journaled.
        for rel, text in soul_patch.items():
            path = soul_writer.soul_text_path(name, rel)
            with keyed_lock("soul_file", str(path)):
                before_text = soul_writer.read_raw(name, rel)
                new_text = text.rstrip() + "\n"
                if (before_text is not None
                        and _soul_norm(before_text) == _soul_norm(new_text)):
                    lines.append(f"soul {rel} unchanged")
                    continue
                sstep = group_step()
                inverse = {"op": "restore_soul", "name": name, "file_id": rel,
                           "before_text": before_text}
                sstep.begin("character", name, inverse)

                def reconcile_soul(rel=rel, before_text=before_text, inverse=inverse):
                    now = soul_writer.read_raw(name, rel)
                    return None if now == before_text else (name, inverse, now)

                with sstep.writing(reconcile_soul):
                    soul_writer.write_raw(name, rel, new_text)
                written = soul_writer.read_raw(name, rel)
                sline = (f"soul {rel}" + ("" if before_text is not None else " (new file)")
                         if written != before_text else f"soul {rel} unchanged")
                sstep.complete(written, sline)
            lines.append(sline)

        if prof_patch or cfg_patch:
            cstep = group_step()
            prof = copy.deepcopy(get_character_profile(name) or {})
            cfg = copy.deepcopy(get_character_config(name) or {})
            b_prof, b_cfg = picked(prof, prof_patch), picked(cfg, cfg_patch)

            def diff_now():
                p = get_character_profile(name) or {}
                c = get_character_config(name) or {}
                bp, wp = wu.diff_keys(b_prof, picked(p, prof_patch))
                bc, wc = wu.diff_keys(b_cfg, picked(c, cfg_patch))
                # diff_keys compares two maps; ABSENT on both sides is equal.
                return bp, wp, bc, wc

            inverse = {"op": "restore_character", "name": name,
                       "profile": b_prof, "config": b_cfg}
            cstep.begin("character", name, inverse)

            def reconcile_char():
                bp, wp, bc, wc = diff_now()
                if not bp and not bc:
                    return None
                return (name, {"op": "restore_character", "name": name,
                               "profile": bp, "config": bc},
                        {"profile": wp, "config": wc})

            def push_profile(bp, wp):
                # Inside the keyed_lock("character_profile") taken above,
                # right after the journaled write (D12): a later group's
                # refusal or exception cannot drop it. Profile keys only —
                # config is no sync topic (D9).
                if bp:
                    from app.core import sync_topics
                    sync_topics.profile_patched(name, wu.absent_as_none(bp),
                                                wu.absent_as_none(wp))

            with cstep.writing(reconcile_char):
                if prof_patch:
                    new_prof = copy.deepcopy(prof)
                    new_prof.update(prof_patch)
                    # Soul values are injected on read; they never go back
                    # through a profile save (the MD file is the source).
                    for k in soul_map:
                        new_prof.pop(k, None)
                    if not save_character_profile(name, new_prof):
                        raise ValueError(f"the profile of {name} was not stored")
                if cfg_patch:
                    cfg_stored = False
                    try:
                        new_cfg = copy.deepcopy(get_character_config(name) or {})
                        new_cfg.update(cfg_patch)
                        cfg_stored = bool(save_character_config(name, new_cfg))
                    finally:
                        if not cfg_stored:
                            # The profile half may be stored and reconcile_char
                            # journals it: its push must not be dropped, whether
                            # the config save returned False or raised.
                            bp, wp, _bc, _wc = diff_now()
                            push_profile(bp, wp)
                    if not cfg_stored:
                        raise ValueError(f"the config of {name} was not stored")
            bp, wp, bc, wc = diff_now()
            cstep.attach(name, {"op": "restore_character", "name": name,
                                "profile": bp, "config": bc})
            changed = ([f"profile {k}" for k in sorted(bp)]
                       + [f"config {k}" for k in sorted(bc)])
            cline = ", ".join(changed) if changed else "fields unchanged"
            cstep.complete({"profile": wp, "config": wc}, cline)
            push_profile(bp, wp)
            lines.append(cline)

        if stat_patch:
            # Its own step with a PER-STAT inverse: the hourly tick and
            # adjust_status_effects rewrite status_effects all the time, so
            # a whole-dict restore would make every undo "changed since" (or
            # clobber a foreign change of another stat).
            # Still inside the keyed_lock("character_profile") taken above:
            # the before values, had_key and write_stats are read under the
            # same lock as the write, so the hourly tick (which takes that
            # lock too) cannot land between the read and the write.
            tstep = group_step()
            t_prof = get_character_profile(name) or {}
            t_had_key = "status_effects" in t_prof

            def stats_now() -> Dict[str, Any]:
                p = get_character_profile(name) or {}
                cur = p.get("status_effects") if isinstance(p.get("status_effects"), dict) else {}
                return {k: (copy.deepcopy(cur[k]) if k in cur else wu.ABSENT)
                        for k in stat_patch}

            t_before = stats_now()

            def stats_diff() -> Tuple[Dict[str, Any], Dict[str, Any]]:
                now = stats_now()
                changed_keys = [k for k in stat_patch
                                if wu._norm(now[k]) != wu._norm(t_before[k])]
                return ({k: t_before[k] for k in changed_keys},
                        {k: now[k] for k in changed_keys})

            def stats_inverse(before_map: Dict[str, Any]) -> Dict[str, Any]:
                return {"op": "restore_status_effects", "name": name,
                        "before": before_map, "had_key": t_had_key}

            tstep.begin("character", name, stats_inverse(t_before))

            def reconcile_stats():
                tb, tw = stats_diff()
                return None if not tb else (name, stats_inverse(tb), {"stats": tw})

            # Only the stats whose stored value differs are written: a stat
            # that already holds the value (70.0 for 70, say) is left as it
            # is, so nothing changes outside what the journal records.
            write_stats = {k: v for k, v in stat_patch.items()
                           if wu._norm(t_before[k]) != wu._norm(v)}
            with tstep.writing(reconcile_stats):
                _write_char_fields(name, {}, {}, write_stats)
            tb, tw = stats_diff()
            tstep.attach(name, stats_inverse(tb))
            if tb:
                from app.core import sync_topics
                sync_topics.changed_at(name, topics=("presence", "self"))
            tline = ("stats " + ", ".join(sorted(tb))) if tb else "stats unchanged"
            tstep.complete({"stats": tw}, tline)
            lines.append(tline)

        if body_clean:
            bstep = group_step()
            b_prof = get_character_profile(name) or {}
            b_vals = (copy.deepcopy(b_prof["body_slots"])
                      if isinstance(b_prof.get("body_slots"), dict) else {})
            had_key = "body_slots" in b_prof
            slots_present = sorted(s for s in body_clean if s in b_vals)
            b_before = wu.body_slot_state(b_vals, body_clean)

            def body_diff():
                p = get_character_profile(name) or {}
                now = p.get("body_slots") if isinstance(p.get("body_slots"), dict) else {}
                return wu.body_slot_diff(b_before, wu.body_slot_state(now, body_clean))

            def body_inverse(before_map):
                return {"op": "restore_body_slots", "name": name, "before": before_map,
                        "had_key": had_key, "slots_present": slots_present}

            bstep.begin("character", name, body_inverse(b_before))

            def reconcile_body():
                bb, ww = body_diff()
                return None if not bb else (name, body_inverse(bb), {"slots": ww})

            with bstep.writing(reconcile_body):
                from app.core.character_ops import apply_body_slot_values
                for slot_id, values in body_clean.items():
                    apply_body_slot_values(name, slot_id, values)
            bb, ww = body_diff()
            bstep.attach(name, body_inverse(bb))
            bline = ("body slots " + ", ".join(f"{s}.{a}" for s in sorted(bb)
                                               for a in sorted(bb[s]))
                     if bb else "body slots unchanged")
            bstep.complete({"slots": ww}, bline)
            lines.append(bline)

        if outfits_patch:
            ostep = group_step()
            o_before = set(wu.outfit_rows(name))
            i_before = set(wu.inventory_entries(name))
            refs = sorted({str(p["item_id"]).strip() for o in outfits_patch
                           for p in o.get("pieces") or []
                           if isinstance(p, dict) and p.get("item_id")})
            new_items: List[str] = []
            # Until the write is done the inverse names what to look for (a
            # row left pending by a crash is resolved from it); afterwards the
            # exact ids (world_dev_undo._undo_remove_outfits).
            pending_inv = {"op": "remove_outfits", "name": name,
                           "names": [str(o["name"]).strip() for o in outfits_patch],
                           "outfits_before": sorted(o_before),
                           "inventory_before": sorted(i_before), "refs": refs,
                           "items": []}
            ostep.begin("character", name, pending_inv)

            def on_item(item_id: str) -> None:
                # Durable the moment add_item returns the id.
                new_items.append(str(item_id))
                ostep.attach(name, {**pending_inv, "items": list(new_items)})

            def added_now():
                ours = set(refs) | set(new_items)
                outs = {oid: o for oid, o in wu.outfit_rows(name).items()
                        if oid not in o_before}
                inv = {iid: e for iid, e in wu.inventory_entries(name).items()
                       if iid not in i_before and iid in ours}
                return outs, inv

            def outfit_inverse(outs, inv):
                return {"op": "remove_outfits", "name": name, "outfits": sorted(outs),
                        "inventory": sorted(inv), "items": list(new_items)}

            def reconcile_outfits():
                outs, inv = added_now()
                if not outs and not inv and not new_items:
                    return None
                return (name, outfit_inverse(outs, inv),
                        {"outfits": outs, "inventory": inv})

            applied: List[Dict[str, Any]] = []
            with ostep.writing(reconcile_outfits):
                for outfit in outfits_patch:
                    applied.append(_apply_one_outfit(name, copy.deepcopy(outfit),
                                                     on_item=on_item))
            outs, inv = added_now()
            ostep.attach(name, outfit_inverse(outs, inv))
            created = sum(int(a.get("pieces_created") or 0) for a in applied)
            reused = sum(int(a.get("pieces_reused") or 0) for a in applied)
            oline = (f"outfits added: {', '.join(str(a.get('name')) for a in applied)} "
                     f"({created} new piece(s), {reused} existing)"
                     + _warn_suffix([str(w) for a in applied
                                     for w in a.get("warnings") or []]))
            ostep.complete({"outfits": outs, "inventory": inv}, oline)
            lines.append(oline)

        if home_data:
            hstep = group_step()
            h_before = wu.home_schedule_state(name)
            hstep.begin("character", name, {"op": "restore_home_schedule",
                                             "name": name, "before": h_before})

            def reconcile_home():
                b, w = wu.diff_keys(h_before, wu.home_schedule_state(name))
                return None if not b else (
                    name, {"op": "restore_home_schedule", "name": name, "before": b}, w)

            with hstep.writing(reconcile_home):
                warnings = _apply_home_and_schedule(name, copy.deepcopy(home_data), False)
            b, w = wu.diff_keys(h_before, wu.home_schedule_state(name))
            hstep.attach(name, {"op": "restore_home_schedule", "name": name,
                                "before": b}, before=b)
            hline = (("home " + ", ".join(sorted(b))) if b else "home unchanged") \
                + _warn_suffix([str(x) for x in warnings])
            hstep.complete(w, hline)
            lines.append(hline)

        if known_ids:
            # Its own step with a PER-PLACE inverse: in-game discovery
            # (add_known_location — locked like this step, so never between
            # its read and its write, but at any time between this turn and
            # the undo) extends the list, so a whole-list restore would make
            # the undo "changed since". The
            # inverse removes exactly the places this call added. Still under
            # the keyed_lock("character_profile") taken above.
            kstep = group_step()
            k_raw = stored_known_locations(name)[1]
            k_had_key = isinstance(k_raw, list)
            k_known = [str(v) for v in k_raw if v] if k_had_key else []
            k_missing = [i for i in known_ids if i not in k_known]

            def known_inverse(added: List[str]) -> Dict[str, Any]:
                return {"op": "remove_known_places", "name": name,
                        "ids": list(added), "had_key": k_had_key}

            def added_now() -> List[str]:
                now = _stored_known_ids(name)
                return [i for i in k_missing if i in now]

            # Until the write is done the inverse names every place the call
            # is about to add (none of them was known before, so removing
            # them is exact); afterwards the ones read back.
            kstep.begin("character", name, known_inverse(k_missing))

            def reconcile_known():
                added = added_now()
                return None if not added else (name, known_inverse(added),
                                               {"known": added})

            with kstep.writing(reconcile_known):
                k_stored, _ = _add_known_places(name, known_ids)
            k_added = added_now()
            kstep.attach(name, known_inverse(k_added))
            kline = ((f"known places added: {_place_names(k_added)}" if k_added
                      else "known places unchanged")
                     + f"; knows {len(k_stored)} place(s)")
            kstep.complete({"known": k_added}, kline)
            lines.append(kline)

    # The gaps of the groups this run's calls touched on this character.
    return (f'updated character "{name}": ' + "; ".join(lines)
            + completeness.character_suffix(step.ctx.run_id, name))


# ── Forms of address ─────────────────────────────────────────────────────

@_tool("set_address", True, "set_address{speaker, addressee, text}",
       "how speaker addresses addressee — ONE direction, one line of at most "
       "120 characters (\"calls him Master\"); \"\" clears it")
def _set_address(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 3 (E11). The writer (``relationship.set_address``) strips
    and validates the text: every value it would rewrite is refused here, so
    the stored text is the sent one. A linked body's direction lands on its
    mind (the writer's rule; the line says "stored on <mind>"). A stored
    value the writer would refuse or rewrite is refused up front (no exact
    inverse). The writer fills the reader's defaults (id, history,
    strength, ...) into a sparse row that existed; the inverse therefore
    carries that row's raw columns (``raw``) and the undo writes them back
    (a pending step too: the inverse carries the sent ``text`` and the
    existing row's id up front).
    The writer has no lock of its own; the run freezes the world (accepted
    residual).
    Inverse ``restore_address`` (world_dev_undo)."""
    from app.core.linked_characters import family_of, mind_of
    from app.models import relationship as rel
    from app.models.character import character_row_exists
    _only_keys(args, {"speaker", "addressee", "text"}, "set_address")
    speaker = _str(args, "speaker", required=True)
    addressee = _str(args, "addressee", required=True)
    for who in (speaker, addressee):
        if not character_row_exists(who):
            raise ToolRefusal(f"no character {who!r} — use find_characters")
    if speaker.lower() == addressee.lower():
        raise ToolRefusal("speaker and addressee are the same character")
    if addressee.lower() in {m.lower() for m in family_of(speaker)}:
        raise ToolRefusal(f"{speaker} and {addressee} are one linked family (one "
                          "mind) — there is no form of address between them")
    text = args.get("text")
    if not isinstance(text, str):
        raise ToolRefusal("'text' is required (a string; \"\" clears the form of "
                          "address)")
    try:
        clean = rel.clean_address(text)
    except rel.AddressTextError as exc:
        raise ToolRefusal(str(exc)) from None
    if clean != text:
        raise ToolRefusal("the text would be stored as "
                          + json.dumps(clean, ensure_ascii=False)
                          + " — send it exactly that way")
    mind = mind_of(speaker)
    key = rel.address_key(mind, addressee)
    pair = rel.pair_key(mind, addressee)
    before_row = rel.pair_row(mind, addressee)
    stored = before_row.get(key, "") if before_row is not None else ""
    if stored not in ("", None):
        # The undo puts the key back through the same writer: a stored value
        # the writer would refuse or rewrite (a hand-edited or foreign row)
        # has no exact inverse.
        try:
            stored_ok = rel.clean_address(stored) == stored
        except rel.AddressTextError:
            stored_ok = False
        if not stored_ok:
            raise ToolRefusal(f"the stored form of address of {speaker} toward "
                              f"{addressee} ({json.dumps(stored, ensure_ascii=False)}) "
                              "is not a valid one-line text — it cannot be restored "
                              "exactly; fix it in Game-Admin → Characters → Relationships")
    if stored == text:
        raise ToolRefusal(f"already set: {speaker} addresses {addressee} "
                          + (json.dumps(text, ensure_ascii=False) if text
                             else "without a form of address"))
    step.prepare()
    before = (before_row.get(key, wu.ABSENT) if before_row is not None
              else wu.ABSENT)
    inverse = {"op": "restore_address", "speaker": mind, "addressee": addressee,
               "pair": pair, "key": key, "before": before, "text": text,
               "row_created": before_row is None,
               # A row that existed keeps its id; a created one gets it at
               # attach / reconcile.
               "row_id": (before_row.get("_db_id") if before_row is not None
                          else None),
               # The stored columns of a row that existed: the writer merges
               # the reader's defaults into a sparse row, the undo writes
               # these back.
               "raw": (rel.raw_pair_row(int(before_row["_db_id"]))
                       if before_row is not None else None)}
    step.begin("relationship", pair, inverse)

    def written_of(row: Dict[str, Any]) -> Dict[str, Any]:
        return {"value": row.get(key, wu.ABSENT), "row": row}

    def reconcile():
        row = rel.pair_row(mind, addressee)
        if row is None or (before_row is not None
                           and wu._norm(row) == wu._norm(before_row)):
            return None
        return pair, {**inverse, "row_id": row.get("_db_id")}, written_of(row)

    with step.writing(reconcile):
        # The ORIGINAL speaker: the writer marks a leader row a body
        # created as ``mind_only``.
        if not rel.set_address(speaker, addressee, text):
            raise ToolRefusal("the form of address was not stored")
    row = rel.pair_row(mind, addressee)
    if row is None:
        raise RuntimeError(f"set_address stored no row for {pair}")
    inverse["row_id"] = row.get("_db_id")
    step.attach(pair, inverse)
    line = (f"{speaker} addresses {addressee}: "
            + (json.dumps(text, ensure_ascii=False) if text
               else "form of address cleared")
            + (f" (stored on {mind})" if mind != speaker else ""))
    step.complete(written_of(row), line)
    return line


def _address_lines(name: str) -> List[str]:
    """``<a> → <b>: "<text>"`` per pair of *name* with a direction set (both
    directions, the mind's rows included for a linked body)."""
    from app.core.linked_characters import family_of, mind_of
    from app.models.relationship import get_address, get_character_relationships
    family = {m.lower() for m in family_of(name)}
    others: List[str] = []
    for who in {name, mind_of(name)}:
        for r in get_character_relationships(who):
            for other in (str(r.get("character_a") or ""), str(r.get("character_b") or "")):
                if other and other.lower() not in family and other not in others:
                    others.append(other)
    out: List[str] = []
    for other in sorted(others, key=str.lower):
        for a, b in ((name, other), (other, name)):
            text = get_address(a, b)
            if text:
                out.append(f"{a} → {b}: " + json.dumps(text, ensure_ascii=False))
    return out


# ── Secrets ──────────────────────────────────────────────────────────────

#: Longest secret text and consequence text the builder may send (E12: a
#: prompt block, not a novel).
MAX_SECRET_CHARS = 1000
MAX_SECRET_CONSEQUENCE_CHARS = 500


def _secret_names(args: Dict[str, Any], key: str, owner: str,
                  family: set) -> List[str]:
    """A list of existing character names other than the owner's family,
    no duplicates — refused otherwise (nothing is rewritten)."""
    from app.models.character import character_row_exists
    value = args.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise ToolRefusal(f"'{key}' must be a list of character names")
    seen: set = set()
    for n in value:
        if not n or n != n.strip():
            raise ToolRefusal(f"'{key}': {n!r} is no character name (no empty names, no "
                              "leading or trailing blanks)")
        if n.lower() in seen:
            raise ToolRefusal(f"'{key}' names {n} twice")
        seen.add(n.lower())
        if not character_row_exists(n):
            raise ToolRefusal(f"'{key}': no character {n!r} — use find_characters")
        if n.lower() in family:
            raise ToolRefusal(f"'{key}': {n} is {owner} or one of its linked family — "
                              "the keeper of a secret is never listed there")
    return list(value)


@_tool("add_secret", True,
       "add_secret{name, content, category?, severity?, known_by?, related_characters?, "
       "related_location?, consequences?}",
       "a secret the character keeps (categories and severities: list_catalog "
       "secret_categories)")
def _add_secret(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 4 (E12). The writer (``secrets.add_secret``) clamps the
    severity, rewrites an unknown category, strips the texts and stores the
    knowers as minds: every value it would rewrite is refused here, so the
    stored secret is the sent one. The secret is stored under the owner's
    MIND (a linked body is recorded as its ``body``). Inverse
    ``delete_secret{owner (the mind), id}`` (world_dev_undo); delete_created
    removes one only in the same turn (E2). Accepted residual (like the rules layer's
    ``save_rules``): the writer (``secrets._save_secrets``) re-serialises
    every secret of the mind on each add and delete, so a FOREIGN legacy or
    sparse secret row of the same mind may come back with the reader's
    defaults filled in (meta ``id``, ``category``, ``severity``,
    ``known_by``/``discovered_by``, ...; ``visibility`` rewritten) — same
    meaning; byte-for-byte holds for the run's own row. The admin's own add
    and delete do the same today."""
    from app.core.keyed_lock import keyed_lock
    from app.core.linked_characters import family_of, mind_of
    from app.models import secrets as sec
    from app.models.character import character_row_exists
    from app.models.world import get_location_by_id
    allowed = {"name", "content", "category", "severity", "known_by",
               "related_characters", "related_location", "consequences"}
    _only_keys(args, allowed, "add_secret")
    name = _str(args, "name", required=True)
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ToolRefusal("'content' is required (the secret, a non-empty string)")
    if content != content.strip():
        raise ToolRefusal("'content' must not start or end with blanks (it would be "
                          "stored stripped)")
    if len(content) > MAX_SECRET_CHARS:
        raise ToolRefusal(f"'content' is {len(content)} characters — at most "
                          f"{MAX_SECRET_CHARS}")
    category = args.get("category", "personal")
    if category not in sec.VALID_CATEGORIES:
        raise ToolRefusal(f"'category' {category!r} is none of: "
                          + ", ".join(sec.VALID_CATEGORIES))
    severity = args.get("severity", 2)
    if (isinstance(severity, bool) or not isinstance(severity, int)
            or severity not in sec.SEVERITY_LABELS):
        raise ToolRefusal("'severity' must be a whole number "
                          + ", ".join(f"{k} ({v})" for k, v in sorted(sec.SEVERITY_LABELS.items())))
    family = {m.lower() for m in family_of(name)} | {name.lower()}
    known_by = _secret_names(args, "known_by", name, family)
    for n in known_by:
        if mind_of(n) != n:
            raise ToolRefusal(f"'known_by': name the leader {mind_of(n)} instead of {n} — "
                              "a body knows what its leader knows")
    related = _secret_names(args, "related_characters", name, family)
    related_location = args.get("related_location")
    if related_location is not None:
        if not isinstance(related_location, str) or not related_location.strip():
            raise ToolRefusal("'related_location' must be a location id")
        if get_location_by_id(related_location) is None:
            raise ToolRefusal(f"'related_location': no location {related_location!r} — "
                              "use find_locations")
    consequences = args.get("consequences", "")
    if not isinstance(consequences, str):
        raise ToolRefusal("'consequences' must be a string")
    if consequences != consequences.strip():
        raise ToolRefusal("'consequences' must not start or end with blanks (it would be "
                          "stored stripped)")
    if len(consequences) > MAX_SECRET_CONSEQUENCE_CHARS:
        raise ToolRefusal(f"'consequences' is {len(consequences)} characters — at most "
                          f"{MAX_SECRET_CONSEQUENCE_CHARS}")
    mind = mind_of(name)
    # A strict read before prepare: a broken stored row of the mind is a
    # clear refusal here, not an error after the step was prepared.
    try:
        sec.list_secrets(mind, strict=True)
    except Exception as exc:
        raise ToolRefusal(f"a stored secret of {mind} cannot be read ({exc}) — "
                          "fix or delete that row in Game-Admin first") from exc
    step.prepare()
    # The writer's own lock (re-entrant): nothing foreign lands between the
    # id read, the write and the reconcile.
    with keyed_lock("secrets", mind):
        ids_before = {str(s.get("id")) for s in sec.list_secrets(mind, strict=True)}
        step.begin("secret", None, None)

        def new_row() -> Optional[Dict[str, Any]]:
            return next((s for s in sec.list_secrets(mind, strict=True)
                         if str(s.get("id")) not in ids_before
                         and s.get("content") == content), None)

        def reconcile():
            row = new_row()
            if row is None:
                return None
            sid_ = str(row.get("id"))
            return sid_, {"op": "delete_secret", "owner": mind, "id": sid_}, row

        with step.writing(reconcile):
            made = sec.add_secret(name, content, category=category, severity=severity,
                                  related_characters=related or None,
                                  related_location=related_location,
                                  consequences_if_revealed=consequences,
                                  source="manual", known_by=known_by or None)
            sid = str(made.get("id") or "")
            # The writer logs and swallows a failed save: read it back.
            if not sid or sec.get_secret(mind, sid) is None:
                raise RuntimeError("the secret was not stored")
        inverse = {"op": "delete_secret", "owner": mind, "id": sid}
        step.attach(sid, inverse)
        row = sec.get_secret(mind, sid)
    line = (f"added secret {sid} of {name} ({category}, severity {severity} "
            f"{sec.SEVERITY_LABELS[severity]}), known by "
            + (", ".join(known_by) or "nobody")
            + (f" (stored on {mind})" if mind != name else ""))
    step.complete(row, line)
    return line


def _secret_lines(name: str) -> List[str]:
    """``<id> <category>/<severity>: <content> — known by …`` per secret of
    *name*'s mind."""
    from app.models.secrets import list_secrets
    out = []
    for s in list_secrets(name):
        out.append(f"{s.get('id')} {s.get('category')}/{s.get('severity')}: "
                   + _short(s.get("content"), 80) + " — known by "
                   + (", ".join(str(k) for k in s.get("known_by") or []) or "nobody"))
    return out


def _secret_refs(secret_rows: List[Dict[str, Any]]) -> List[str]:
    """``secret <id> of <owner>`` (+ why) per row of
    ``secrets.secrets_naming``."""
    return [f"secret {r['secret'].get('id')} of {r['owner']}"
            + (f" ({', '.join(w for w in r['why'] if w != 'location')})"
               if any(w != "location" for w in r["why"]) else "")
            for r in secret_rows]


def _references_to_character(name: str) -> List[str]:
    """What still names *name* outside its own rows (which delete_character
    removes with it and a re-creation brings back): secrets of OTHER minds
    that list it as a knower or a related character. Both delete_created
    paths refuse while any is left — never a dangling reference. Deliberately
    not in ``_character_delete_blockers`` (the same-turn path never calls
    those). World rules whose ``character`` is it or whose condition names
    it (``rule <id> "<name>"``) are listed too. A read error of either
    refuses the delete (``_naming_refs``)."""
    from app.models import rules as rules_mod, secrets as secrets_mod
    return (_secret_refs([r for r in _naming_refs(secrets_mod.secrets_naming, "secrets", name=name)
                          if r["owner"] != name])
            + _rule_refs(_naming_refs(rules_mod.rules_naming, "world rules", character=name)))


def _naming_refs(fn: Callable[..., List[Dict[str, Any]]], label: str,
                 **kw: Any) -> List[Dict[str, Any]]:
    """The rows of a strict "who names it" reader (``rules.rules_naming``,
    ``secrets.secrets_naming``), called with *kw*. Any exception — a broken
    rules layer (``RuleWriteError``), a locked table — refuses the delete,
    like ``_event_refs``: a read error is never read as "nothing names it".
    The callers run before the first write, so a refusal leaves only a
    ``refused`` journal row."""
    try:
        return fn(**kw)
    except Exception as e:
        raise ToolRefusal(f"the {label} could not be read ({e}) — nothing was deleted") from e
