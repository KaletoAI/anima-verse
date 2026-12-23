"""The drape's measured poses without Blender: the skin matrices of a body GLB in a pose of
``app/blender/scripts/garment_template_drape.py`` (``POSES`` / ``ARMS_DOWN`` / ``ARM_POSES``, ``set_pose``), for the garment
transfer, which clears a carried pose shape of the posed body (``garment_transfer_bundle.clear_poses``).

A pose is a list of steps (bone, world axis, degrees). A step turns the bone and everything below it about the bone's
head where the steps before it have put it. Blender's axes in glTF: X = X, Y = -Z, Z = Y.

The core does not import the scripts (they need ``bpy``), so the tables are written out again here;
``scripts/smoke_garment_pose.py`` holds them against the script's.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Tuple

import numpy as np

Step = Tuple[str, str, float]

POSES: Dict[str, List[Step]] = {
    "rest": [],
    "walk": [("LeftUpLeg", "X", -25), ("RightUpLeg", "X", 20), ("RightLeg", "X", 30), ("LeftLeg", "X", 10)],
    "walk_mirror": [("RightUpLeg", "X", -25), ("LeftUpLeg", "X", 20), ("LeftLeg", "X", 30), ("RightLeg", "X", 10)],
    "sit": [("LeftUpLeg", "X", -85), ("RightUpLeg", "X", -85), ("LeftLeg", "X", 90), ("RightLeg", "X", 90)],
    "kneel": [("LeftUpLeg", "X", -10), ("RightUpLeg", "X", -10), ("LeftLeg", "X", 100), ("RightLeg", "X", 100)],
}
#: Added to every pose that does not set the arms itself (``ARM_POSES``).
ARMS_DOWN: List[Step] = [("LeftArm", "Y", 30), ("RightArm", "Y", -30), ("LeftForeArm", "X", -20),
                         ("RightForeArm", "X", -20)]
ARM_POSES = ("rest",)
_AXIS = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 0.0, -1.0), "Z": (0.0, 1.0, 0.0)}


def _rotation(axis: str, deg: float) -> np.ndarray:
    x, y, z = _AXIS[axis]
    K = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    a = math.radians(deg)
    return np.eye(3) + math.sin(a) * K + (1.0 - math.cos(a)) * (K @ K)


def matrices(names: List[str], parents: List[str], heads: Mapping[str, np.ndarray], pose: str) -> np.ndarray:
    """The skin matrices (n, 4, 4) of the joints ``names`` in ``pose``, glTF axes. ``parents``: each joint's parent name
    ("" = a root); ``heads``: normalised joint name -> its head at rest. A step whose bone the body lacks is left out."""
    from app.core.rig_contract import norm_bone_name
    key = [norm_bone_name(n) for n in names]
    up = [norm_bone_name(p) if p else "" for p in parents]
    parent = {k: p for k, p in zip(key, up)}
    M = np.tile(np.eye(4), (len(names), 1, 1))
    for bone, axis, deg in [*POSES[pose], *([] if pose in ARM_POSES else ARMS_DOWN)]:
        b = norm_bone_name(bone)
        if b not in parent or b not in heads:
            continue
        at = M[key.index(b)] @ np.r_[np.asarray(heads[b], np.float64)[:3], 1.0]
        step = np.eye(4)
        step[:3, :3] = _rotation(axis, deg)
        step[:3, 3] = at[:3] - step[:3, :3] @ at[:3]
        for i, k in enumerate(key):
            seen = set()
            while k and k != b and k not in seen:
                seen.add(k)
                k = parent.get(k, "")
            if k == b:
                M[i] = step @ M[i]
    return M


def body_matrices(body_glb: bytes, skin: Mapping[str, Any], pose: str) -> np.ndarray:
    """``matrices`` for a body GLB; ``skin`` = its ``garment_transfer_bundle.body_skin``."""
    from app.core import glb_mesh
    heads = {k: m[:3, 3] for k, m in glb_mesh.joint_bind_matrices(body_glb).items()}
    return matrices(list(skin["names"]), list(skin["parents"]), heads, pose)


def blended(M: np.ndarray, joints: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Each vertex's matrix (n, 4, 4) under linear blend skinning."""
    return np.einsum("nk,nkij->nij", np.asarray(weights, np.float64), M[np.asarray(joints, np.int64)])


def apply(Mv: np.ndarray, V: np.ndarray) -> np.ndarray:
    return np.einsum("nij,nj->ni", Mv[:, :3, :3], V) + Mv[:, :3, 3]
