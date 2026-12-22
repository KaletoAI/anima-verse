"""Small motions of a library prop (Paket 6 stage 3): spin, sway, steam, blink.

The prop's sidecar holds ONE motion under ``prop_motion``; a placement (world prop
or room prop) may carry its own under ``motion``, ``{"kind": "none"}`` = it stands
still. :func:`payload` makes the block ``motion`` the client plays
(docs/schnittstellen-3d.md "Moving scenery"). Axes and points are those of the
placed prop before its yaw: x right, y up, z front, metres from the middle of its
footprint on the ground.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any, Dict, List, Optional

from app.core import sign_props

KEY = "prop_motion"
KINDS = ("spin", "sway", "steam", "blink")
AXES = ("x", "y", "z")
SWAY_AXES = ("x", "z")
PIVOTS = ("top", "bottom")
PATTERNS = ("blink", "double", "sequence")
AMOUNTS = ("light", "medium", "heavy")
PARTS_MAX = 8
RPM = (1.0, 300.0)
AMPLITUDE_DEG = (0.5, 30.0)
SWAY_PERIOD_S = (0.5, 20.0)
STEAM_SIZE_M = (0.1, 5.0)
STEAM_HEIGHT_M = (0.3, 15.0)
AT_M = (-50.0, 50.0)
BLINK_PERIOD_S = (0.4, 20.0)
ON_SHARE = (0.05, 0.95)
STEP_S = (0.2, 120.0)
STEAM_KEYS = ("size_m", "height_m", "amount", "color")
SWAY_KEYS = ("amplitude_deg", "period_s")
KEYS = {"spin": ("axis", "rpm", "reverse", "parts"),
        "sway": ("pivot", "axis", *SWAY_KEYS, "parts"),
        "steam": ("at", *STEAM_KEYS),
        "blink": ("pattern", "period_s", "on_share", "phase", "seconds", "parts")}
#: What the editors start a new one with.
DEFAULTS = {kind: {"kind": kind} for kind in KINDS}


def _num(raw: Dict[str, Any], key: str, limits, default: float) -> float:
    from app.core.motion_props import _number
    return _number(raw.get(key, default), limits, key)


def _parts(raw: Dict[str, Any]) -> List[str]:
    value = raw.get("parts")
    if value is None:
        return []
    if not isinstance(value, list) or not 1 <= len(value) <= PARTS_MAX or len(set(map(str, value))) != len(value) \
            or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"'parts' must be 1…{PARTS_MAX} different material names of the model")
    return list(value)


def check_steam(raw: Dict[str, Any]) -> Dict[str, Any]:
    """The keys an effect prop and a prop's steam share."""
    return {"size_m": _num(raw, "size_m", STEAM_SIZE_M, 0.5), "height_m": _num(raw, "height_m", STEAM_HEIGHT_M, 2.0),
            "amount": sign_props._one_of(raw, "amount", AMOUNTS, "medium"),
            "color": sign_props._colour(raw.get("color", "#cfd6da"), "color")}


def check_swing(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"amplitude_deg": _num(raw, "amplitude_deg", AMPLITUDE_DEG, 6.0),
            "period_s": _num(raw, "period_s", SWAY_PERIOD_S, 3.0)}


def check(raw: Any) -> Dict[str, Any]:
    """STRICT: the canonical motion, or ValueError naming the first unusable value."""
    from app.core.motion_props import _flag, _number, _only
    kind = raw.get("kind") if isinstance(raw, dict) else None
    if kind not in KINDS:
        raise ValueError("'kind' must be one of " + ", ".join(KINDS))
    _only(raw, ("kind", *KEYS[kind]), kind)
    out: Dict[str, Any] = {"kind": kind}
    if kind == "spin":
        out.update(axis=sign_props._one_of(raw, "axis", AXES, "y"), rpm=_num(raw, "rpm", RPM, 60.0),
                   reverse=_flag(raw, "reverse", False))
    elif kind == "sway":
        out.update(pivot=sign_props._one_of(raw, "pivot", PIVOTS, "top"),
                   axis=sign_props._one_of(raw, "axis", SWAY_AXES, "x"), **check_swing(raw))
    elif kind == "steam":
        out.update(check_steam(raw))
        if raw.get("at") is not None:
            if not isinstance(raw["at"], (list, tuple)) or len(raw["at"]) != 3:
                raise ValueError("'at' must be [x, y, z] in metres of the prop")
            out["at"] = [_number(v, AT_M, "at") for v in raw["at"]]
        return out
    else:
        pattern = out["pattern"] = sign_props._one_of(raw, "pattern", PATTERNS, "blink")
        foreign = [k for k in (("period_s", "on_share", "phase") if pattern == "sequence" else ("seconds",)) if k in raw]
        if foreign:
            raise ValueError(f"'{foreign[0]}' does not go with pattern {pattern}")
        if pattern == "sequence":
            seconds = raw.get("seconds")
            if not isinstance(raw.get("parts"), list) or len(raw["parts"]) < 2 or not isinstance(seconds, list) \
                    or len(seconds) != len(raw["parts"]):
                raise ValueError("pattern sequence needs 'parts' (2 or more) and as many 'seconds'")
            out["seconds"] = [_number(v, STEP_S, "seconds") for v in seconds]
        else:
            out.update(period_s=_num(raw, "period_s", BLINK_PERIOD_S, 2.0), on_share=_num(raw, "on_share", ON_SHARE, 0.5),
                       phase=_num(raw, "phase", (0.0, 1.0), 0.0))
    parts = _parts(raw)
    if parts:
        out["parts"] = parts
    return out


def materials(prop_id: str, variant: int = 0) -> List[Dict[str, Any]]:
    """``[{name, glows}]`` of the variant's model — what ``parts`` may name."""
    from app.core import glb_mesh, props
    path = props.model_path(prop_id, variant=variant)
    if not path or path.suffix.lower() != ".glb":
        return []
    gltf = glb_mesh._parse(path.read_bytes(), "Prop")["gltf"]
    used = {p.get("material") for mesh in gltf.get("meshes") or [] for p in mesh.get("primitives") or []}
    out: Dict[str, bool] = {}
    for i, mat in enumerate(gltf.get("materials") or []):
        if i in used and mat.get("name"):
            out[mat["name"]] = out.get(mat["name"], False) or any(mat.get("emissiveFactor") or [])
    return [{"name": name, "glows": glows} for name, glows in out.items()]


def check_for(prop_id: str, motion: Dict[str, Any]) -> None:
    """Can this prop make this (checked) motion? ValueError when it cannot."""
    from app.core import motion_props, props
    made = motion_props.of_prop(prop_id)
    if made:
        raise ValueError(f"{prop_id} is a {made[0]} and moves by its own spec — update_{made[0]} changes it")
    variants = props.active_variant_tiers(prop_id)
    if not variants:
        raise ValueError(f"{prop_id} has no model yet")
    if motion["kind"] == "steam":
        return
    for entry in variants:
        index = int(entry.get("variant") or 0)
        known = {m["name"]: m["glows"] for m in materials(prop_id, index)}
        for name in motion.get("parts") or []:
            if name not in known:
                raise ValueError(f"variant {index} of {prop_id} has no part {name!r} — its parts: "
                                 + (", ".join(known) or "none with a name"))
            if motion["kind"] == "blink" and not known[name]:
                raise ValueError(f"part {name!r} of {prop_id} does not glow — glowing parts: "
                                 + (", ".join(n for n, g in known.items() if g) or "none"))
        if motion["kind"] == "blink" and "sign" in props._variant_list(props.read_sidecar(prop_id, read_only=True))[index]:
            raise ValueError(f"{prop_id} is a neon sign — update_sign gives it a flicker")
        if motion["kind"] == "blink" and not any(known.values()) and not props.variant_light(prop_id, index):
            raise ValueError(f"variant {index} of {prop_id} has neither a glowing part nor a light — set_prop_light first")


def of_prop(prop_id: str) -> Optional[Dict[str, Any]]:
    from app.core import props
    value = props.read_sidecar(prop_id, read_only=True).get(KEY)
    return copy.deepcopy(value) if isinstance(value, dict) and value.get("kind") in KINDS else None


def clean_placement(raw: Any) -> Optional[Dict[str, Any]]:
    """A placement's own motion for storage: None = the prop's."""
    if raw is None:
        return None
    return {"kind": "none"} if raw == {"kind": "none"} else check(raw)


def payload(built: Optional[Dict[str, Any]], prop: Optional[Dict[str, Any]], own: Optional[Dict[str, Any]],
            placement_id: str, height_m: float) -> Optional[Dict[str, Any]]:
    """The payload block of one placement: a built prop's (screen, hologram,
    effect), else the placement's own motion, else the prop's; None = still."""
    motion = built or own or prop
    if not motion or motion["kind"] == "none":
        return None
    if motion["kind"] not in KINDS:
        return motion
    out = copy.deepcopy(motion)
    if out["kind"] == "steam":
        out.setdefault("at", [0.0, round(height_m, 3), 0.0])
    if out["kind"] != "blink":  # lamps blink together, fans and lanterns do not swing in step
        out["seed"] = int(hashlib.md5(placement_id.encode()).hexdigest()[:6], 16)
    return out


def describe(motion: Dict[str, Any]) -> str:
    """One short piece for the listings."""
    kind = motion["kind"]
    if kind == "none":
        return "stands still"
    parts = " (" + ", ".join(motion["parts"]) + ")" if motion.get("parts") else ""
    if kind == "spin":
        return f"spins {motion['rpm']:g} rpm about {motion['axis']}" + (" reversed" if motion["reverse"] else "") + parts
    if kind == "sway":
        return f"sways ±{motion['amplitude_deg']:g}° every {motion['period_s']:g} s from the {motion['pivot']}" + parts
    if kind == "steam":
        return f"steam {motion['amount']} {motion['size_m']:g} m wide {motion['height_m']:g} m high"
    if motion["pattern"] == "sequence":
        return "lights in turn " + ", ".join(f"{p} {s:g} s" for p, s in zip(motion["parts"], motion["seconds"]))
    return ("double blink" if motion["pattern"] == "double" else "blinks") + f" every {motion['period_s']:g} s" + parts
