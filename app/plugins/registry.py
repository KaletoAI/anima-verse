"""Package registry — aggregated contributions of skill packages.

A skill package (a folder under ``plugins/`` with a ``plugin.yaml``) may
contribute more than skill classes. The registry holds the parsed
manifests and exposes aggregated views for the core mechanisms that
consume them:

- LLM template dirs      -> app/core/prompt_templates.py (search path)
- character fragments    -> app/models/character_template.py (merge)
- config subsections     -> app/core/config_schema.py (admin settings)
- state-flag specs       -> app/core/flag_lifecycle.py (lifecycle executor)
- default-enabled skills -> app/core/character_ops.py (new characters)
- skill pairs            -> character skills UI (paired verb toggles)

Rule R1 (plan-skill-plugin-architecture.md): core code never references a
concrete skill by name — everything the core knows about skills comes from
these declarations at runtime. The registry itself is pure data; the
wiring (template search paths, cache invalidation) is done by the loader.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.log import get_logger

logger = get_logger("plugin_registry")


@dataclass
class SkillEntry:
    """One verb (tool) provided by a package."""
    skill_id: str
    module: str = "skill.py"
    class_name: str = ""          # empty = first PluginSkill subclass in module
    params: Dict[str, Any] = field(default_factory=dict)  # constructor kwargs
    always_load: bool = False     # load always, activation per character
    default_enabled: bool = False  # enabled by default for new characters
    # Character templates whose own closed skill list (``default_skills``) this verb joins, by template name.
    default_for: List[str] = field(default_factory=list)
    # Tool metadata flags (F7) — stamped onto the instance by the loader:
    singleton: bool = False           # only the last call per stream sticks
    suppress_in_person: bool = False  # hidden while partners share a room
    cascade_brake: bool = False       # reply_only_to gate for messaging cascades
    search_intent: bool = False       # search-forcing hint targets this tool
    delivers_speech: bool = False     # verb delivers spoken dialogue (B-lite net)
    # Declarative intents (F6): [INTENT: <type>] markers this verb executes
    # (handle_intent on the class) + params carrying comparable content.
    intents: List[str] = field(default_factory=list)
    intent_payload_keys: List[str] = field(default_factory=list)
    user_notification: bool = False   # result becomes a user notification
    remote_comm: bool = False         # verb reaches characters not present
    progress_type: str = ""           # count-based intent/assignment progress type
    label: str = ""                   # what an admin page calls the verb ("" = its tool name in words)
    # The verb in the storyteller's skill list (Game-Admin → Storyteller): {hint, enabled} — enabled = on in a new world.
    storyteller: Dict[str, Any] = field(default_factory=dict)


@dataclass
class FlagSpec:
    """Declared lifecycle of a state flag owned by a package.

    The core flag-lifecycle executor renders ``prompt_when_set`` into the
    character's situation context while the flag is set, and auto-clears
    the flag by invoking the ``cleared_by`` verb — so decay runs exactly
    the same side effects as an LLM tool call.
    """
    flag: str                     # key in get_state_flags()
    package_id: str
    cleared_by: str = ""          # skill_id of the clearing verb
    prompt_when_set: str = ""     # situation line; {name}/{clear_tool} placeholders
    ttl_minutes: int = 0          # 0 = no time decay
    ttl_config: str = "ttl_minutes"  # package config field overriding ttl_minutes
    reset_on_location_change: bool = False
    distracting: bool = False     # a set flag occupies the character's attention


def _parse_applicability(raw, label):
    """``(applies_to, templates)`` of a rig or region declaration — the one
    rule both follow: ``applies_to`` maps fields to non-empty scalar lists,
    ``templates`` is ``*``, template names or a feature selector (absent =
    None, the owning slot decides). ValueError otherwise."""
    conditions = raw.get("applies_to", {})
    if not isinstance(conditions, dict) or any(
            not isinstance(k, str) or not k or not isinstance(v, list) or not v
            or any(not isinstance(x, (str, int, float, bool, type(None))) for x in v)
            for k, v in conditions.items()):
        raise ValueError(f"{label}.applies_to must map fields to non-empty scalar lists")
    if "apply_to" in raw:
        raise ValueError(f"use {label}.templates for template selection and {label}.applies_to for conditions")
    templates = raw.get("templates")
    if "templates" in raw and not (
            templates == "*"
            or (isinstance(templates, list) and templates
                and all(isinstance(v, str) and v.strip() for v in templates))
            or (isinstance(templates, dict) and set(templates) == {"feature"}
                and isinstance(templates["feature"], str) and templates["feature"].strip())):
        raise ValueError(f"{label}.templates requires template names, * or a feature selector")
    return conditions, templates


def _is_finite_number(value):
    import math
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


@dataclass
class RigSpec:
    """Validated declaration; operation parameters remain opaque in P0."""
    id: str
    op: str
    chains: List[List[Dict[str, str]]]
    params: Dict[str, Any] = field(default_factory=dict)
    applies_to: Dict[str, List[Any]] = field(default_factory=dict)
    depends_on: str | None = None
    external_parents: List[str] = field(default_factory=list)
    length: float = 1.0
    girth: float = 1.0
    scale_axis: str = "centroid"
    rigid_tail: int = 0          # last links per chain carried rigidly by their parent (motion only)
    freq_hz: float = 2.2
    zeta: float = 0.15
    gravity: float = 0.35
    spill: float = 0.0
    flatten: float = 0.0
    stretch: float = 0.0
    spread: float = 0.5
    flatten_floor: float | None = None
    translate: float = 0.0
    sag_max_deg: float = 25.0    # For chains, bounds the whole chain static droop.
    spill_max_deg: float = 25.0
    head_sag: float = 1.0
    attribute_profiles: Dict[str, Dict[str, Dict[str, float]]] = field(default_factory=dict)
    axis_gain: List[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    gain: float = 1.0
    max_deg: float = 25.0
    squash: List[float] = field(default_factory=lambda: [0.6, 1.4])
    rest_max_deg: float = 90.0
    straighten_deg: float = 0.0
    freetext_clothing_gain: float = 1.0
    templates: Any = None
    controls: Optional[List[str]] = None
    # Mesh detail that exists only while the slot is uncovered: the base body
    # keeps a second model without these groups (``model3d/covered/``), and an
    # outfit whose worn pieces cover the slot is built from that one.
    exposed_only: bool = False
    # What a ``pair_tip`` group leaves where it would sit while a model has it
    # switched off: "nothing" (the source surface as it is) or "neutralise"
    # (the skin smoothed and painted over with the colour around it).
    when_off: str = "nothing"
    # How much a worn piece in a clothing slot lifts this group when the piece
    # sets no ``outfit_piece.lift`` of its own: ``{clothing slot: 0..1}``.
    # Only the slots named here lift the group at all (``motion_payload``).
    clothing_lift_default: Dict[str, float] = field(default_factory=dict)
    # Named poses a state may name (``prompt_filters.bone_pose`` = {group: pose id}): {pose id: {BONE_POSE_FIELDS
    # values, rigid 0|1}} — the values belong to the package (``prompt_filters.validate_pose_values``).
    poses: Dict[str, Dict[str, float]] = field(default_factory=dict)
    # The pose the Poses → Places preview pre-selects for this group ("" = at rest); must name one of ``poses``.
    preview_pose: str = ""
    # The clothing slots that must be FREE before this group's part may be used in a contact clip (owner decision
    # 2026-11-25, ``app/core/contact_clothing.py``): a piece on one of them, or one that ``covers`` one, blocks the
    # clip unless it is worn open or declared ``outfit_piece.open_below``. Empty = the group is no contact part.
    contact_free: List[str] = field(default_factory=list)
    # The clothing slots (a subset of the owning slot's ``covered_by``) whose OCCUPANT hides the group
    # (``extension_rig.cover_state``): under any other covering piece — one that only ``covers`` such a slot
    # included — the group stays as an invisible collider. Empty = ``covered_by``, and a ``covers`` hides as well
    # (the rule before the field existed).
    hide_under: List[str] = field(default_factory=list)
    # ``{"inflate": m, "radius": m|None}``: while covered (not hidden) the group shapes the drape over it — its part
    # node (``radius`` None) or a sphere of ``radius`` around each chain's last bone (a group without a part node).
    drape_collider: Optional[Dict[str, Any]] = None
    # ``{pose id: "exposed"}``: the pose applies only while the group is exposed (``motion_payload``).
    pose_requires: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw, attributes=None, covered_by=None):
        """Reject malformed chains, conditions and non-finite physics values.

        ``covered_by``: the owning body slot's clothing slots; when given,
        ``clothing_lift_default`` may name only those."""
        import math
        from app.core.rig_contract import BASE_JOINT_KEYS, norm_bone_name
        if not isinstance(raw, dict):
            raise ValueError("rig must be a mapping")
        for key in ("id", "op"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                raise ValueError(f"rig.{key} must be a non-empty string")
        params = raw.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("rig.params must be a mapping")
        conditions, templates = _parse_applicability(raw, "rig")
        chains = raw.get("chains")
        if not isinstance(chains, list) or (not chains and raw["op"].strip() != "inset_part"):
            raise ValueError("rig.chains must be a non-empty list")
        seen = set()
        result = []
        for chain in chains:
            if not isinstance(chain, list) or not chain:
                raise ValueError("rig chain must be a non-empty list")
            earlier = set()
            clean = []
            for link in chain:
                if not isinstance(link, dict) or any(
                        not isinstance(link.get(k), str) or not link[k].strip()
                        for k in ("bone", "parent")):
                    raise ValueError("rig link requires bone and parent strings")
                bone, parent = link["bone"].strip(), link["parent"].strip()
                key = norm_bone_name(bone)
                if not key or key in seen or key in BASE_JOINT_KEYS:
                    raise ValueError(f"duplicate or reserved bone: {bone}")
                if norm_bone_name(parent) not in BASE_JOINT_KEYS and parent not in earlier and clean:
                    raise ValueError(f"parent must be a base joint or earlier chain link: {parent}")
                clean.append({"bone": bone, "parent": parent})
                earlier.add(bone)
                seen.add(key)
            result.append(clean)
        if raw["op"].strip() == "attached_part_bone" and (params or any(len(c) != 1 for c in result)):
            raise ValueError("attached_part_bone requires one-link chains and no params")
        spec = cls(raw["id"].strip(), raw["op"].strip(), result,
                   dict(params), dict(conditions))
        spec.external_parents = [chain[0]["parent"] for chain in result
                                 if norm_bone_name(chain[0]["parent"]) not in BASE_JOINT_KEYS]
        from app.core.extension_rig import MOTION_FIELDS
        controls = raw.get("controls")
        if controls is not None and (
                not isinstance(controls, list) or not controls
                or any(not isinstance(name, str) or name not in (*MOTION_FIELDS, "bounce", "weight") for name in controls)
                or len(set(controls)) != len(controls)):
            raise ValueError("rig.controls requires unique known control names")
        spec.controls = list(controls) if controls is not None else None
        spec.templates = templates
        axis = raw.get("scale_axis", spec.scale_axis)
        if axis not in ("centroid", "bone"):
            raise ValueError("rig.scale_axis must be centroid or bone")
        spec.scale_axis = axis
        tail = raw.get("rigid_tail", spec.rigid_tail)
        if isinstance(tail, bool) or not isinstance(tail, int) or tail < 0 or any(tail >= len(chain) for chain in result):
            raise ValueError("rig.rigid_tail must be a whole number below every chain length")
        spec.rigid_tail = tail
        bounds = {"length": (.5, 3), "girth": (.5, 2), "freq_hz": (0, None), "zeta": (0, None),
                  "gravity": (0, None), "head_sag": (0, 1), "spill": (0, 1), "translate": (0, 1), "flatten": (0, 1), "stretch": (0, 1), "spread": (0, 1), "gain": (0, 1),
                  "max_deg": (0, 180), "rest_max_deg": (0, 180),
                  "straighten_deg": (0, 180), "freetext_clothing_gain": (0, 1)}
        for key, (lo, hi) in bounds.items():
            value = raw.get(key, getattr(spec, key))
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"rig.{key} must be numeric")
            if not math.isfinite(value) or value < lo or (hi is not None and value > hi) or (key == "freq_hz" and value == 0):
                raise ValueError(f"rig.{key} outside allowed range")
            setattr(spec, key, float(value))
        sag = raw.get("sag_max_deg", spec.max_deg)
        if isinstance(sag, bool) or not isinstance(sag, (int, float)) or not math.isfinite(sag) or not 0 <= sag <= 180:
            raise ValueError("rig.sag_max_deg outside allowed range")
        spec.sag_max_deg = float(sag)
        spill_max = raw.get("spill_max_deg", spec.sag_max_deg)
        if isinstance(spill_max, bool) or not isinstance(spill_max, (int, float)) or not math.isfinite(spill_max) or not 0 <= spill_max <= 180:
            raise ValueError("rig.spill_max_deg outside allowed range")
        spec.spill_max_deg = float(spill_max)
        profiles = raw.get("attribute_profiles", {})
        fields = {"freq_hz", "zeta", "gravity", "gain", "max_deg", "sag_max_deg", "spill_max_deg", "head_sag", "flatten", "stretch", "spread", "flatten_floor", "spill", "translate"}
        if not isinstance(profiles, dict):
            raise ValueError("rig.attribute_profiles must be a mapping")
        for key, choices in profiles.items():
            if not isinstance(key, str) or not key or (attributes is not None and key not in attributes):
                raise ValueError("attribute profile must name a declared slot attribute")
            if not isinstance(choices, dict):
                raise ValueError("attribute profile values must be a mapping")
            for value, multipliers in choices.items():
                if not isinstance(value, str) or not value or not isinstance(multipliers, dict) or set(multipliers) - fields:
                    raise ValueError("invalid attribute profile multipliers")
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
                       or (f == "freq_hz" and v == 0) for f, v in multipliers.items()):
                    raise ValueError("attribute profile multipliers must be finite and nonnegative")
        spec.attribute_profiles = {key: {value: dict(row) for value, row in choices.items()}
                                   for key, choices in profiles.items()}
        axis_gain = raw.get("axis_gain", spec.axis_gain)
        if not isinstance(axis_gain, list) or len(axis_gain) != 3 or any(
                isinstance(v, bool) or not isinstance(v, (int, float))
                or not math.isfinite(v) or not 0 <= v <= 1 for v in axis_gain):
            raise ValueError("rig.axis_gain requires three finite gains in [0,1]")
        spec.axis_gain = list(axis_gain)
        squash = raw.get("squash", spec.squash)
        if not isinstance(squash, list) or len(squash) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (int, float))
                or not math.isfinite(v) or v <= 0 for v in squash
        ) or not squash[0] <= 1 <= squash[1]:
            raise ValueError("rig.squash requires 0 < min <= 1 <= max")
        spec.squash = list(squash)
        if "flatten_floor" in raw:
            floor = raw["flatten_floor"]
            if isinstance(floor, bool) or not isinstance(floor, (int, float)) or not math.isfinite(floor) or not 0 <= floor <= 1:
                raise ValueError("rig.flatten_floor outside allowed range")
            spec.flatten_floor = float(floor)
        exposed_only = raw.get("exposed_only", False)
        if not isinstance(exposed_only, bool):
            raise ValueError("rig.exposed_only must be a boolean")
        spec.exposed_only = exposed_only
        when_off = raw.get("when_off", "nothing")
        if when_off not in ("nothing", "neutralise"):
            raise ValueError("rig.when_off must be 'nothing' or 'neutralise'")
        if when_off != "nothing" and raw["op"].strip() != "pair_tip":
            raise ValueError("rig.when_off applies to pair_tip groups only")
        spec.when_off = when_off
        lift = raw.get("clothing_lift_default", {})
        if not isinstance(lift, dict) or any(
                not isinstance(slot, str) or not slot.strip()
                or isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 <= value <= 1
                for slot, value in lift.items()):
            raise ValueError("rig.clothing_lift_default must map clothing slots to numbers in 0..1")
        if covered_by is not None and set(slot.strip() for slot in lift) - set(covered_by):
            raise ValueError("rig.clothing_lift_default may name only the slot's covered_by")
        spec.clothing_lift_default = {slot.strip(): float(value) for slot, value in lift.items()}
        poses = raw.get("poses", {})
        if not isinstance(poses, dict):
            raise ValueError("rig.poses must map pose ids to mappings")
        from app.core.prompt_filters import validate_pose_id, validate_pose_values
        # ``requires`` leaves the pose before its values are validated: ``poses`` carries numbers only.
        requires = {}
        for pose_id, values in poses.items():
            if isinstance(values, dict) and "requires" in values:
                if values["requires"] != "exposed":
                    raise ValueError(f"rig.poses.{pose_id}.requires must be 'exposed'")
                requires[pose_id] = "exposed"
        spec.poses = {validate_pose_id(pose_id, where="rig.poses id"):
                      validate_pose_values({k: v for k, v in values.items() if k != "requires"}
                                           if isinstance(values, dict) else values,
                                           spec.controls, where=f"rig.poses.{pose_id}")
                      for pose_id, values in poses.items()}
        spec.pose_requires = requires
        preview_pose = raw.get("preview_pose", "")
        if not isinstance(preview_pose, str) or (preview_pose and preview_pose not in spec.poses):
            raise ValueError("rig.preview_pose must name one of the group's poses")
        spec.preview_pose = preview_pose
        spec.contact_free = _parse_contact_free(raw, "rig")
        spec.hide_under = _parse_hide_under(raw, "rig", covered_by)
        spec.drape_collider = _parse_drape_collider(raw)
        return spec


#: ``drape_collider`` bounds in metres: the inflate a collider surface gets, the sphere radius of a group without a
#: part node.
DRAPE_COLLIDER_INFLATE = (0.0, 0.01)
DRAPE_COLLIDER_RADIUS = (0.002, 0.02)
#: ``drape_collider.flatten`` bounds: the share of its forward reach a pressed part keeps (1 = not pressed).
DRAPE_COLLIDER_FLATTEN = (0.1, 1.0)


def _parse_hide_under(raw, label, covered_by):
    """``hide_under`` of a rig or region: clothing-slot names (``strip().lower()``, no duplicates), a subset of the
    owning slot's ``covered_by`` when that is given (absent = [])."""
    value = raw.get("hide_under", [])
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f"{label}.hide_under must be a list of clothing slot names")
    slots = list(dict.fromkeys(v.strip().lower() for v in value))
    if covered_by is not None and set(slots) - {str(c).strip().lower() for c in covered_by}:
        raise ValueError(f"{label}.hide_under may name only the slot's covered_by")
    return slots


def _parse_drape_collider(raw):
    """``drape_collider`` of a rig: None when absent, else ``{"inflate": m, "radius": m|None, "flatten": share}``
    (``flatten`` absent = 1.0, not pressed)."""
    value = raw.get("drape_collider")
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"inflate", "radius", "flatten"} or "inflate" not in value:
        raise ValueError("rig.drape_collider requires inflate and allows radius and flatten")
    inflate, radius, flatten = value["inflate"], value.get("radius"), value.get("flatten", 1.0)
    lo, hi = DRAPE_COLLIDER_FLATTEN
    if not _is_finite_number(flatten) or not lo <= flatten <= hi:
        raise ValueError(f"rig.drape_collider.flatten must lie in [{lo}, {hi}]")
    lo, hi = DRAPE_COLLIDER_INFLATE
    if not _is_finite_number(inflate) or not lo <= inflate <= hi:
        raise ValueError(f"rig.drape_collider.inflate must lie in [{lo}, {hi}]")
    if radius is not None:
        lo, hi = DRAPE_COLLIDER_RADIUS
        if not _is_finite_number(radius) or not lo <= radius <= hi:
            raise ValueError(f"rig.drape_collider.radius must lie in [{lo}, {hi}]")
    return {"inflate": float(inflate), "radius": float(radius) if radius is not None else None,
            "flatten": float(flatten)}


def _parse_contact_free(raw, label):
    """``contact_free`` of a rig or region: a list of non-empty clothing-slot names (absent = [])."""
    value = raw.get("contact_free", [])
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f"{label}.contact_free must be a list of clothing slot names")
    return list(dict.fromkeys(v.strip().lower() for v in value))


def _parse_reference_text(raw, attributes, field, *, allow_by=True):
    """One reference text of a ``mesh_part`` (Rulings A95 / A101 / A103), normalised: ``""`` when absent, the
    stripped text for a plain text, else ``{by, values, default, backends}`` (``by`` "" for a plain base text;
    ``backends`` a list of ``{match, values, default}``, values/default "" or {} where the entry leaves the base's).
    ValueError on any other shape."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        if not raw.strip():
            raise ValueError(f"mesh_part.{field} must be a non-empty string or a mapping when given")
        return raw.strip()
    shape = ("by (a declared attribute), values {option: text}, an optional default text and optional backends"
             if allow_by else "a default text and optional backends")
    error = ValueError(f"mesh_part.{field} mapping requires {shape}")
    if not isinstance(raw, dict) or set(raw) - ({"by", "values", "default", "backends"} if allow_by
                                                else {"default", "backends"}):
        raise error

    def text(value):
        if not isinstance(value, str) or not value.strip():
            raise error
        return value.strip()

    def options(values):
        if not isinstance(values, dict) or not values:
            raise error
        return {str(k): text(v) for k, v in values.items()}

    by = raw.get("by")
    if by is not None and by not in attributes:
        raise error
    if (by is None) != ("values" not in raw):
        raise error
    values = options(raw["values"]) if by is not None else {}
    default = text(raw["default"]) if "default" in raw else ""
    if by is None and not default:
        raise error
    entries = raw.get("backends", [])
    if not isinstance(entries, list):
        raise error
    backends = []
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) - {"match", "values", "default"}
                or not isinstance(entry.get("match"), str) or not entry["match"].strip()
                or ("values" in entry and by is None) or not ({"values", "default"} & set(entry))):
            raise error
        backends.append({"match": entry["match"].strip(),
                         "values": options(entry["values"]) if "values" in entry else {},
                         "default": text(entry["default"]) if "default" in entry else ""})
    return {"by": by or "", "values": values, "default": default, "backends": backends}


@dataclass
class MeshPartSpec:
    """Slot-owned declaration for a procedural mesh input variant."""
    switch: str
    tpose_prompt: str
    lora_patterns: List[str]
    rigs: Dict[str, Dict[str, Any]]
    # The full-body references (Ruling A95): what the region shows there instead of the slot's own texts
    # (placeholders as in the slot's prompt texts) and what their negative adds; "" = nothing.
    # A text, or {by, values: {option: text}, default} (Ruling A101), or a mapping that adds ``backends``
    # (Ruling A103): [{match: <glob over the rendering backend's name and model>, values, default}].
    reference_prompt: Any = ""
    reference_negative: Any = ""   # a text, or {default: text, backends: [{match, default}]} (Ruling A103)

    @classmethod
    def parse(cls, raw, attributes, rigs):
        import math
        if not isinstance(raw, dict):
            raise ValueError("mesh_part must be a mapping")
        if set(raw) - {"switch", "tpose_prompt", "lora_patterns", "rigs", "reference_prompt", "reference_negative"}:
            raise ValueError("unknown mesh_part keys")
        if not isinstance(raw.get("switch"), str) or not raw["switch"].strip():
            raise ValueError("mesh_part.switch must be a non-empty string")
        # Optional since Ruling A74a: without it the mesh input names nothing for the part.
        if "tpose_prompt" in raw and (not isinstance(raw["tpose_prompt"], str) or not raw["tpose_prompt"].strip()):
            raise ValueError("mesh_part.tpose_prompt must be a non-empty string when given")
        reference = _parse_reference_text(raw.get("reference_prompt"), attributes, "reference_prompt")
        negative = _parse_reference_text(raw.get("reference_negative"), attributes, "reference_negative",
                                         allow_by=False)
        switch = attributes.get(raw["switch"], {})
        if (not isinstance(switch, dict) or switch.get("type") != "select"
                or not isinstance(switch.get("options"), list) or "on" not in switch["options"]):
            raise ValueError("mesh_part.switch requires a select with on option")
        patterns = raw.get("lora_patterns", [])
        if not isinstance(patterns, list) or any(not isinstance(p, str) or not p.strip() for p in patterns):
            raise ValueError("mesh_part.lora_patterns requires non-empty glob strings")
        entries = raw.get("rigs")
        if not isinstance(entries, dict) or not entries:
            raise ValueError("mesh_part.rigs requires a non-empty mapping")
        clean = {}
        for rig_id, entry in entries.items():
            if rig_id not in {rig.id for rig in rigs}:
                raise ValueError("mesh_part.rigs must name rigs of this slot")
            if not isinstance(entry, dict) or set(entry) - {"params", "attribute_params"}:
                raise ValueError("mesh_part rig requires params and attribute_params mappings")
            params, mappings = entry.get("params", {}), entry.get("attribute_params", {})
            if not isinstance(params, dict) or not isinstance(mappings, dict):
                raise ValueError("mesh_part rig requires params and attribute_params mappings")
            for param, mapping in mappings.items():
                if (not isinstance(param, str) or not param.strip() or not isinstance(mapping, dict)
                        or set(mapping) != {"attribute", "values"}
                        or not isinstance(mapping.get("attribute"), str)
                        or not isinstance(attributes.get(mapping["attribute"]), dict)):
                    raise ValueError("mesh_part attribute_params requires a declared attribute")
                values = mapping["values"]
                options = attributes[mapping["attribute"]].get("options", [])
                if not isinstance(values, dict) or any(
                        key not in options or isinstance(value, bool)
                        or not isinstance(value, (int, float)) or not math.isfinite(value)
                        for key, value in values.items()):
                    raise ValueError("mesh_part attribute values require declared options and finite numbers")
            clean[rig_id] = {"params": dict(params), "attribute_params": dict(mappings)}
        return cls(raw["switch"], str(raw.get("tpose_prompt") or "").strip(), list(patterns), clean,
                   reference or "", negative or "")


@dataclass
class PartShape:
    """What a procedural part looks like (``part_shapes`` of a body slot, one entry per ``mesh_part`` rig): the
    settings of its Blender op that are the package's own, merged below the rig's ``params`` when the part is built.
    ``build`` is the package's version of the shape: raised, every model that carries the part is rebuilt."""
    build: int
    params: Dict[str, Any]

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"build", "params"}:
            raise ValueError("a part shape requires exactly build and params")
        build = raw["build"]
        if isinstance(build, bool) or not isinstance(build, int) or build < 1:
            raise ValueError("a part shape's build must be a positive integer")
        if not isinstance(raw["params"], dict):
            raise ValueError("a part shape's params must be a mapping")
        return cls(build, dict(raw["params"]))


#: Region kinds the core knows. A channel is an inside capsule of the
#: receiving body that only chains of an accepted op may enter (spec
#: 2026-11-13-cross-person-collision-design.md, Part 4).
REGION_KINDS = ("channel",)
#: The declaration numbers ``attribute_params`` may scale.
REGION_SCALED_PARAMS = ("radius", "depth")
_REGION_KEYS = {"id", "kind", "bone", "offset", "axis", "depth", "radius", "cone_deg", "funnel", "accepts",
                "min_length", "compress_min", "exposed_only", "interaction_kinds", "from_rig", "templates",
                "applies_to", "attribute_params", "contact_free", "hide_under"}


@dataclass
class RegionSpec:
    """A region a body slot declares (``regions:`` next to its ``rigs:``).

    ``offset`` / ``axis`` are in the body frame the rig params use, relative
    to the base joint ``bone``; ``from_rig`` names a rig of the same slot whose
    build may report the opening instead. ``templates`` / ``applies_to`` follow
    the rig rules; ``attribute_params`` multiplies ``radius`` / ``depth`` by a
    slot attribute value (``{param: {attribute, values: {option: factor}}}``)."""
    id: str
    kind: str
    bone: str
    offset: List[float]
    axis: List[float]
    depth: float
    radius: float
    cone_deg: float
    funnel: float
    accepts_ops: List[str]
    min_length: float = 1.0
    compress_min: float = 1.0
    exposed_only: bool = True
    interaction_kinds: Optional[List[str]] = None
    from_rig: Optional[str] = None
    templates: Any = None
    applies_to: Dict[str, List[Any]] = field(default_factory=dict)
    attribute_params: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # The clothing slots that must be FREE before this channel may be the target of a contact clip (owner decision
    # 2026-11-25, ``app/core/contact_clothing.py``); empty = no requirement.
    contact_free: List[str] = field(default_factory=list)
    # Like ``RigSpec.hide_under``: the slots whose occupant removes the channel; empty = the slot's ``covered_by``.
    hide_under: List[str] = field(default_factory=list)

    @classmethod
    def parse(cls, raw, attributes, rig_ids, covered_by=None):
        """Validate one region; ``attributes`` are the slot's declared
        attributes, ``rig_ids`` the ids of the slot's rigs, ``covered_by`` the
        slot's covering clothing slots (``hide_under`` must be a subset).
        ValueError for anything malformed (the loader rejects the package,
        ruling R3)."""
        from app.core.rig_contract import BASE_JOINT_KEYS, norm_bone_name
        if not isinstance(raw, dict):
            raise ValueError("region must be a mapping")
        unknown = set(raw) - _REGION_KEYS
        if unknown:
            raise ValueError(f"unknown region keys: {', '.join(sorted(map(str, unknown)))}")
        if not isinstance(raw.get("id"), str) or not raw["id"].strip():
            raise ValueError("region.id must be a non-empty string")
        if raw.get("kind") not in REGION_KINDS:
            raise ValueError(f"region.kind must be one of {', '.join(REGION_KINDS)}")
        bone = raw.get("bone")
        if not isinstance(bone, str) or norm_bone_name(bone.strip()) not in BASE_JOINT_KEYS:
            raise ValueError("region.bone must name a base joint")
        vectors = {}
        for key in ("offset", "axis"):
            value = raw.get(key)
            if not isinstance(value, list) or len(value) != 3 or not all(_is_finite_number(v) for v in value):
                raise ValueError(f"region.{key} requires three finite numbers")
            vectors[key] = [float(v) for v in value]
        if not any(vectors["axis"]):
            raise ValueError("region.axis must not be zero")
        sizes = {}
        for key in ("depth", "radius", "funnel"):
            value = raw.get(key)
            if not _is_finite_number(value) or value <= 0:
                raise ValueError(f"region.{key} must be a finite number above zero")
            sizes[key] = float(value)
        cone = raw.get("cone_deg")
        if not _is_finite_number(cone) or not 0 < cone <= 60:
            raise ValueError("region.cone_deg must lie in (0, 60]")
        accepts = raw.get("accepts")
        ops = accepts.get("ops") if isinstance(accepts, dict) and set(accepts) == {"ops"} else None
        if not isinstance(ops, list) or not ops or any(not isinstance(op, str) or not op.strip() for op in ops):
            raise ValueError("region.accepts.ops must be a non-empty list of op names")
        min_length = raw.get("min_length", 1.0)
        if not _is_finite_number(min_length) or not .25 <= min_length <= 4:
            raise ValueError("region.min_length must lie in [0.25, 4]")
        compress_min = raw.get("compress_min", 1.0)
        if not _is_finite_number(compress_min) or not 0 < compress_min <= 1:
            raise ValueError("region.compress_min must lie in (0, 1]")
        exposed_only = raw.get("exposed_only", True)
        if not isinstance(exposed_only, bool):
            raise ValueError("region.exposed_only must be a boolean")
        kinds = raw.get("interaction_kinds")
        if kinds is not None and (not isinstance(kinds, list) or not kinds
                                  or any(not isinstance(k, str) or not k.strip() for k in kinds)):
            raise ValueError("region.interaction_kinds must be a non-empty list of strings")
        from_rig = raw.get("from_rig")
        if from_rig is not None and (not isinstance(from_rig, str) or from_rig.strip() not in set(rig_ids)):
            raise ValueError("region.from_rig must name a rig of the same slot")
        conditions, templates = _parse_applicability(raw, "region")
        mappings = raw.get("attribute_params", {})
        if not isinstance(mappings, dict):
            raise ValueError("region.attribute_params must be a mapping")
        attributes = attributes or {}
        for param, mapping in mappings.items():
            if param not in REGION_SCALED_PARAMS:
                raise ValueError("region.attribute_params may scale radius and depth only")
            if (not isinstance(mapping, dict) or set(mapping) != {"attribute", "values"}
                    or not isinstance(mapping["attribute"], str)
                    or not isinstance(attributes.get(mapping["attribute"]), dict)):
                raise ValueError("region.attribute_params requires a declared attribute")
            values = mapping["values"]
            options = attributes[mapping["attribute"]].get("options") or []
            if not isinstance(values, dict) or any(
                    key not in options or not _is_finite_number(value) or value <= 0
                    for key, value in values.items()):
                raise ValueError("region attribute values require declared options and finite positive numbers")
        return cls(
            id=raw["id"].strip(), kind=raw["kind"], bone=bone.strip(),
            offset=vectors["offset"], axis=vectors["axis"],
            depth=sizes["depth"], radius=sizes["radius"], cone_deg=float(cone), funnel=sizes["funnel"],
            accepts_ops=[op.strip() for op in ops],
            min_length=float(min_length), compress_min=float(compress_min), exposed_only=exposed_only,
            interaction_kinds=[k.strip() for k in kinds] if kinds is not None else None,
            from_rig=from_rig.strip() if from_rig is not None else None,
            templates=templates, applies_to=dict(conditions),
            attribute_params={param: {"attribute": mapping["attribute"],
                                      "values": {key: float(value) for key, value in mapping["values"].items()}}
                              for param, mapping in mappings.items()},
            contact_free=_parse_contact_free(raw, "region"),
            hide_under=_parse_hide_under(raw, "region", covered_by))


@dataclass
class BodySlotSpec:
    """A body slot declared by a species package (plan-body-slots.md).

    The core executes these declarations generically: visibility comes from
    ``equipped_pieces`` vs ``covered_by``; prompt fragments carry ``{attr}``
    placeholders resolved from the character's stored slot values. ``always``
    renders unconditionally, ``covered`` only while covered, ``exposed`` only
    while uncovered — covered/always flow into the general person description
    (decision F1), exposed is the explicit variant.
    """
    id: str
    package_id: str
    covered_by: List[str] = field(default_factory=list)   # clothing slots that cover it
    applies_to: Dict[str, List[str]] = field(default_factory=dict)  # profile field -> allowed values
    attributes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    prompt: Dict[str, str] = field(default_factory=dict)  # always | covered | exposed
    face: bool = False  # fragment also belongs into face/portrait prompts
    # Visible in a waist-up portrait (expression images): its fragments and
    # LoRAs join the face prompt there; every other non-face slot stays out.
    portrait: bool = False
    back: bool = False  # Include fragments in rear-view renders.
    # Part of the base body (app/core/base_body.py): its ``always`` fragment
    # describes the bald, unclothed figure every outfit is painted onto.
    base_body: bool = False
    # Appended to the base-body negative for every character the slot applies
    # to, whether or not the slot is flagged ``base_body`` — a pack keeps its
    # own anatomy out of the base views without the core naming it.
    base_body_negative: str = ""
    # Appended to the base-body DESCRIPTION for every character the slot
    # applies to, also independent of ``base_body``: an ``{attr}`` template
    # rendered with the character's slot values (dropped when one has no
    # value) — how a pack's body-shape attribute reaches the base render.
    base_body_prompt: str = ""
    rigs: List[RigSpec] = field(default_factory=list)
    # Regions of the slot (``RegionSpec``), applicable by the rig rules.
    regions: List[RegionSpec] = field(default_factory=list)
    mesh_part: Optional[MeshPartSpec] = None
    # rig id of ``mesh_part`` -> its shape; beside ``params``, not in it: what a model's fingerprint and the clients see
    # of a group stays the group's own.
    part_shapes: Dict[str, PartShape] = field(default_factory=dict)
    # Mesh-input (T-pose) text chosen by one attribute's value:
    # {"attribute": <name>, "values": {<option>: <fragment>},
    #  "back_values": {...} (optional, back views)}; empty = none.
    mesh_input_prompt: Dict[str, Any] = field(default_factory=dict)
    # Mesh-only item slot: the garment kind (e.g. "hair") whose own mesh this
    # body slot describes. The item is worn through ``equipped_mesh_pieces``,
    # never ``equipped_pieces``, so no 2D prompt or outfit signature sees it
    # (app/core/garment_hair.py). "" = none.
    mesh_item: str = ""


@dataclass
class Package:
    id: str
    dir: Path
    manifest: Dict[str, Any]
    skills: List[SkillEntry] = field(default_factory=list)
    llm_template_dir: Optional[Path] = None
    character_fragments: List[Dict[str, Any]] = field(default_factory=list)
    config_subsections: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    flags: List[FlagSpec] = field(default_factory=list)
    # Species content (plan-body-slots.md): scoped by `apply_to` (template
    # selector, same semantics as fragment apply_to; fallback = the package's
    # fragment selectors). A species defines the FULL slot topology:
    # body slots AND the clothing-slot list AND the UI silhouette.
    apply_to: Any = None
    silhouette: Dict[str, Any] = field(default_factory=dict)  # {"asset": relpath, "anchors": {slot: [x,y]}, ...}
    body_slots: List[BodySlotSpec] = field(default_factory=list)
    piece_slots: List[str] = field(default_factory=list)      # clothing-slot topology; empty = core default
    piece_slot_labels: Dict[str, str] = field(default_factory=dict)
    # Clothing slots visible in a waist-up portrait (piece_slots entries
    # declared `portrait: true`); their pieces are the outfit of an
    # expression image.
    portrait_piece_slots: List[str] = field(default_factory=list)
    capability_label: str = ""   # one UI toggle for ALL verbs of the package
    capability_description: str = ""  # human-facing UI text (LLM descriptions address the character)
    being: str = ""               # species prompt noun: person/animal/... (scene composition)  # optional UI labels per slot
    # What an undressed free-text wardrobe says in prompts in place of the
    # core's "no clothes" (scoped by `apply_to` like the other species content).
    undressed_prompt: str = ""
    # Mood / face expressions the package adds to the catalog while it is active: {"entries": {key: {set, label,
    # prompt, synonyms}}, "synonyms": {key of a shipped entry: [alias]}}; {} = none (app/core/expression_sets.py).
    expressions: Dict[str, Any] = field(default_factory=dict)
    # Package dependencies (F9): ids of other packages.
    # requires — must be PRESENT for this package to load at all, and ACTIVE
    #            on a character before this package's skills can be enabled.
    # conflicts — while the other package is active on a character, this
    #             package's skills cannot be enabled (checked both ways).
    requires: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)


_packages: Dict[str, Package] = {}

# Bumped on every change of the registry, so a consumer that caches a view
# derived from it (app/core/config_scope.py) knows when to rebuild.
_generation = 0


def generation() -> int:
    """A counter that changes whenever a package is (un)registered."""
    return _generation


def clear_registry() -> None:
    global _generation
    from app.core.hooks import unregister_owned_providers
    for package_id in _packages:
        unregister_owned_providers(package_id)
    _packages.clear()
    _generation += 1


def register_package(pkg: Package) -> None:
    global _generation
    from app.core.rig_contract import norm_bone_name
    owners = {}
    group_ids = {}
    for candidate in [p for p in packages() if p.id != pkg.id] + [pkg]:
        for slot in candidate.body_slots:
            for rig in slot.rigs:
                if rig.id in group_ids:
                    raise ValueError(f"duplicate rig group {rig.id}: {group_ids[rig.id]} and {candidate.id}")
                group_ids[rig.id] = candidate.id
                for chain in rig.chains:
                    for link in chain:
                        key = norm_bone_name(link["bone"])
                        if key in owners:
                            raise ValueError(f"duplicate extension bone {link['bone']}: packages {owners[key]} and {candidate.id}")
                        owners[key] = candidate.id
    _packages[pkg.id] = pkg
    _generation += 1


def unregister_package(package_id: str) -> None:
    global _generation
    from app.core.hooks import unregister_owned_providers
    unregister_owned_providers(package_id)
    _packages.pop(package_id, None)
    _generation += 1


def get_package(package_id: str) -> Optional[Package]:
    return _packages.get(package_id)


def packages() -> List[Package]:
    return [_packages[k] for k in sorted(_packages)]


def llm_template_dirs() -> List[Path]:
    return [p.llm_template_dir for p in packages() if p.llm_template_dir]


def character_fragments() -> List[Dict[str, Any]]:
    frags: List[Dict[str, Any]] = []
    for p in packages():
        frags.extend(p.character_fragments)
    return frags


def config_subsections() -> Dict[str, Dict[str, Any]]:
    subs: Dict[str, Dict[str, Any]] = {}
    for p in packages():
        subs.update(p.config_subsections)
    return subs


def flag_specs() -> List[FlagSpec]:
    specs: List[FlagSpec] = []
    for p in packages():
        specs.extend(p.flags)
    return specs


def default_enabled_skill_ids() -> List[str]:
    ids: List[str] = []
    for p in packages():
        for s in p.skills:
            if s.default_enabled:
                ids.append(s.skill_id)
    return ids


def default_skill_ids_for(template_name: str) -> List[str]:
    """The verbs whose package adds them to the skill list of the character template ``template_name``."""
    return [s.skill_id for p in packages() for s in p.skills if template_name in s.default_for]


def package_of_skill(skill_id: str) -> Optional[Package]:
    """The package that provides a skill id (None for built-ins)."""
    for p in packages():
        for s in p.skills:
            if s.skill_id == skill_id:
                return p
    return None


