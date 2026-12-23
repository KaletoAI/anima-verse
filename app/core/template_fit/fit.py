"""Residual Cotangent-ARAP fit, kinematically consistent Inverse LBS, and 52-joint regression (Step 3 of Template-Fit).

Consumes ``X_init_fixed`` (50,122 vertices) and Kabsch ``R_pose`` from
``shape_init.fit_shape_init``, runs area-balanced normal-guided Cotangent-ARAP
non-rigid ICP onto the prepared target surface, unposes back to the canonical
Mixamo T-pose (clavicle alignment, orthonormal palm triad, proximal-to-distal
phalanx straightening, pure world-Z foot yaw, damped-SVD polar inverse LBS),
and evaluates the sparse linear 52-joint regressor.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Dict, List, Mapping, Tuple

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

from app.core import body_templates as bt
from app.core import fit_kernels
from app.core.template_fit.prepare import PreparedTarget
from app.core.template_fit.shape_init import SelfIntersections, ShapeInitResult, add_at, run_parallel_kernel


def rot_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-9 or nb < 1e-9:
        return np.eye(3, dtype=np.float64)
    ua = a / na
    ub = b / nb
    v = np.cross(ua, ub)
    c = float(np.clip(ua @ ub, -1.0, 1.0))
    if c < -0.999999:
        ax = np.cross(ua, np.array([1.0, 0.0, 0.0], dtype=np.float64))
        if float(np.linalg.norm(ax)) < 1e-6:
            ax = np.cross(ua, np.array([0.0, 1.0, 0.0], dtype=np.float64))
        ax /= float(np.linalg.norm(ax))
        return 2.0 * np.outer(ax, ax) - np.eye(3, dtype=np.float64)
    K = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + K + (K @ K) / (1.0 + c)


def axis_angle_rot(axis: np.ndarray, rad: float) -> np.ndarray:
    n = float(np.linalg.norm(axis))
    if n < 1e-9 or abs(rad) < 1e-12:
        return np.eye(3, dtype=np.float64)
    u = axis / n
    c, s = math.cos(rad), math.sin(rad)
    K = np.array([[0.0, -u[2], u[1]], [u[2], 0.0, -u[0]], [-u[1], u[0], 0.0]], dtype=np.float64)
    return c * np.eye(3, dtype=np.float64) + s * K + (1.0 - c) * np.outer(u, u)


def rot_angle_deg(R: np.ndarray) -> float:
    c = max(-1.0, min(1.0, (float(np.trace(R)) - 1.0) * 0.5))
    return math.degrees(math.acos(c))


def clamp_rot(R: np.ndarray, max_deg: float) -> np.ndarray:
    ang = rot_angle_deg(R)
    if ang <= max_deg or ang < 1e-6:
        return R
    axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64)
    if float(np.linalg.norm(axis)) < 1e-9:
        return R
    return axis_angle_rot(axis, math.radians(max_deg))


def make_palm_frame(u_long: np.ndarray, u_across: np.ndarray) -> np.ndarray:
    """Construct right-handed orthonormal 3x3 basis from palm longitudinal and transverse knuckle vectors."""
    x_ax = u_long / max(float(np.linalg.norm(u_long)), 1e-12)
    y_proj = u_across - x_ax * float(np.dot(x_ax, u_across))
    ny = float(np.linalg.norm(y_proj))
    if ny < 1e-9:
        return np.eye(3, dtype=np.float64)
    y_ax = y_proj / ny
    z_ax = np.cross(x_ax, y_ax)
    return np.column_stack([x_ax, y_ax, z_ax])


def z_yaw_rotation_from_xy(u_from_xy: np.ndarray, u_to_xy: np.ndarray, max_deg: float = 25.0) -> np.ndarray:
    """Pure rotation around vertical world-Z axis aligning 2D floor projection u_from_xy to u_to_xy."""
    n0 = float(np.linalg.norm(u_from_xy))
    n1 = float(np.linalg.norm(u_to_xy))
    if n0 < 1e-5 or n1 < 1e-5:
        return np.eye(3, dtype=np.float64)
    a = u_from_xy / n0
    b = u_to_xy / n1
    sin_z = float(a[0] * b[1] - a[1] * b[0])
    cos_z = float(np.clip(a[0] * b[0] + a[1] * b[1], -1.0, 1.0))
    lim = math.radians(max_deg)
    yaw = max(-lim, min(lim, math.atan2(sin_z, cos_z)))
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


#: A heel this far up (the sole's angle, degrees) is a foot on tiptoe; under it the sole counts as flat.
TIPTOE_MIN_DEG = 4.0
#: The sole of the flat template foot: height above the floor, and where along the foot (0 = toe tip, 1 = heel) the heel,
#: the ball and the toe pads touch it.
SOLE_BAND = 0.010
SOLE_HEEL, SOLE_BALL, SOLE_TOES = (0.78, 1.0), (0.26, 0.42), (0.0, 0.12)


def tiptoe_pitch(v_s: np.ndarray, x_posed: np.ndarray, foot_m: np.ndarray) -> Tuple[float, float]:
    """``(foot, toes)`` — how far (radians) the heel stands up over the ball and the ball over the toe pads in
    ``x_posed``, against the flat template ``v_s`` (z up, toes towards -Y); ``(0, 0)`` for a flat foot.

    A mesh made from a picture on tiptoe (or in heels) has its feet stretched: the T-pose stands on flat soles, or the
    figure walks on tiptoe and no shoe fits its foot."""
    foot = np.where(foot_m)[0]
    if len(foot) < 50:
        return 0.0, 0.0
    z, y = v_s[foot, 2], v_s[foot, 1]
    along = (y - y.min()) / max(float(np.ptp(y)), 1e-9)
    sole = z < z.min() + SOLE_BAND

    def rise(front: Tuple[float, float], back: Tuple[float, float]) -> float:
        a, b = (foot[sole & (along >= lo) & (along <= hi)] for lo, hi in (front, back))
        if len(a) < 3 or len(b) < 3:
            return 0.0
        out = []
        for pts in (x_posed, v_s):
            d = pts[b].mean(axis=0) - pts[a].mean(axis=0)
            out.append(math.atan2(float(d[2]), float(np.hypot(d[0], d[1]))))
        return out[0] - out[1]

    pitch = rise(SOLE_BALL, SOLE_HEEL)
    if pitch < math.radians(TIPTOE_MIN_DEG):
        return 0.0, 0.0
    return pitch, rise(SOLE_TOES, SOLE_BALL)


def pitch_rotation(forward_xy: np.ndarray, pitch: float) -> np.ndarray:
    """Rotation about the foot's level side axis that lifts what lies behind (``forward_xy`` points at the toes)."""
    f = np.asarray(forward_xy, dtype=np.float64)
    n = float(np.linalg.norm(f))
    if n < 1e-9 or pitch == 0.0:
        return np.eye(3, dtype=np.float64)
    # Rodrigues about (-f_y, f_x, 0): k x (-f) = +z, so a positive angle lifts the heel and lowers the toes
    k = np.array([-f[1] / n, f[0] / n, 0.0], dtype=np.float64)
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]], dtype=np.float64)
    return np.eye(3) + math.sin(pitch) * kx + (1.0 - math.cos(pitch)) * (kx @ kx)


def region_of(name: str) -> str:
    n = name.replace("mixamorig:", "")
    if n in ("Head", "HeadTop_End", "Neck", "Jaw"):
        return "head"
    if "Hand" in n:
        return "hands"
    if any(k in n for k in ("Foot", "Toe")):
        return "feet"
    if any(k in n for k in ("Leg", "UpLeg")):
        return "legs"
    if any(k in n for k in ("Arm", "Shoulder")):
        return "arms"
    return "torso"


def limb_masks(bone_names: List[str], w52: np.ndarray) -> Dict[str, np.ndarray]:
    """Template vertices per body part, limbs by side (``"left hand"`` …), by their strongest bone."""
    parts = (("Hand", "hand"), ("ForeArm", "forearm"), ("Shoulder", "upper arm"), ("Arm", "upper arm"),
             ("UpLeg", "thigh"), ("Leg", "shin"), ("Foot", "foot"), ("Toe", "foot"))

    def part_of(name: str) -> str:
        n = str(name).rsplit(":", 1)[-1]
        for side in ("Left", "Right"):
            if n.startswith(side):
                return next((f"{side.lower()} {part}" for key, part in parts if n[len(side):].startswith(key)), "torso")
        return "head" if n.startswith(("Head", "Neck", "Jaw")) else "torso"

    owner = np.array([part_of(n) for n in bone_names])[np.asarray(w52).argmax(axis=1)]
    return {str(part): owner == part for part in sorted(set(owner))}


def vnormals(P: np.ndarray, F: np.ndarray) -> np.ndarray:
    fn = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    n = np.zeros_like(P)
    for c in range(3):
        add_at(n, F[:, c], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def fnorm(P: np.ndarray, F: np.ndarray) -> np.ndarray:
    return np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])


def eval_joint_regressor(V: np.ndarray, R_J_idx: np.ndarray, R_J_w: np.ndarray) -> np.ndarray:
    return np.sum(R_J_w[:, :, None] * V[R_J_idx], axis=1)


def factor_spd(k_mat: sp.csc_matrix) -> Any:
    """``splu`` of a symmetric positive definite matrix: ordered on its own graph and without pivoting, so the
    factor stays sparse (the default column ordering is made for unsymmetric matrices)."""
    return splu(k_mat, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True})


def build_area_balanced_cotangent_graph(
    x0: np.ndarray,
    f_tris: np.ndarray,
    reg_stiff: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, sp.csc_matrix, sp.csc_matrix, sp.csr_matrix, np.ndarray]:
    n_v = len(x0)
    v0, v1, v2 = x0[f_tris[:, 0]], x0[f_tris[:, 1]], x0[f_tris[:, 2]]
    e0 = v2 - v1
    e1 = v0 - v2
    e2 = v1 - v0
    dbl_area = np.maximum(np.linalg.norm(np.cross(e2, -e1), axis=1), 1e-12)

    cot0 = np.clip(-np.sum(e1 * e2, axis=1) / dbl_area, 0.05, 4.0)
    cot1 = np.clip(-np.sum(e2 * e0, axis=1) / dbl_area, 0.05, 4.0)
    cot2 = np.clip(-np.sum(e0 * e1, axis=1) / dbl_area, 0.05, 4.0)

    v_area = np.zeros(n_v, dtype=np.float64)
    tri_a = 0.5 * dbl_area / 3.0
    for c in range(3):
        add_at(v_area, f_tris[:, c], tri_a)
    mean_v_area = float(np.median(v_area))
    inv_sqrt_area = np.clip(np.sqrt(mean_v_area / np.maximum(v_area, 1e-10)), 0.5, 4.5)

    rows = np.concatenate([f_tris[:, 1], f_tris[:, 2], f_tris[:, 0]])
    cols = np.concatenate([f_tris[:, 2], f_tris[:, 0], f_tris[:, 1]])
    cots = 0.5 * np.concatenate([cot0, cot1, cot2])

    u = np.minimum(rows, cols)
    v = np.maximum(rows, cols)
    w_coo = sp.coo_matrix((cots, (u, v)), shape=(n_v, n_v)).tocsr().tocoo()
    e_u = w_coo.row.astype(np.int32)
    e_v = w_coo.col.astype(np.int32)
    cot_uv = w_coo.data.astype(np.float64)

    area_bal = inv_sqrt_area[e_u] * inv_sqrt_area[e_v]
    stiff_mult = 0.5 * (reg_stiff[e_u] + reg_stiff[e_v])
    w_e = (0.70 * cot_uv + 0.35) * area_bal * stiff_mult

    off_r = np.concatenate([e_u, e_v])
    off_c = np.concatenate([e_v, e_u])
    off_w = np.concatenate([w_e, w_e])
    a_w = sp.coo_matrix((off_w, (off_r, off_c)), shape=(n_v, n_v)).tocsc()
    diag_w = np.asarray(a_w.sum(axis=1)).ravel()
    l_stiff = (sp.diags(diag_w) - a_w).tocsc()

    a_unw = sp.coo_matrix((np.ones(len(off_r)), (off_r, off_c)), shape=(n_v, n_v)).tocsr()
    deg_unw = np.maximum(np.asarray(a_unw.sum(axis=1)).ravel(), 1.0)
    l_norm = sp.diags(np.ones(n_v)) - sp.diags(1.0 / deg_unw) @ a_unw
    ltl = (l_norm.T @ l_norm).tocsc()

    return e_u, e_v, w_e, l_stiff, ltl, a_unw, deg_unw


def compute_normal_guided_arap_rhs(
    x_cur: np.ndarray,
    x0: np.ndarray,
    n0: np.ndarray,
    e_u: np.ndarray,
    e_v: np.ndarray,
    w_e: np.ndarray,
    n_tgt_smooth: np.ndarray,
    alpha_nrm: np.ndarray,
    s_min: np.ndarray,
    s_max: np.ndarray,
) -> np.ndarray:
    n_v = len(x0)
    d0 = x0[e_v] - x0[e_u]
    d1 = x_cur[e_v] - x_cur[e_u]
    wd0 = w_e[:, None] * d0

    cov_e = wd0[:, :, None] * d1[:, None, :]
    c_mat = np.zeros((n_v, 3, 3), dtype=np.float64)
    add_at(c_mat, e_u, cov_e)
    add_at(c_mat, e_v, cov_e)

    l2_e = w_e * np.sum(d0 * d0, axis=1)
    l2 = np.zeros(n_v, dtype=np.float64)
    add_at(l2, e_u, l2_e)
    add_at(l2, e_v, l2_e)

    nrm_w = (alpha_nrm * l2)[:, None, None]
    c_mat += nrm_w * (n0[:, :, None] * n_tgt_smooth[:, None, :]) + 1e-10 * np.eye(3)[None, :, :]

    u_s, _, vt_s = np.linalg.svd(c_mat)
    r_mat = np.einsum("vij,vjk->vik", vt_s.transpose(0, 2, 1), u_s.transpose(0, 2, 1))
    neg_det = np.linalg.det(r_mat) < 0.0
    if neg_det.any():
        vt_s[neg_det, -1, :] *= -1.0
        r_mat[neg_det] = np.einsum(
            "vij,vjk->vik",
            vt_s[neg_det].transpose(0, 2, 1),
            u_s[neg_det].transpose(0, 2, 1),
        )

    rd0_u = np.einsum("vij,vj->vi", r_mat[e_u], d0)
    rd0_v = np.einsum("vij,vj->vi", r_mat[e_v], d0)
    num = np.zeros(n_v, dtype=np.float64)
    add_at(num, e_u, w_e * np.sum(rd0_u * d1, axis=1))
    add_at(num, e_v, w_e * np.sum(rd0_v * d1, axis=1))
    s_raw = num / np.maximum(l2, 1e-12)
    s = np.clip(s_raw, s_min, s_max)

    rs = r_mat * s[:, None, None]
    d_tgt_uv = -0.5 * np.einsum("vij,vj->vi", rs[e_u] + rs[e_v], d0)
    wd_tgt = w_e[:, None] * d_tgt_uv
    rhs_arap = np.zeros((n_v, 3), dtype=np.float64)
    add_at(rhs_arap, e_u, wd_tgt)
    add_at(rhs_arap, e_v, -wd_tgt)
    return rhs_arap


def resolve_flips_and_self_intersections(
    v_in: np.ndarray,
    v_ref: np.ndarray,
    f_tris: np.ndarray,
    a_unw: sp.csr_matrix,
    deg_unw: np.ndarray,
    max_passes: int = 80,
    extremities: np.ndarray | None = None,
) -> np.ndarray:
    v_cur = v_in.copy()
    fn_ref = fnorm(v_ref, f_tris)
    fn_ref_n = np.maximum(np.linalg.norm(fn_ref, axis=1), 1e-18)

    crossing = SelfIntersections(f_tris)
    moved = None
    for _ in range(max_passes):
        fn_c = fnorm(v_cur, f_tris)
        cos_f = np.sum(fn_c * fn_ref, axis=1) / (np.maximum(np.linalg.norm(fn_c, axis=1), 1e-18) * fn_ref_n)
        flip_tri = cos_f <= 0.08

        si_tri = crossing.find(v_cur, moved) > 0

        bad_tri = flip_tri | si_tri
        if not bad_tri.any():
            break

        bad_v = np.zeros(len(v_cur), dtype=np.float64)
        bad_v[np.unique(f_tris[bad_tri].ravel())] = 1.0
        ring1 = np.clip((a_unw @ bad_v) > 0, 0.0, 1.0)
        ring2 = np.clip((a_unw @ ring1) > 0, 0.0, 1.0)
        alpha = 0.72 * bad_v + 0.42 * (ring1 - bad_v) + 0.18 * (ring2 - ring1)
        moved = alpha != 0.0

        avg_v = (a_unw @ v_cur) / deg_unw[:, None]
        v_cur = (1.0 - alpha[:, None]) * v_cur + alpha[:, None] * avg_v
    else:
        if extremities is not None:
            for _ in range(4):      # a round that frees some digits changes which ones the next has to move
                freed = untangle_digits(v_cur, v_ref, f_tris, a_unw, deg_unw, extremities)
                if freed is v_cur:
                    break
                v_cur = freed
    return v_cur


def untangle_digits(
    v_in: np.ndarray,
    v_ref: np.ndarray,
    f_tris: np.ndarray,
    a_unw: sp.csr_matrix,
    deg_unw: np.ndarray,
    extremities: np.ndarray,
) -> np.ndarray:
    """Separate fingers or toes that run through each other, which relaxing the surface cannot do (toes fitted to a
    mesh whose own toes are fused). On the hand or foot around the crossings the offset from ``v_ref`` is smoothed, so
    they lean towards the reference's own, crossing-free shape: only as far as needed, from a light to a strong
    smoothing until nothing crosses. The strength with the fewest crossings is returned; the rest of the surface
    stays as it is."""
    crossing = SelfIntersections(f_tris)
    tri_digit = extremities[f_tris].any(axis=1)

    def crossings(v: np.ndarray) -> np.ndarray:
        return (crossing.find(v) > 0) & tri_digit

    best, hit = v_in, crossings(v_in)
    fewest = int(hit.sum())
    if not fewest:
        return v_in
    region = np.zeros(len(v_in), dtype=np.float64)
    region[np.unique(f_tris[hit].ravel())] = 1.0
    for _ in range(12):
        region = np.maximum(region, ((a_unw @ region) > 0) & extremities)
    inner, rim = np.flatnonzero(region > 0), np.flatnonzero(region == 0)
    offset = v_in - v_ref
    rows = (sp.diags(deg_unw) - a_unw).tocsr()[inner]
    pull = -(rows[:, rim] @ offset[rim])
    for keep in (1.0, 0.3, 0.1, 0.03, 0.01, 0.003, 0.0):
        solver = factor_spd((rows[:, inner] + sp.diags(keep * deg_unw[inner])).tocsc())
        rhs = pull + (keep * deg_unw[inner])[:, None] * offset[inner]
        v_cur = v_in.copy()
        v_cur[inner] = v_ref[inner] + np.column_stack([solver.solve(rhs[:, k]) for k in range(3)])
        count = int(crossings(v_cur).sum())
        if count < fewest:
            best, fewest = v_cur, count
        if not count:
            break
    return best


def _build_mesh_cand_tris(query_pts: np.ndarray, p_mesh: np.ndarray, f_mesh: np.ndarray, k_cand: int) -> np.ndarray:
    centroids = np.ascontiguousarray(p_mesh[f_mesh].mean(axis=1), dtype=np.float64)
    _, tri_idx = fit_kernels.kdtree(centroids).query(np.ascontiguousarray(query_pts, dtype=np.float64), k=k_cand)
    if tri_idx.ndim == 1:
        tri_idx = tri_idx[:, None]
    return f_mesh[tri_idx]


def compute_finger_axis_deviations(
    j_rest: np.ndarray,
    parent_idx: np.ndarray,
    r0_world: np.ndarray,
    bone_names: List[str],
) -> Dict[str, Any]:
    """Compute rest-pose finger bone axis deviations in degrees vs canonical ``R0_world[:, :, 1]``."""
    per_joint: Dict[str, float] = {}
    for j, bname in enumerate(bone_names):
        short = bname.replace("mixamorig:", "")
        if "Hand" not in short or short in ("LeftHand", "RightHand"):
            continue
        children = np.where(parent_idx == j)[0]
        if len(children) != 1:
            continue
        vec = j_rest[int(children[0])] - j_rest[j]
        length = float(np.linalg.norm(vec))
        if length < 1e-4:
            continue
        y_ref = r0_world[j, :, 1] / max(float(np.linalg.norm(r0_world[j, :, 1])), 1e-12)
        ang_deg = math.degrees(math.acos(float(np.clip((vec @ y_ref) / length, -1.0, 1.0))))
        per_joint[short] = round(ang_deg, 2)

    if not per_joint:
        return {"mean_deg": 0.0, "max_deg": 0.0, "worst_joint": "", "per_joint_deg": {}}
    vals = list(per_joint.values())
    worst = max(per_joint, key=lambda k: per_joint[k])
    return {
        "mean_deg": round(float(np.mean(vals)), 2),
        "max_deg": round(float(np.max(vals)), 2),
        "worst_joint": worst,
        "per_joint_deg": per_joint,
    }


@dataclass(frozen=True)
class TemplateFrame:
    """A template scaled to the character's height with what the fit and the unposing read from it."""

    arrays: Mapping[str, np.ndarray]
    f_tris: np.ndarray
    w52: np.ndarray
    bone_names: List[str]
    parent_idx: np.ndarray
    r0_world: np.ndarray
    r_j_idx: np.ndarray
    r_j_w: np.ndarray
    s_h: float
    v_s: np.ndarray
    j_s_head: np.ndarray
    j_s_tail: np.ndarray
    b2i: Dict[str, int]
    descendants: Dict[int, List[int]]
    dom: np.ndarray                 # region per vertex (``region_of`` of its heaviest bone)
    n_tpl_rest: np.ndarray
    cleft_guard_m: np.ndarray       # armpit and groin folds
    extremities_m: np.ndarray       # hands and feet


def template_frame(tpl: bt.BodyTemplate, h_tgt: float) -> TemplateFrame:
    """``tpl`` scaled to ``h_tgt`` metres, centred and grounded, with its folds and regions marked."""
    tpl_arrays = bt.load_arrays(tpl)

    v0 = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    f_tris = np.ascontiguousarray(tpl_arrays["F"], dtype=np.int64)
    w52 = np.asarray(tpl_arrays["W52"], dtype=np.float64)
    bone_names = [str(x) for x in tpl_arrays["bone_names"]]
    parent_idx = np.asarray(tpl_arrays["parent_idx"], dtype=np.int32)
    j0_head = np.asarray(tpl_arrays["J0_head"], dtype=np.float64)
    j0_tail = np.asarray(tpl_arrays["J0_tail"], dtype=np.float64)

    lo0, hi0 = v0.min(axis=0), v0.max(axis=0)
    s_h = h_tgt / float(hi0[2] - lo0[2])
    tpl_origin = np.array([0.5 * (lo0[0] + hi0[0]), 0.5 * (lo0[1] + hi0[1]), lo0[2]], dtype=np.float64)
    v_s = (v0 - tpl_origin[None, :]) * s_h
    j_s_head = (j0_head - tpl_origin[None, :]) * s_h
    j_s_tail = (j0_tail - tpl_origin[None, :]) * s_h

    descendants: Dict[int, List[int]] = {j: [j] for j in range(len(bone_names))}
    for j in range(len(bone_names) - 1, -1, -1):
        p = int(parent_idx[j])
        if p >= 0:
            descendants[p].extend(descendants[j])

    b2i = {n: i for i, n in enumerate(bone_names)}
    dom = np.array([region_of(bone_names[j]) for j in w52.argmax(axis=1)])
    n_tpl_rest = vnormals(v_s, f_tris)
    z_sh_ref = 0.5 * (j_s_head[b2i["mixamorig:LeftArm"], 2] + j_s_head[b2i["mixamorig:RightArm"], 2])
    z_hip_ref = 0.5 * (j_s_head[b2i["mixamorig:LeftUpLeg"], 2] + j_s_head[b2i["mixamorig:RightUpLeg"], 2])

    axilla_cleft_m = (
        (np.abs(v_s[:, 0]) > 0.055 * h_tgt)
        & (np.abs(v_s[:, 0]) < 0.22 * h_tgt)
        & (v_s[:, 2] > z_sh_ref - 0.12 * h_tgt)
        & (v_s[:, 2] < z_sh_ref + 0.015 * h_tgt)
        & ((n_tpl_rest[:, 2] < -0.15) | (np.abs(n_tpl_rest[:, 0]) > 0.50))
        & (np.abs(n_tpl_rest[:, 1]) < 0.76)
    )
    groin_cleft_m = (
        (np.abs(v_s[:, 0]) < 0.052 * h_tgt)
        & (v_s[:, 2] > z_hip_ref - 0.10 * h_tgt)
        & (v_s[:, 2] < z_hip_ref + 0.01 * h_tgt)
        & ((n_tpl_rest[:, 2] < -0.22) | (np.abs(n_tpl_rest[:, 0]) > 0.48))
    )
    cleft_guard_m = axilla_cleft_m | groin_cleft_m

    return TemplateFrame(
        arrays=tpl_arrays, f_tris=f_tris, w52=w52, bone_names=bone_names, parent_idx=parent_idx,
        r0_world=np.asarray(tpl_arrays["R0_world"], dtype=np.float64),
        r_j_idx=np.asarray(tpl_arrays["R_J_idx"], dtype=np.int32),
        r_j_w=np.asarray(tpl_arrays["R_J_w"], dtype=np.float64),
        s_h=s_h, v_s=v_s, j_s_head=j_s_head, j_s_tail=j_s_tail, b2i=b2i, descendants=descendants, dom=dom,
        n_tpl_rest=n_tpl_rest, cleft_guard_m=cleft_guard_m, extremities_m=(dom == "hands") | (dom == "feet"),
    )


def unpose_to_rest(
    frame: TemplateFrame,
    x_posed: np.ndarray,
    r_pose: np.ndarray,
    last_ok: np.ndarray,
    e_u: np.ndarray,
    e_v: np.ndarray,
    a_unw: Any,
    deg_unw: np.ndarray,
) -> Dict[str, Any]:
    """Steps B and C: the posed surface back to the Mixamo T-pose, and the 52 joints on it.

    ``r_pose``: the Kabsch pose rotations (``shape_init.estimate_kabsch_pose``). ``last_ok``: the vertices the
    fit found on its target; a fold vertex that is not among them is faired. ``e_u`` .. ``deg_unw``: the surface's
    own graph (``build_area_balanced_cotangent_graph``)."""
    arrays, f_tris, w52, bone_names = frame.arrays, frame.f_tris, frame.w52, frame.bone_names
    parent_idx, r0_world, b2i, descendants = frame.parent_idx, frame.r0_world, frame.b2i, frame.descendants
    v_s, j_s_head, j_s_tail, cleft_guard_m = frame.v_s, frame.j_s_head, frame.j_s_tail, frame.cleft_guard_m
    n_v = len(v_s)

    # ---- Step B: Kinematically Consistent Inverse LBS to Rest T-Pose ----
    t_unpose0 = time.perf_counter()
    j_posed = eval_joint_regressor(x_posed, frame.r_j_idx, frame.r_j_w)
    r_unpose = r_pose.copy()

    # 1. Upright axial chain
    for fixed_b in (
        "mixamorig:Hips",
        "mixamorig:Spine",
        "mixamorig:Spine1",
        "mixamorig:Spine2",
        "mixamorig:Neck",
        "mixamorig:Head",
    ):
        r_unpose[b2i[fixed_b]] = np.eye(3, dtype=np.float64)

    # 2. Clavicle segment alignment without axial roll
    for side in ("Left", "Right"):
        i_sh = b2i[f"mixamorig:{side}Shoulder"]
        i_arm = b2i[f"mixamorig:{side}Arm"]
        v_tpl_clav = j_s_head[i_arm] - j_s_head[i_sh]
        v_pos_clav = j_posed[i_arm] - j_posed[i_sh]
        r_unpose[i_sh] = clamp_rot(rot_between(v_tpl_clav, v_pos_clav), 22.0)

    # 3. Major limb segments
    for p_name, c_name in (
        ("mixamorig:LeftArm", "mixamorig:LeftForeArm"),
        ("mixamorig:LeftForeArm", "mixamorig:LeftHand"),
        ("mixamorig:RightArm", "mixamorig:RightForeArm"),
        ("mixamorig:RightForeArm", "mixamorig:RightHand"),
        ("mixamorig:LeftUpLeg", "mixamorig:LeftLeg"),
        ("mixamorig:LeftLeg", "mixamorig:LeftFoot"),
        ("mixamorig:RightUpLeg", "mixamorig:RightLeg"),
        ("mixamorig:RightLeg", "mixamorig:RightFoot"),
    ):
        pi, ci = b2i[p_name], b2i[c_name]
        dr_seg = clamp_rot(
            rot_between(r_unpose[pi] @ (j_s_head[ci] - j_s_head[pi]), j_posed[ci] - j_posed[pi]),
            35.0,
        )
        r_unpose[pi] = dr_seg @ r_unpose[pi]

    # 4. Palm orthonormal triad + inside-out finger phalanx straightening
    for side in ("Left", "Right"):
        i_hand = b2i[f"mixamorig:{side}Hand"]
        i_mid1 = b2i[f"mixamorig:{side}HandMiddle1"]
        i_idx1 = b2i[f"mixamorig:{side}HandIndex1"]
        i_pnk1 = b2i[f"mixamorig:{side}HandPinky1"]

        f_palm_tpl = make_palm_frame(j_s_head[i_mid1] - j_s_head[i_hand], j_s_head[i_pnk1] - j_s_head[i_idx1])
        f_palm_pos = make_palm_frame(j_posed[i_mid1] - j_posed[i_hand], j_posed[i_pnk1] - j_posed[i_idx1])
        r_palm = f_palm_pos @ f_palm_tpl.T
        dr_palm = clamp_rot(r_palm @ r_unpose[i_hand].T, 75.0)
        for ch in descendants[i_hand]:
            r_unpose[ch] = dr_palm @ r_unpose[ch]

        for digit in ("Index", "Middle", "Ring", "Pinky", "Thumb"):
            j1 = b2i[f"mixamorig:{side}Hand{digit}1"]
            j2 = b2i[f"mixamorig:{side}Hand{digit}2"]
            j3 = b2i[f"mixamorig:{side}Hand{digit}3"]

            dr_p1 = clamp_rot(
                rot_between(r_unpose[j1] @ (j_s_head[j2] - j_s_head[j1]), j_posed[j2] - j_posed[j1]),
                70.0,
            )
            r_unpose[j1] = dr_p1 @ r_unpose[j1]
            r_unpose[j2] = dr_p1 @ r_unpose[j2]
            r_unpose[j3] = dr_p1 @ r_unpose[j3]

            dr_p2 = clamp_rot(
                rot_between(r_unpose[j2] @ (j_s_head[j3] - j_s_head[j2]), j_posed[j3] - j_posed[j2]),
                70.0,
            )
            r_unpose[j2] = dr_p2 @ r_unpose[j2]
            r_unpose[j3] = dr_p2 @ r_unpose[j3]

            tip_mask = w52[:, j3] > 0.65
            if int(tip_mask.sum()) >= 6:
                w_tip = w52[tip_mask, j3]
                w_tip = w_tip / w_tip.sum()
                tip_tpl = w_tip @ v_s[tip_mask]
                tip_pos = w_tip @ x_posed[tip_mask]
                dr_p3 = clamp_rot(
                    rot_between(r_unpose[j3] @ (tip_tpl - j_s_head[j3]), tip_pos - j_posed[j3]),
                    70.0,
                )
                r_unpose[j3] = dr_p3 @ r_unpose[j3]

    # 5. Feet & ToeBase: world-Z yaw unposing so soles stay flat on z = 0; a foot on tiptoe is set down as well
    tiptoe: Dict[str, float] = {}
    for side in ("Left", "Right"):
        i_foot = b2i[f"mixamorig:{side}Foot"]
        i_toe = b2i[f"mixamorig:{side}ToeBase"]
        rz_foot = z_yaw_rotation_from_xy(
            (j_s_head[i_toe] - j_s_head[i_foot])[:2],
            (j_posed[i_toe] - j_posed[i_foot])[:2],
            max_deg=25.0,
        )
        foot_side = np.isin(w52.argmax(axis=1), [i_foot, i_toe])
        pitch, toes = tiptoe_pitch(v_s, x_posed, foot_side)
        ahead = (j_posed[i_toe] - j_posed[i_foot])[:2]
        r_unpose[i_foot] = pitch_rotation(ahead, pitch) @ rz_foot
        r_unpose[i_toe] = pitch_rotation(ahead, toes) @ rz_foot
        if pitch:
            tiptoe[side.lower()] = round(math.degrees(pitch), 1)

    # 6. Damped-SVD polar inverse LBS around weighted joint pivots
    j_unp = np.zeros_like(j_posed)
    for j in range(len(bone_names)):
        p = int(parent_idx[j])
        if p < 0:
            j_unp[j] = j_posed[j]
        else:
            j_unp[j] = j_unp[p] + r_unpose[p].T @ (j_posed[j] - j_posed[p])

    t_v = j_posed - np.einsum("jkl,jl->jk", r_unpose, j_unp)
    a_a = np.einsum("vj,jkl->vkl", w52, r_unpose)
    b_a = w52 @ t_v
    p_v = w52 @ j_unp
    q_v = np.einsum("vij,vj->vi", a_a, p_v) + b_a
    u_s, s_s, vt_s = np.linalg.svd(a_a)
    dets = np.linalg.det(a_a)
    n_sing = int((np.abs(dets) < 0.15).sum())
    s_inv = np.maximum(s_s, 0.35) ** (-0.45)
    x_rest_raw = p_v + np.einsum(
        "vij,vj,vjk,vk->vi",
        vt_s.transpose(0, 2, 1),
        s_inv,
        u_s.transpose(0, 2, 1),
        x_posed - q_v,
    )

    occl_cleft = cleft_guard_m & (~last_ok)
    if occl_cleft.any():
        n_s = vnormals(v_s, f_tris)
        _, _, w_e_r, l_stiff_r, _, _, _ = build_area_balanced_cotangent_graph(v_s, f_tris, np.ones(n_v))
        occl_f = occl_cleft.astype(np.float64)
        soft_ring = np.clip(a_unw @ occl_f, 0.0, 1.0) * (1.0 - occl_f)
        pin_w = np.where(occl_cleft, 0.15, np.where(soft_ring > 0, 8.0, 120.0))
        n_xr = vnormals(x_rest_raw, f_tris)
        rhs_r = compute_normal_guided_arap_rhs(
            x_rest_raw, v_s, n_s, e_u, e_v, w_e_r, n_xr, np.zeros(n_v), np.full(n_v, 0.70), np.full(n_v, 1.35)
        )
        k_fair = (1.5 * l_stiff_r + sp.diags(pin_w)).tocsc()
        lu_f = factor_spd(k_fair)
        rhs_f = 1.5 * rhs_r + pin_w[:, None] * x_rest_raw
        x_rest_faired = np.column_stack([lu_f.solve(rhs_f[:, k]) for k in range(3)])
    else:
        x_rest_faired = x_rest_raw

    x_rest = resolve_flips_and_self_intersections(x_rest_faired, v_s, f_tris, a_unw, deg_unw, max_passes=60, extremities=frame.extremities_m)
    lo_r, hi_r = x_rest.min(axis=0), x_rest.max(axis=0)
    rest_shift = np.array([-0.5 * (lo_r[0] + hi_r[0]), -0.5 * (lo_r[1] + hi_r[1]), -lo_r[2]], dtype=np.float64)
    x_rest = np.ascontiguousarray(x_rest + rest_shift[None, :], dtype=np.float64)
    grow = 1.0
    if tiptoe:
        # Set down from tiptoe the body lost height; the T-pose stands at the target's height exactly.
        grow = float(np.ptp(x_posed[:, 2])) / max(float(np.ptp(x_rest[:, 2])), 1e-9)
        x_rest *= grow
        rest_shift = rest_shift * grow
    time_unpose_s = round(time.perf_counter() - t_unpose0, 3)

    # ---- Step C: Fixed Linear 52-Joint Regressor on X_rest ----
    # The delivered skeleton uses the OUTPUT regressor when the template carries one (b1g.2+): it places
    # Hips, UpLegs, Spine1/2, Neck, Head and Shoulders where the mesh-mia skeletons put them, which the
    # clips, the extension-bone anchors and the garment builder are measured against. The fit itself
    # (pose estimate, unposing pivots, region masks) keeps the original regressor and J0.
    t_reg0 = time.perf_counter()
    if "R_Jout_idx" in arrays and "R_Jout_w" in arrays:
        j_rest = eval_joint_regressor(
            x_rest,
            np.asarray(arrays["R_Jout_idx"], dtype=np.int32),
            np.asarray(arrays["R_Jout_w"], dtype=np.float64),
        )
    else:
        j_rest = eval_joint_regressor(x_rest, frame.r_j_idx, frame.r_j_w)
    len0_s = np.linalg.norm(j_s_tail - j_s_head, axis=1)
    j_rest_tail = np.zeros_like(j_rest)
    for j in range(len(bone_names)):
        children = np.where(parent_idx == j)[0]
        if (
            len(children) == 1
            and "Hips" not in bone_names[j]
            and "Spine2" not in bone_names[j]
            and not bone_names[j].endswith("Hand")
        ):
            l_j = max(float(np.linalg.norm(j_rest[int(children[0])] - j_rest[j])), 0.005)
        else:
            l_j = float(len0_s[j])
        y_axis_0 = r0_world[j, :, 1] / max(float(np.linalg.norm(r0_world[j, :, 1])), 1e-12)
        j_rest_tail[j] = j_rest[j] + y_axis_0 * l_j
    time_reg_s = round(time.perf_counter() - t_reg0, 4)
    return {
        "x_rest": x_rest, "j_posed": j_posed, "j_rest": j_rest, "j_rest_tail": j_rest_tail, "r_unpose": r_unpose,
        "rest_shift": rest_shift, "n_sing": n_sing, "time_unpose_s": time_unpose_s, "time_reg_s": time_reg_s,
        "tiptoe_deg": tiptoe,
        "rest_growth": grow,
    }


def run_arap_and_unpose(
    tpl: bt.BodyTemplate,
    target: PreparedTarget,
    init: ShapeInitResult,
) -> Dict[str, Any]:
    """Run Cotangent-ARAP ICP, inverse LBS unposing, 52-joint regression, and fit evaluation."""
    t_wall0 = time.perf_counter()
    sv = np.ascontiguousarray(target.SV, dtype=np.float64)
    sn = np.ascontiguousarray(target.SN, dtype=np.float64)
    p_tgt = np.ascontiguousarray(target.P_tgt, dtype=np.float64)
    f_tgt = np.ascontiguousarray(target.F_tgt, dtype=np.int64)
    p_vn = np.ascontiguousarray(target.P_vn, dtype=np.float64)
    h_tgt = float(target.target_height_m)

    frame = template_frame(tpl, h_tgt)
    f_tris, w52, bone_names, parent_idx = frame.f_tris, frame.w52, frame.bone_names, frame.parent_idx
    r0_world, s_h, v_s, dom = frame.r0_world, frame.s_h, frame.v_s, frame.dom
    n_tpl_rest, cleft_guard_m = frame.n_tpl_rest, frame.cleft_guard_m

    x_init = np.ascontiguousarray(init.X_init_fixed, dtype=np.float64)
    if x_init.shape != v_s.shape:
        raise ValueError(f"X_init_fixed shape {x_init.shape} does not match template {v_s.shape}")

    x_cur = x_init.copy()
    n_init = vnormals(x_init, f_tris)

    # ---- Step A: Area-Balanced Cotangent + Normal-Guided ARAP Non-Rigid Fit ----
    t_arap0 = time.perf_counter()
    n_v = len(v_s)

    finger_cols = [j for j, bn in enumerate(bone_names) if "Hand" in bn and not bn.endswith("Hand")]
    toe_cols = [j for j, bn in enumerate(bone_names) if "Toe" in bn]
    w_fingers = w52[:, finger_cols].sum(axis=1)
    w_toes = w52[:, toe_cols].sum(axis=1)
    hand_m = dom == "hands"
    finger_m = w_fingers > 0.25
    foot_m = dom == "feet"
    toe_m = w_toes > 0.18
    digit_m = finger_m | toe_m
    head_m = dom == "head"
    ear_m = head_m & (np.abs(v_s[:, 0]) > 0.044 * h_tgt) & (v_s[:, 2] > 0.85 * h_tgt) & (v_s[:, 2] < 0.955 * h_tgt)
    face_m = head_m & (n_tpl_rest[:, 1] < -0.20) & (v_s[:, 2] > 0.85 * h_tgt) & (~ear_m)

    reg_stiff = np.ones(n_v, dtype=np.float64)
    reg_stiff[head_m] = 2.10
    reg_stiff[face_m] = 1.90
    reg_stiff[ear_m] = 4.20
    reg_stiff[cleft_guard_m] = 3.20
    reg_stiff[hand_m] = 5.50
    reg_stiff[foot_m] = 4.00
    reg_stiff[finger_m] = 11.00
    reg_stiff[toe_m] = 18.00

    s_min = np.full(n_v, 0.68, dtype=np.float64)
    s_max = np.full(n_v, 1.38, dtype=np.float64)
    s_min[head_m] = 0.82
    s_max[head_m] = 1.22
    s_min[hand_m | foot_m] = 0.80
    s_max[hand_m | foot_m] = 1.22

    e_u, e_v, w_e, l_stiff, ltl, a_unw, deg_unw = build_area_balanced_cotangent_graph(x_init, f_tris, reg_stiff)
    tgt_tri_cent = np.ascontiguousarray(p_tgt[f_tgt].mean(axis=1), dtype=np.float64)
    tree_tgt_c = fit_kernels.kdtree(tgt_tri_cent)

    schedule = (
        (18.0, 4.0, 0.075, 2, 0.25, 0.14, 0.8),
        (7.5,  2.2, 0.055, 3, 0.30, 0.20, 1.6),
        (3.2,  1.0, 0.038, 3, 0.35, 0.22, 2.5),
        (1.6,  0.5, 0.025, 3, 0.42, 0.14, 3.2),
        (0.95, 0.3, 0.018, 3, 0.48, 0.06, 3.8),
    )

    last_ok = np.ones(n_v, dtype=bool)
    for lam, lam_bi, max_d_b, iters, min_dot, p2p_a, nrm_str in schedule:
        for _ in range(iters):
            n_cur = vnormals(x_cur, f_tris)
            _, cand_ti = tree_tgt_c.query(np.ascontiguousarray(x_cur, dtype=np.float64), k=16)
            q, n_tgt, d = run_parallel_kernel(
                "closest_point_and_normal",
                np.ascontiguousarray(x_cur, dtype=np.float64),
                p_tgt,
                p_vn,
                f_tgt,
                cand_ti.astype(np.int32),
            )
            signed_d = np.sum((x_cur - q) * n_tgt, axis=1)
            ndot = np.sum(n_cur * n_tgt, axis=1)

            max_d_v = np.full(n_v, max_d_b, dtype=np.float64)
            max_d_v[hand_m | foot_m] = min(max_d_b, 0.022)
            max_d_v[digit_m] = min(max_d_b, 0.015)
            max_d_v[ear_m] = min(max_d_b, 0.016)

            min_dot_v = np.full(n_v, min_dot, dtype=np.float64)
            min_dot_v[hand_m | foot_m] = max(min_dot, 0.56)
            min_dot_v[digit_m] = max(min_dot, 0.66)
            min_dot_v[face_m] = max(min_dot, 0.42)
            min_dot_v[ear_m] = max(min_dot, 0.52)

            ok = (d < max_d_v) & (ndot > min_dot_v) & (signed_d > -0.022)
            cleft_vis = (d < 0.011) & (ndot > 0.78) & (signed_d > -0.003)
            ok = np.where(cleft_guard_m, ok & cleft_vis, ok)
            protruding_out = (~finger_m) & (~ear_m) & (signed_d > 0.0015) & (d < 0.065) & (ndot > 0.15)
            ok = ok | protruding_out
            last_ok = ok

            c_tan = x_cur - n_tgt * signed_d[:, None]
            p2p_v = np.where(protruding_out & (~toe_m), np.maximum(p2p_a, 0.45), p2p_a)
            tgt_pts = (1.0 - p2p_v[:, None]) * c_tan + p2p_v[:, None] * q

            wgt = np.where(ok, np.clip(0.35 + 0.65 * ndot, 0.30, 1.0), 0.0)
            wgt = np.where(protruding_out & (~toe_m), np.maximum(wgt, 1.60), wgt)
            wgt = np.where(protruding_out & toe_m, np.maximum(wgt, 0.85), wgt)
            wgt = np.where(face_m & ok, wgt * 1.25, wgt)
            wgt = np.where(digit_m & ok, wgt * 0.60, wgt)

            n_for_arap = np.where(ok[:, None], n_tgt, n_cur)
            n_sm = 0.60 * n_for_arap + 0.40 * ((a_unw @ n_for_arap) / deg_unw[:, None])
            n_sm /= np.maximum(np.linalg.norm(n_sm, axis=1, keepdims=True), 1e-12)

            alpha_nrm = np.where(ok, 0.35 * nrm_str, 0.0)
            alpha_nrm = np.where(face_m & ok, 1.05 * nrm_str, alpha_nrm)
            alpha_nrm = np.where(head_m & (~ear_m) & ok, np.maximum(alpha_nrm, 0.70 * nrm_str), alpha_nrm)

            rhs_arap = compute_normal_guided_arap_rhs(
                x_cur, x_init, n_init, e_u, e_v, w_e, n_sm, alpha_nrm, s_min, s_max
            )

            wr = np.zeros(n_v, dtype=np.float64)
            rev = x_cur.copy()
            if lam >= 1.5:
                rtree = fit_kernels.kdtree(np.ascontiguousarray(x_cur, dtype=np.float64))
                sv_step = sv[::3]
                sn_step = sn[::3]
                dr, ri = rtree.query(sv_step)
                ndotr = np.sum(n_cur[ri] * sn_step, axis=1)
                allow_rev = (~cleft_guard_m) & (~hand_m) & (~foot_m) & (~ear_m)
                okr = (dr < max_d_b * 0.85) & (ndotr > 0.58) & allow_rev[ri]
                acc = np.zeros_like(x_cur)
                cnt = np.zeros(n_v, dtype=np.float64)
                add_at(acc, ri[okr], sv_step[okr])
                cnt += np.bincount(ri[okr], minlength=n_v)
                acc_sm = 0.5 * acc + 0.5 * ((a_unw @ acc) / deg_unw[:, None])
                cnt_sm = 0.5 * cnt + 0.5 * ((a_unw @ cnt) / deg_unw)
                has = (cnt_sm > 0.5) & allow_rev
                dv = np.zeros_like(x_cur)
                dv[has] = (acc_sm[has] / cnt_sm[has, None]) - x_cur[has]
                dn = np.linalg.norm(dv[has], axis=1, keepdims=True)
                dv[has] *= np.minimum(1.0, 0.006 / np.maximum(dn, 1e-9))
                rev[has] = x_cur[has] + dv[has]
                wr = np.where(has, 0.20, 0.0)

            x_prev = x_cur.copy()
            d_tot = sp.diags(wgt + wr + 1e-8)
            k_mat = (lam * l_stiff + lam_bi * ltl + d_tot).tocsc()
            rhs = lam * rhs_arap + lam_bi * (ltl @ x_prev) + (wgt[:, None] * tgt_pts) + (wr[:, None] * rev)
            lu = factor_spd(k_mat)
            x_cur = np.column_stack([lu.solve(rhs[:, k]) for k in range(3)])

    x_posed = resolve_flips_and_self_intersections(x_cur, x_init, f_tris, a_unw, deg_unw, max_passes=45)
    time_arap_s = round(time.perf_counter() - t_arap0, 3)

    # ---- Steps B + C: inverse LBS to the rest T-pose, then the joints on it ----
    rest = unpose_to_rest(frame, x_posed, init.R_pose, last_ok, e_u, e_v, a_unw, deg_unw)
    x_rest, j_rest, j_rest_tail, j_posed = rest["x_rest"], rest["j_rest"], rest["j_rest_tail"], rest["j_posed"]
    r_unpose, rest_shift, n_sing = rest["r_unpose"], rest["rest_shift"], rest["n_sing"]
    time_unpose_s, time_reg_s = rest["time_unpose_s"], rest["time_reg_s"]

    # ---- Step D: Fit Quality & Gate Metrics ----
    t_eval0 = time.perf_counter()
    k_cand = 32
    cand_tgt_tris = _build_mesh_cand_tris(x_posed, p_tgt, f_tgt, k_cand)
    d_fit_to_tgt = fit_kernels.band_distance(x_posed, p_tgt, cand_tgt_tris)

    # 150k uniform area-weighted target samples (seed 3) matching B1g cmp2 evaluation
    fa_c = target.F_area
    rng3 = np.random.default_rng(3)
    n_s2 = 150_000
    pick2 = rng3.choice(len(f_tgt), size=n_s2, replace=True, p=fa_c / fa_c.sum())
    r1_2 = np.sqrt(rng3.random(n_s2))
    r2_2 = rng3.random(n_s2)
    b0_2 = 1.0 - r1_2
    b1_2 = r1_2 * (1.0 - r2_2)
    b2_2 = r1_2 * r2_2
    tri_p2 = p_tgt[f_tgt[pick2]]
    pts_cmp2 = np.ascontiguousarray(
        b0_2[:, None] * tri_p2[:, 0] + b1_2[:, None] * tri_p2[:, 1] + b2_2[:, None] * tri_p2[:, 2],
        dtype=np.float64,
    )
    cand_tpl_cmp2 = _build_mesh_cand_tris(pts_cmp2, x_posed, f_tris, k_cand)
    d_tgt_to_fit = fit_kernels.band_distance(pts_cmp2, x_posed, cand_tpl_cmp2)

    rng0 = np.random.default_rng(0)
    sub_idx = rng0.choice(len(sv), min(150_000, len(sv)), replace=False)
    sv_sub = np.ascontiguousarray(sv[sub_idx], dtype=np.float64)
    sn_sub = sn[sub_idx]
    cand_tpl_sv = _build_mesh_cand_tris(sv_sub, x_posed, f_tris, k_cand)
    d_sv_to_fit = fit_kernels.band_distance(sv_sub, x_posed, cand_tpl_sv)

    n_posed_v = vnormals(x_posed, f_tris)
    _, ti_nrm = fit_kernels.kdtree(np.ascontiguousarray(x_posed[f_tris].mean(axis=1))).query(sv_sub, k=24)
    _, nf_smooth, dd_nrm = run_parallel_kernel(
        "closest_point_and_normal",
        sv_sub,
        x_posed,
        n_posed_v,
        f_tris,
        ti_nrm.astype(np.int32),
    )
    ang_smooth_deg = np.degrees(np.arccos(np.clip(np.sum(sn_sub * nf_smooth, axis=1), -1.0, 1.0)))

    face_s = (
        (sn_sub[:, 1] < -0.3)
        & (sv_sub[:, 2] > h_tgt - 0.135 * h_tgt)
        & (sv_sub[:, 2] < h_tgt - 0.025 * h_tgt)
        & (np.abs(sv_sub[:, 0]) < 0.045 * h_tgt)
    )
    face_ok = face_s & (dd_nrm < 0.002)

    _, cand_out = tree_tgt_c.query(np.ascontiguousarray(x_posed, dtype=np.float64), k=24)
    q_out, n_out, d_out = run_parallel_kernel(
        "closest_point_and_normal",
        x_posed,
        p_tgt,
        p_vn,
        f_tgt,
        cand_out.astype(np.int32),
    )
    sgn_out = np.sum((x_posed - q_out) * n_out, axis=1)
    outside_gt_8mm = (d_out > 0.008) & (sgn_out > 0.0)
    outside_max_mm = float(d_out[outside_gt_8mm].max() * 1000.0) if outside_gt_8mm.any() else 0.0

    fn_tpl_s = fnorm(v_s, f_tris)
    fn_rest = fnorm(x_rest, f_tris)
    a_rest = 0.5 * np.linalg.norm(fn_rest, axis=1)
    flip_rest = np.sum(fn_rest * fn_tpl_s, axis=1) <= 0.0
    flips_rest_pct = float(100.0 * a_rest[flip_rest].sum() / max(float(a_rest.sum()), 1e-12))
    fdom = dom[f_tris[:, 0]]
    flips_head_rest_count = int((flip_rest & (fdom == "head")).sum())

    si_tris_posed = int(SelfIntersections(f_tris).find(x_posed).sum())
    hit_rr = SelfIntersections(f_tris).find(x_rest)
    si_tris_rest = int(hit_rr.sum())
    si_tris_head_rest = int(hit_rr[fdom == "head"].sum())
    si_tris_hands_rest = int(hit_rr[fdom == "hands"].sum())

    def signed_vol_liters(pts: np.ndarray, faces: np.ndarray) -> float:
        return float(abs((pts[faces].mean(axis=1) * fnorm(pts, faces)).sum()) / 6.0 * 1000.0)

    vol_tgt_l = signed_vol_liters(p_tgt, f_tgt)
    vol_posed_l = signed_vol_liters(x_posed, f_tris)
    vol_rest_l = signed_vol_liters(x_rest, f_tris)
    vol_rest_ratio = vol_rest_l / max(vol_tgt_l, 1e-12)
    vol_rest_delta_pct = (vol_rest_ratio - 1.0) * 100.0

    finger_axis = compute_finger_axis_deviations(j_rest, parent_idx, r0_world, bone_names)

    def dist_stats_mm(arr: np.ndarray) -> Dict[str, float]:
        a = np.asarray(arr, dtype=np.float64) * 1000.0
        if len(a) == 0:
            return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
        return {
            "mean": round(float(a.mean()), 3),
            "p50": round(float(np.percentile(a, 50)), 3),
            "p95": round(float(np.percentile(a, 95)), 3),
            "p99": round(float(np.percentile(a, 99)), 3),
            "max": round(float(a.max()), 2),
        }

    tgt_to_fit_stats = dist_stats_mm(d_tgt_to_fit)
    fit_to_tgt_stats = dist_stats_mm(d_fit_to_tgt)
    face_stats = dist_stats_mm(d_sv_to_fit[face_s])
    face_nrm_p95 = round(float(np.percentile(ang_smooth_deg[face_ok], 95)), 2) if face_ok.any() else 0.0
    face_nrm_p99 = round(float(np.percentile(ang_smooth_deg[face_ok], 99)), 2) if face_ok.any() else 0.0

    h_rest = float(x_rest[:, 2].max() - x_rest[:, 2].min())
    time_eval_s = round(time.perf_counter() - t_eval0, 3)
    wall_total_s = round(time.perf_counter() - t_wall0, 3)

    metrics: Dict[str, Any] = {
        "tgt_to_fit_p95_mm": tgt_to_fit_stats["p95"],
        "tgt_to_fit_p50_mm": tgt_to_fit_stats["p50"],
        "tgt_to_fit_mean_mm": tgt_to_fit_stats["mean"],
        "tgt_to_fit_max_mm": tgt_to_fit_stats["max"],
        "fit_to_tgt_p95_mm": fit_to_tgt_stats["p95"],
        "fit_to_tgt_p50_mm": fit_to_tgt_stats["p50"],
        "fit_to_tgt_mean_mm": fit_to_tgt_stats["mean"],
        "fit_to_tgt_max_mm": fit_to_tgt_stats["max"],
        # Without the armpit and groin folds, which the fit holds off the target on purpose.
        "region_p95_mm": {part: round(float(np.percentile(d_fit_to_tgt[mask & ~cleft_guard_m], 95)) * 1000.0, 2)
                          for part, mask in limb_masks(bone_names, w52).items() if (mask & ~cleft_guard_m).any()},
        "face_p95_mm": face_stats["p95"],
        "face_normal_angle_p95_deg": face_nrm_p95,
        "face_normal_angle_p99_deg": face_nrm_p99,
        "volumes_liters": {
            "target_l": round(vol_tgt_l, 3),
            "fit_posed_l": round(vol_posed_l, 3),
            "fit_rest_l": round(vol_rest_l, 3),
            "ratio_posed_over_target": round(vol_posed_l / max(vol_tgt_l, 1e-12), 4),
            "ratio_rest_over_target": round(vol_rest_ratio, 4),
            "rest_delta_pct": round(vol_rest_delta_pct, 2),
            "rest_growth": round(rest["rest_growth"], 5),
            "height_rest_m": round(h_rest, 4),
            "height_rest_minus_target_cm": round((h_rest - h_tgt) * 100.0, 2),
        },
        "finger_axis_dev_deg": finger_axis,
        "self_intersections": {
            "si_tris_posed": si_tris_posed,
            "si_tris_rest": si_tris_rest,
            "si_tris_head_rest": si_tris_head_rest,
            "si_tris_hands_rest": si_tris_hands_rest,
        },
        "outside_gt_8mm_total_verts": int(outside_gt_8mm.sum()),
        "outside_gt_8mm_max_mm": round(outside_max_mm, 2),
        "flips_rest_tpose_pct": round(flips_rest_pct, 4),
        "tiptoe_deg": rest["tiptoe_deg"],
        "flips_head_rest_count": flips_head_rest_count,
        "singular_unpose_verts": n_sing,
        "prepare": target.meta,
        "shape_init": init.meta,
        "timing_s": {
            "prepare_s": target.meta.get("wall_time_s", 0.0),
            "shape_init_s": init.meta.get("wall_time_s", 0.0),
            "arap_fit_s": time_arap_s,
            "inverse_lbs_s": time_unpose_s,
            "joint_regressor_s": time_reg_s,
            "eval_s": time_eval_s,
            "fit_and_unpose_s": wall_total_s,
        },
    }

    return {
        "X_posed": x_posed,
        "X_rest": x_rest,
        "V_posed_init": x_init,
        "J_posed": j_posed,
        "J_rest": j_rest,
        "J_rest_tail": j_rest_tail,
        "R_pose": init.R_pose,
        "R_unpose": r_unpose,
        "root_shift": init.root_shift,
        "rest_shift": rest_shift,
        "scale_height": s_h,
        "bone_names": tuple(bone_names),
        "metrics": metrics,
    }
