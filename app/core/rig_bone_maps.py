"""Canonical foreign-rig bone mappings and family signatures (pure Python, no ``bpy``).

Single source of truth shared between:
- ``app/core/fbx_import.py`` (fast binary/ASCII FBX probing outside Blender)
- ``app/blender/scripts/fbx_clip.py`` (Blender retargeting onto the Mixamo rig)
"""
from __future__ import annotations

from typing import Callable, Dict, Tuple

_FINGER_SRC: Dict[str, str] = {
    "Thumb": "Thumb",
    "Index": "Index",
    "Middle": "Middle",
    "Ring": "Ring",
    "Pinky": "Pinky",
}

# Mixamo short bone name -> CMU intermediate name (mirrors ``cmu_clip.BONE_MAP``
# without importing ``bpy``).
CMU_CORE_BONE_MAP: Dict[str, str] = {
    "Hips": "root",
    "Spine": "lowerback", "Spine1": "upperback", "Spine2": "thorax",
    "Neck": "lowerneck", "Head": "upperneck",
    "LeftShoulder": "lclavicle", "LeftArm": "lhumerus",
    "LeftForeArm": "lradius", "LeftHand": "lhand",
    "RightShoulder": "rclavicle", "RightArm": "rhumerus",
    "RightForeArm": "rradius", "RightHand": "rhand",
    "LeftUpLeg": "lfemur", "LeftLeg": "ltibia",
    "LeftFoot": "lfoot", "LeftToeBase": "ltoes",
    "RightUpLeg": "rfemur", "RightLeg": "rtibia",
    "RightFoot": "rfoot", "RightToeBase": "rtoes",
}
for _side in ("Left", "Right"):
    for _finger in _FINGER_SRC.values():
        for _n in (1, 2, 3):
            _fname = f"{_side}Hand{_finger}{_n}"
            CMU_CORE_BONE_MAP[_fname] = _fname

_UNITY_END_SITES = frozenset(
    {"Left_ToesEnd", "Right_ToesEnd"}
    | {f"{side}_{src}DistalEnd" for side in ("Left", "Right") for src in _FINGER_SRC}
)


def _unity_humanoid() -> Dict[str, str]:
    m: Dict[str, str] = {
        "Hips": "root", "Spine": "lowerback", "Chest": "upperback", "UpperChest": "thorax",
        "Neck": "lowerneck", "Head": "upperneck",
        "Left_Shoulder": "lclavicle", "Left_UpperArm": "lhumerus",
        "Left_LowerArm": "lradius", "Left_Hand": "lhand",
        "Right_Shoulder": "rclavicle", "Right_UpperArm": "rhumerus",
        "Right_LowerArm": "rradius", "Right_Hand": "rhand",
        "Left_UpperLeg": "lfemur", "Left_LowerLeg": "ltibia",
        "Left_Foot": "lfoot", "Left_Toes": "ltoes",
        "Right_UpperLeg": "rfemur", "Right_LowerLeg": "rtibia",
        "Right_Foot": "rfoot", "Right_Toes": "rtoes",
        # end sites (direction targets only, never driven)
        "Left_ToesEnd": "ltoes_end", "Right_ToesEnd": "rtoes_end",
    }
    for side, s in (("Left", "Left"), ("Right", "Right")):
        for src, mix in _FINGER_SRC.items():
            for n, part in enumerate(("Proximal", "Intermediate", "Distal", "DistalEnd"), 1):
                m[f"{side}_{src}{part}"] = f"{s}Hand{mix}{n}"
    return m


def _mixamo_noprefix() -> Dict[str, str]:
    """Mixamo bone names without the ``mixamorig:`` prefix (MocapOnline / MotusMan)."""
    m = dict(CMU_CORE_BONE_MAP)
    for side in ("Left", "Right"):
        for mix in _FINGER_SRC.values():
            m[f"{side}Hand{mix}4"] = f"{side}Hand{mix}4"
    m["LeftToe_End"] = "ltoes_end"
    m["RightToe_End"] = "rtoes_end"
    return m


def _meshy_biped() -> Dict[str, str]:
    """Meshy AI rigged biped export — 22 mapped nodes, spine numbered downwards, no fingers."""
    return {
        "Hips": "root",
        "Spine02": "lowerback", "Spine01": "upperback", "Spine": "thorax",
        "neck": "lowerneck", "Head": "upperneck",
        "LeftShoulder": "lclavicle", "LeftArm": "lhumerus",
        "LeftForeArm": "lradius", "LeftHand": "lhand",
        "RightShoulder": "rclavicle", "RightArm": "rhumerus",
        "RightForeArm": "rradius", "RightHand": "rhand",
        "LeftUpLeg": "lfemur", "LeftLeg": "ltibia",
        "LeftFoot": "lfoot", "LeftToeBase": "ltoes",
        "RightUpLeg": "rfemur", "RightLeg": "rtibia",
        "RightFoot": "rfoot", "RightToeBase": "rtoes",
    }


def _autorig_pro() -> Dict[str, str]:
    """Auto-Rig Pro skeleton — 52 mapped nodes (``.x``/``.l``/``.r`` suffixes, 3 finger joints)."""
    m: Dict[str, str] = {
        "root.x": "root",
        "spine_01.x": "lowerback", "spine_02.x": "upperback",
        "spine_03.x": "thorax",
        "neck.x": "lowerneck", "head.x": "upperneck",
        "shoulder.l": "lclavicle", "arm_stretch.l": "lhumerus",
        "forearm_stretch.l": "lradius", "hand.l": "lhand",
        "shoulder.r": "rclavicle", "arm_stretch.r": "rhumerus",
        "forearm_stretch.r": "rradius", "hand.r": "rhand",
        "thigh_stretch.l": "lfemur", "leg_stretch.l": "ltibia",
        "foot.l": "lfoot", "toes_01.l": "ltoes",
        "thigh_stretch.r": "rfemur", "leg_stretch.r": "rtibia",
        "foot.r": "rfoot", "toes_01.r": "rtoes",
    }
    for side, s in (("l", "Left"), ("r", "Right")):
        for src, mix in _FINGER_SRC.items():
            for n in (1, 2, 3):
                m[f"c_{src.lower()}{n}.{side}"] = f"{s}Hand{mix}{n}"
    return m


def _soma() -> Dict[str, str]:
    """SOMA skeleton — Leg is thigh; non-thumb joint 2 is the knuckle."""
    m: Dict[str, str] = {
        "Hips": "root", "Spine1": "lowerback", "Spine2": "upperback",
        "Chest": "thorax", "Neck1": "lowerneck", "Head": "upperneck",
    }
    for side, short in (("Left", "l"), ("Right", "r")):
        for source, target in (
            ("Shoulder", "clavicle"), ("Arm", "humerus"),
            ("ForeArm", "radius"), ("Hand", "hand"),
            ("Leg", "femur"), ("Shin", "tibia"),
            ("Foot", "foot"), ("ToeBase", "toes"),
            ("ToeEnd", "toes_end"),
        ):
            m[side + source] = short + target
        for finger in _FINGER_SRC:
            parts = ("1", "2", "3", "End") if finger == "Thumb" else ("2", "3", "4", "End")
            for target, source in enumerate(parts, 1):
                m[f"{side}Hand{finger}{source}"] = f"{side}Hand{finger}{target}"
    return m


BONE_MAPS: Dict[str, Callable[[], Dict[str, str]]] = {
    "unity-humanoid": _unity_humanoid,
    "mixamo-noprefix": _mixamo_noprefix,
    "meshy-biped": _meshy_biped,
    "autorig-pro": _autorig_pro,
    "soma": _soma,
}

SIGNATURES: Dict[str, Tuple[str, ...]] = {
    "soma": ("Hips", "LeftShin", "LeftToeBase", "Neck2"),
    "unity-humanoid": ("Hips", "Left_UpperLeg", "Left_UpperArm", "Chest"),
    "mixamo-noprefix": ("Hips", "LeftUpLeg", "LeftForeArm", "Spine2"),
    "meshy-biped": ("Hips", "LeftUpLeg", "LeftForeArm", "Spine02"),
    "autorig-pro": ("root.x", "spine_01.x", "arm_stretch.l", "thigh_stretch.l"),
}

EXCLUDE_PREFIXES: Dict[str, Tuple[str, ...]] = {
    "mixamo-noprefix": ("mixamorig:",),
}

BONE_NAMES: Dict[str, Tuple[str, ...]] = {
    "soma": tuple(_soma()),
    "unity-humanoid": tuple(k for k in _unity_humanoid() if k not in _UNITY_END_SITES),
    "mixamo-noprefix": tuple(_mixamo_noprefix()),
    "meshy-biped": tuple(_meshy_biped()),
    "autorig-pro": tuple(_autorig_pro()),
}

FINGER_NAMES: Dict[str, Tuple[str, ...]] = {
    "soma": ("LeftHandIndex2", "RightHandIndex2"),
    "unity-humanoid": ("Left_IndexProximal", "Right_IndexProximal"),
    "mixamo-noprefix": ("LeftHandIndex1", "RightHandIndex1"),
    "meshy-biped": (),
    "autorig-pro": ("c_index1.l", "c_index1.r"),
}
