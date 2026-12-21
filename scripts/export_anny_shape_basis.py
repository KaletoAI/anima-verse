#!/usr/bin/env python3
"""Offline exporter for the pure-NumPy Anny shape-space basis of ``hm08_anny_frozen``.

NOTE: This script requires an external Python environment with ``torch`` and
``anny`` (Apache-2.0) installed. The repository's runtime ``.venv`` deliberately
does NOT install ``torch`` or ``anny``; runtime fitting loads only the static
compressed NumPy archives ``shape_basis.npz`` and ``subdiv.npz`` produced here.

Safety and licensing invariants enforced by this exporter:
  - Always constructs ``anny.Anny`` with ``topology="makehuman"`` and
    ``rig="makehuman"`` (CC0-1.0 assets). Alternative non-CC0 topologies are
    never loaded or referenced.
  - Excludes all genital, nipple, bulge, pregnancy, and translation blendshapes.
  - Writes pure numeric/string NumPy arrays (``allow_pickle=False``).
  - Numerically verifies the pure-NumPy reconstruction against ``anny.Anny``
    across >= 20 random parameter draws (phenotype + local shape + 67-bone pose)
    and requires maximum deviation < 1e-5 m.

Usage (with an external torch + anny environment):
    <anny_python> scripts/export_anny_shape_basis.py [--subdiv-src PATH] [--num-verify 32]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import scipy.sparse as sp

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PKG_DIR = REPO / "shared" / "models" / "body_templates" / "hm08_anny_frozen"

EXCLUDE_LOCAL = frozenset({
    "bulge-incr",
    "pelvis-tone-incr",
    "stomach-pregnant-incr",
    "neck-trans-forward",
    "neck-trans-up",
    "neck-trans-out",
    "head-trans-forward",
    "head-trans-up",
    "head-trans-out",
    "head-angle-out",
    "torso-trans-forward",
    "torso-trans-up",
    "torso-trans-out",
    "hip-trans-forward",
    "hip-trans-up",
    "hip-trans-out",
    "foot-trans-out",
    "foot-trans-forward",
    "foot-trans-up",
    "hand-trans-out",
})

FORBIDDEN_TARGET_TOKENS = (
    "genital",
    "nipple",
    "penis",
    "vagina",
    "vulva",
    "scrotum",
    "testis",
    "bulge",
)

INTERP_FEATURES = (
    "age",
    "gender",
    "muscle",
    "weight",
    "height",
    "proportions",
    "cupsize",
    "firmness",
)
RACE_FEATURES = ("african", "asian", "caucasian")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_body_obj(path: Path) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parse MakeHuman base.obj and extract the 6 primary body UV islands as triangles."""
    verts: List[List[float]] = []
    faces: List[List[int]] = []
    uvs: List[List[int]] = []
    group = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("v "):
                verts.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("g "):
                group = line.split()[1]
            elif line.startswith("f ") and group == "body":
                parts = line.split()[1:]
                faces.append([int(p.split("/")[0]) - 1 for p in parts])
                uvs.append([int(p.split("/")[1]) - 1 for p in parts])

    uv_to_faces: Dict[int, List[int]] = defaultdict(list)
    for fi, fu in enumerate(uvs):
        for u in fu:
            uv_to_faces[u].append(fi)

    visited = set()
    islands: List[List[int]] = []
    for fi in range(len(faces)):
        if fi in visited:
            continue
        comp: List[int] = []
        queue = [fi]
        visited.add(fi)
        while queue:
            cur = queue.pop()
            comp.append(cur)
            for u in uvs[cur]:
                for nb in uv_to_faces[u]:
                    if nb not in visited:
                        visited.add(nb)
                        queue.append(nb)
        islands.append(comp)

    islands.sort(key=len, reverse=True)
    if len(islands) != 9:
        raise RuntimeError(f"Expected 9 body UV islands in base.obj, got {len(islands)}")
    drop = set(islands[6]) | set(islands[7]) | set(islands[8])
    kept_quads = [faces[i] for i in range(len(faces)) if i not in drop]
    tris: List[List[int]] = []
    for quad in kept_quads:
        tris.append([quad[0], quad[1], quad[2]])
        tris.append([quad[0], quad[2], quad[3]])
    tris_arr = np.asarray(tris, dtype=np.int64)
    vid = np.unique(tris_arr)
    return np.asarray(verts, dtype=np.float64), tris_arr, vid


def _solve_harmonic_grid_np(bnd_loop_pts: np.ndarray, width: int, height: int) -> np.ndarray:
    if len(bnd_loop_pts) != 2 * (width + height):
        raise ValueError(f"Boundary loop length mismatch: {len(bnd_loop_pts)} vs {2 * (width + height)}")
    dim = bnd_loop_pts.shape[1]
    grid = np.zeros((height + 1, width + 1, dim), dtype=np.float64)
    for j in range(width + 1):
        grid[0, j] = bnd_loop_pts[j]
    for i in range(1, height + 1):
        grid[i, width] = bnd_loop_pts[width + i]
    for k in range(1, width + 1):
        grid[height, width - k] = bnd_loop_pts[width + height + k]
    for k in range(1, height):
        grid[height - k, 0] = bnd_loop_pts[2 * width + height + k]
    for i in range(1, height):
        v = i / height
        for j in range(1, width):
            u = j / width
            grid[i, j] = (
                (1.0 - v) * grid[0, j]
                + v * grid[height, j]
                + (1.0 - u) * grid[i, 0]
                + u * grid[i, width]
                - (1.0 - u) * (1.0 - v) * grid[0, 0]
                - u * (1.0 - v) * grid[0, width]
                - (1.0 - u) * v * grid[height, 0]
                - u * v * grid[height, width]
            )
    for _ in range(120):
        grid[1:height, 1:width] = 0.25 * (
            grid[0:height - 1, 1:width]
            + grid[2:height + 1, 1:width]
            + grid[1:height, 0:width - 1]
            + grid[1:height, 2:width + 1]
        )
    return grid


def _close_anny_rest_to_cage(vr_anny_m: np.ndarray, recipe: Dict[str, np.ndarray]) -> np.ndarray:
    """Close mouth and eye cavities on 19,158-vertex Anny rest mesh into the 12,532-vertex cage."""
    v_obj = np.stack(
        [10.0 * vr_anny_m[:, 0], 10.0 * vr_anny_m[:, 2], -10.0 * vr_anny_m[:, 1]],
        axis=1,
    )
    v_list = v_obj[:13380].tolist()

    def append_cap_interior(
        loop_vids: np.ndarray,
        width: int,
        height: int,
        dome_center: np.ndarray | None = None,
        dome_radius: float | None = None,
        dome_blend: float = 0.0,
        z_kiss: float = 0.0,
    ) -> None:
        pts3 = np.array([v_list[int(v)] for v in loop_vids], dtype=np.float64)
        grid3 = _solve_harmonic_grid_np(pts3, width, height)
        if dome_center is not None and dome_radius is not None and dome_blend > 0.0:
            for i in range(1, height):
                sv = math.sin(math.pi * i / height)
                for j in range(1, width):
                    su = math.sin(math.pi * j / width)
                    w_b = dome_blend * (sv * su) ** 0.75
                    dvec = grid3[i, j] - dome_center
                    dn = float(np.linalg.norm(dvec))
                    if dn > 1e-6:
                        grid3[i, j] = (1.0 - w_b) * grid3[i, j] + w_b * (
                            dome_center + dvec * (dome_radius / dn)
                        )
        if z_kiss != 0.0:
            for i in range(1, height):
                sv = math.sin(math.pi * i / height)
                for j in range(1, width):
                    su = math.sin(math.pi * j / width)
                    grid3[i, j, 2] += z_kiss * sv * su
        for i in range(1, height):
            for j in range(1, width):
                v_list.append(grid3[i, j].tolist())

    append_cap_interior(recipe["m_rot"], width=14, height=5, z_kiss=0.0025)

    eye_r_pts = v_obj[recipe["eye_r_vids"]]
    eye_r_ctr = 0.5 * (eye_r_pts.min(0) + eye_r_pts.max(0))
    eye_r_rad = float(np.linalg.norm(eye_r_pts - eye_r_ctr, axis=1).mean()) * 1.015
    append_cap_interior(
        recipe["er_rot"],
        width=11,
        height=3,
        dome_center=eye_r_ctr,
        dome_radius=eye_r_rad,
        dome_blend=0.45,
    )

    eye_l_pts = v_obj[recipe["eye_l_vids"]]
    eye_l_ctr = 0.5 * (eye_l_pts.min(0) + eye_l_pts.max(0))
    eye_l_rad = float(np.linalg.norm(eye_l_pts - eye_l_ctr, axis=1).mean()) * 1.015
    append_cap_interior(
        recipe["el_rot"],
        width=11,
        height=3,
        dome_center=eye_l_ctr,
        dome_radius=eye_l_rad,
        dome_blend=0.45,
    )

    used_v = recipe["used_v"]
    quads_compact = recipe["quads_compact"]
    v_adj: Dict[int, set] = defaultdict(set)
    for q_new in quads_compact:
        for k in range(4):
            a = int(used_v[q_new[k]])
            b = int(used_v[q_new[(k + 1) % 4]])
            v_adj[a].add(b)
            v_adj[b].add(a)

    ring1_set = {int(x) for x in recipe["ring1_rim"]}
    ring2_list = [int(x) for x in recipe["ring2_rim"]]
    for _ in range(10):
        updates = {}
        for vi in ring2_list:
            nbs = list(v_adj[vi])
            if nbs:
                w_rel = 0.50 if vi in ring1_set else 0.25
                avg_p = np.mean([v_list[nb] for nb in nbs], axis=0)
                cur_p = np.array(v_list[vi], dtype=np.float64)
                new_p = (1.0 - w_rel) * cur_p + w_rel * avg_p
                if abs(cur_p[0]) < 1e-5:
                    new_p[0] = 0.0
                updates[vi] = new_p.tolist()
        for vi, np_l in updates.items():
            v_list[vi] = np_l

    v_compact_obj = np.array([v_list[int(old)] for old in used_v], dtype=np.float64)
    return np.stack(
        [0.1 * v_compact_obj[:, 0], -0.1 * v_compact_obj[:, 2], 0.1 * v_compact_obj[:, 1]],
        axis=1,
    )


def _close_cage_from_basis(
    v_cage_raw_m: np.ndarray,
    eye_r_m: np.ndarray,
    eye_l_m: np.ndarray,
    recipe: Dict[str, np.ndarray],
) -> np.ndarray:
    """Pure-NumPy closure of 12,532-vertex raw cage + eye helper vertices (no 19k mesh needed)."""
    used_v = recipe["used_v"]
    orig_m = used_v < 13380
    orig_old = used_v[orig_m]

    v_obj_table = np.zeros((13380, 3), dtype=np.float64)
    raw_orig = v_cage_raw_m[orig_m]
    v_obj_table[orig_old, 0] = 10.0 * raw_orig[:, 0]
    v_obj_table[orig_old, 1] = 10.0 * raw_orig[:, 2]
    v_obj_table[orig_old, 2] = -10.0 * raw_orig[:, 1]
    v_list = v_obj_table.tolist()

    def append_cap_interior(
        loop_vids: np.ndarray,
        width: int,
        height: int,
        dome_center: np.ndarray | None = None,
        dome_radius: float | None = None,
        dome_blend: float = 0.0,
        z_kiss: float = 0.0,
    ) -> None:
        pts3 = np.array([v_list[int(v)] for v in loop_vids], dtype=np.float64)
        grid3 = _solve_harmonic_grid_np(pts3, width, height)
        if dome_center is not None and dome_radius is not None and dome_blend > 0.0:
            for i in range(1, height):
                sv = math.sin(math.pi * i / height)
                for j in range(1, width):
                    su = math.sin(math.pi * j / width)
                    w_b = dome_blend * (sv * su) ** 0.75
                    dvec = grid3[i, j] - dome_center
                    dn = float(np.linalg.norm(dvec))
                    if dn > 1e-6:
                        grid3[i, j] = (1.0 - w_b) * grid3[i, j] + w_b * (
                            dome_center + dvec * (dome_radius / dn)
                        )
        if z_kiss != 0.0:
            for i in range(1, height):
                sv = math.sin(math.pi * i / height)
                for j in range(1, width):
                    su = math.sin(math.pi * j / width)
                    grid3[i, j, 2] += z_kiss * sv * su
        for i in range(1, height):
            for j in range(1, width):
                v_list.append(grid3[i, j].tolist())

    append_cap_interior(recipe["m_rot"], width=14, height=5, z_kiss=0.0025)

    eye_r_obj = np.stack([10.0 * eye_r_m[:, 0], 10.0 * eye_r_m[:, 2], -10.0 * eye_r_m[:, 1]], axis=1)
    eye_r_ctr = 0.5 * (eye_r_obj.min(0) + eye_r_obj.max(0))
    eye_r_rad = float(np.linalg.norm(eye_r_obj - eye_r_ctr, axis=1).mean()) * 1.015
    append_cap_interior(
        recipe["er_rot"],
        width=11,
        height=3,
        dome_center=eye_r_ctr,
        dome_radius=eye_r_rad,
        dome_blend=0.45,
    )

    eye_l_obj = np.stack([10.0 * eye_l_m[:, 0], 10.0 * eye_l_m[:, 2], -10.0 * eye_l_m[:, 1]], axis=1)
    eye_l_ctr = 0.5 * (eye_l_obj.min(0) + eye_l_obj.max(0))
    eye_l_rad = float(np.linalg.norm(eye_l_obj - eye_l_ctr, axis=1).mean()) * 1.015
    append_cap_interior(
        recipe["el_rot"],
        width=11,
        height=3,
        dome_center=eye_l_ctr,
        dome_radius=eye_l_rad,
        dome_blend=0.45,
    )

    quads_compact = recipe["quads_compact"]
    v_adj: Dict[int, set] = defaultdict(set)
    for q_new in quads_compact:
        for k in range(4):
            a = int(used_v[q_new[k]])
            b = int(used_v[q_new[(k + 1) % 4]])
            v_adj[a].add(b)
            v_adj[b].add(a)

    ring1_set = {int(x) for x in recipe["ring1_rim"]}
    ring2_list = [int(x) for x in recipe["ring2_rim"]]
    for _ in range(10):
        updates = {}
        for vi in ring2_list:
            nbs = list(v_adj[vi])
            if nbs:
                w_rel = 0.50 if vi in ring1_set else 0.25
                avg_p = np.mean([v_list[nb] for nb in nbs], axis=0)
                cur_p = np.array(v_list[vi], dtype=np.float64)
                new_p = (1.0 - w_rel) * cur_p + w_rel * avg_p
                if abs(cur_p[0]) < 1e-5:
                    new_p[0] = 0.0
                updates[vi] = new_p.tolist()
        for vi, np_l in updates.items():
            v_list[vi] = np_l

    v_compact_obj = np.array([v_list[int(old)] for old in used_v], dtype=np.float64)
    return np.stack(
        [0.1 * v_compact_obj[:, 0], -0.1 * v_compact_obj[:, 2], 0.1 * v_compact_obj[:, 1]],
        axis=1,
    )


def _rotvec_to_mat_np(rv: np.ndarray) -> np.ndarray:
    """Batch Rodrigues rotation vectors (..., 3) -> rotation matrices (..., 3, 3)."""
    rv = np.asarray(rv, dtype=np.float64)
    single = rv.ndim == 1
    if single:
        rv = rv[None, :]
    th = np.maximum(np.linalg.norm(rv, axis=-1, keepdims=True), 1e-9)
    k = rv / th
    K = np.zeros((len(rv), 3, 3), dtype=np.float64)
    K[:, 0, 1] = -k[:, 2]
    K[:, 0, 2] = k[:, 1]
    K[:, 1, 0] = k[:, 2]
    K[:, 1, 2] = -k[:, 0]
    K[:, 2, 0] = -k[:, 1]
    K[:, 2, 1] = k[:, 0]
    s = np.sin(th)[:, :, None]
    c = np.cos(th)[:, :, None]
    eye = np.broadcast_to(np.eye(3, dtype=np.float64), K.shape)
    out = eye + s * K + (1.0 - c) * np.einsum("bij,bjk->bik", K, K)
    return out[0] if single else out


def _eval_numpy_basis(
    basis: Dict[str, np.ndarray],
    subdiv: Dict[str, np.ndarray],
    ph_vec: np.ndarray,
    lc_group_vec: np.ndarray,
    rv_bones: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Evaluate rest & posed 12,532-vertex cage and 50,122-vertex limit surface purely in NumPy."""
    ph = np.asarray(ph_vec, dtype=np.float64)
    lc_g = np.asarray(lc_group_vec, dtype=np.float64)

    # 1. Piecewise-linear phenotype weights
    n_vars = len(basis["variation_keys"])
    phens = np.zeros(n_vars, dtype=np.float64)
    offsets = basis["interp_anchors_offsets"]
    anchors_flat = basis["interp_anchors_flat"]
    var_cols = basis["interp_var_cols"]
    param_idx = basis["interp_param_idx"]

    for fi in range(len(param_idx)):
        val = float(ph[int(param_idx[fi])])
        a0, a1 = int(offsets[fi]), int(offsets[fi + 1])
        anc = anchors_flat[a0:a1]
        cols = var_cols[a0:a1]
        v_clamped = min(max(val, float(anc[0])), float(anc[-1]))
        idx = int(np.searchsorted(anc, v_clamped, side="left"))
        idx = min(max(idx, 1), len(anc) - 1)
        lo = float(anc[idx - 1])
        hi = float(anc[idx])
        alpha = (v_clamped - lo) / (hi - lo)
        w_feat = np.zeros(len(anc), dtype=np.float64)
        w_feat[idx - 1] = 1.0 - alpha
        w_feat[idx] = alpha
        phens[cols] = w_feat

    race_vals = ph[basis["race_param_idx"]]
    race_sum = float(race_vals.sum())
    if race_sum != 0.0 and math.isfinite(race_sum):
        phens[basis["race_var_cols"]] = race_vals / race_sum
    else:
        phens[basis["race_var_cols"]] = 1.0 / 3.0

    pheno_mask = basis["pheno_mask"]
    w_orig = np.prod(phens[None, :] * pheno_mask + (1.0 - pheno_mask), axis=-1)
    w_pheno = w_orig @ basis["pheno_projection"]

    # 2. Local group weights (pos / neg ReLU)
    w_pos = np.where(lc_g >= 0.0, lc_g, 0.0)
    w_neg = np.where(lc_g <= 0.0, -lc_g, 0.0)

    # 3. Cage rest vertices (12,532 x 3)
    b_pos_csr = sp.csr_matrix(
        (basis["local_pos_data"].astype(np.float64), basis["local_pos_indices"], basis["local_pos_indptr"]),
        shape=tuple(basis["local_shape"]),
    )
    b_neg_csr = sp.csr_matrix(
        (basis["local_neg_data"].astype(np.float64), basis["local_neg_indices"], basis["local_neg_indptr"]),
        shape=tuple(basis["local_shape"]),
    )
    v_cage_raw = (
        basis["V_cage_base"].astype(np.float64)
        + np.einsum("k,kvd->vd", w_pheno, basis["pheno_deltas"].astype(np.float64))
        + (w_pos @ b_pos_csr).reshape(-1, 3)
        + (w_neg @ b_neg_csr).reshape(-1, 3)
    )

    eye_r = (
        basis["eye_r_base"].astype(np.float64)
        + np.einsum("k,kvd->vd", w_pheno, basis["eye_r_pheno_deltas"].astype(np.float64))
        + np.einsum("g,gvd->vd", w_pos, basis["eye_r_local_pos"].astype(np.float64))
        + np.einsum("g,gvd->vd", w_neg, basis["eye_r_local_neg"].astype(np.float64))
    )
    eye_l = (
        basis["eye_l_base"].astype(np.float64)
        + np.einsum("k,kvd->vd", w_pheno, basis["eye_l_pheno_deltas"].astype(np.float64))
        + np.einsum("g,gvd->vd", w_pos, basis["eye_l_local_pos"].astype(np.float64))
        + np.einsum("g,gvd->vd", w_neg, basis["eye_l_local_neg"].astype(np.float64))
    )

    # 4. Bone heads regressor (163 x 3) + FK + sparse LBS
    bone_heads = (
        basis["bone_heads_base"].astype(np.float64)
        + np.einsum("k,kbd->bd", w_pheno, basis["bone_heads_pheno_deltas"].astype(np.float64))
        + np.einsum("g,gbd->bd", w_pos, basis["bone_heads_local_pos"].astype(np.float64))
        + np.einsum("g,gbd->bd", w_neg, basis["bone_heads_local_neg"].astype(np.float64))
    )

    pmask = basis["pose_mask"].astype(bool)[:, None]
    R_loc = _rotvec_to_mat_np(rv_bones * pmask)
    t_loc = bone_heads - np.einsum("bij,bj->bi", R_loc, bone_heads)
    n_bones = len(bone_heads)
    parents = basis["bone_parents"]
    T_all = np.zeros((n_bones, 4, 4), dtype=np.float64)
    for bi in range(n_bones):
        A = np.eye(4, dtype=np.float64)
        A[:3, :3] = R_loc[bi]
        A[:3, 3] = t_loc[bi]
        p = int(parents[bi])
        T_all[bi] = A if p < 0 else (T_all[p] @ A)

    w_cage_csr = sp.csr_matrix(
        (basis["cage_w_data"], basis["cage_w_indices"], basis["cage_w_indptr"]),
        shape=tuple(basis["cage_w_shape"]),
    )
    blend_3x4 = (w_cage_csr @ T_all[:, :3, :].reshape(n_bones, 12)).reshape(-1, 3, 4)
    v_posed_raw = np.einsum("vij,vj->vi", blend_3x4[:, :, :3], v_cage_raw) + blend_3x4[:, :, 3]

    # 5. Exact closed cage + Catmull-Clark 50,122-vertex subdivision
    v_cage_closed_rest = _close_cage_from_basis(v_cage_raw, eye_r, eye_l, subdiv)
    i_head = int(basis["i_head_bone"])
    T_head = T_all[i_head]
    R_head = T_head[:3, :3]
    t_head = T_head[:3, 3]

    used_v = subdiv["used_v"]
    orig_m = used_v < 13380
    v_cage_posed = np.empty_like(v_cage_closed_rest)
    delta_rest = v_cage_closed_rest[orig_m] - v_cage_raw[orig_m]
    v_cage_posed[orig_m] = v_posed_raw[orig_m] + (delta_rest @ R_head.T)
    cap_m = ~orig_m
    v_cage_posed[cap_m] = (v_cage_closed_rest[cap_m] @ R_head.T) + t_head[None, :]

    S_cc = sp.csr_matrix(
        (subdiv["S_data"], subdiv["S_indices"], subdiv["S_indptr"]),
        shape=tuple(subdiv["S_shape"]),
    )
    x_subdiv_posed = S_cc @ v_cage_posed

    return {
        "w_pheno": w_pheno,
        "v_cage_raw": v_cage_raw,
        "v_posed_raw": v_posed_raw,
        "bone_heads": bone_heads,
        "v_cage_closed_rest": v_cage_closed_rest,
        "v_cage_posed": v_cage_posed,
        "x_subdiv_posed": x_subdiv_posed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package-dir",
        type=Path,
        default=DEFAULT_PKG_DIR,
        help="Target body-template package directory.",
    )
    parser.add_argument(
        "--subdiv-src",
        type=Path,
        default=None,
        help="Optional uncompressed Catmull-Clark subdiv.npz source to repack compressed.",
    )
    parser.add_argument(
        "--num-verify",
        type=int,
        default=32,
        help="Number of random parameter draws to verify against live Anny (>= 20).",
    )
    args = parser.parse_args()
    if args.num_verify < 20:
        raise ValueError("--num-verify must be >= 20")

    import anny
    from anny.models.model_data import PHENOTYPE_VARIATIONS
    import torch

    pkg_dir = args.package_dir.resolve()
    if not (pkg_dir / "template.json").is_file() or not (pkg_dir / "template.npz").is_file():
        raise FileNotFoundError(f"Invalid template package directory: {pkg_dir}")

    subdiv_dst = pkg_dir / "subdiv.npz"
    if args.subdiv_src is not None:
        src_path = args.subdiv_src.resolve()
        with np.load(src_path, allow_pickle=False) as src_arch:
            subdiv_arrays = {k: src_arch[k] for k in src_arch.files}
        required_subdiv = {
            "S_data", "S_indices", "S_indptr", "S_shape",
            "used_v", "m_rot", "er_rot", "el_rot",
            "eye_r_vids", "eye_l_vids", "ring1_rim", "ring2_rim", "quads_compact",
        }
        missing_sub = required_subdiv - set(subdiv_arrays)
        if missing_sub:
            raise ValueError(f"Missing keys in subdiv source: {sorted(missing_sub)}")
        np.savez_compressed(subdiv_dst, **subdiv_arrays)

    if not subdiv_dst.is_file():
        raise FileNotFoundError(f"Missing {subdiv_dst}; pass --subdiv-src on first export")

    with np.load(subdiv_dst, allow_pickle=False) as sub_arch:
        subdiv = {k: sub_arch[k] for k in sub_arch.files}

    # Build Anny strictly on CC0 MakeHuman topology and rig.
    model = anny.Anny(
        rig="makehuman",
        topology="makehuman",
        local_changes="default",
        phenotypes="all",
        skinning_method="lbs",
    ).to(dtype=torch.float64)
    model.eval()
    if model.config.topology != "makehuman" or model.config.rig != "makehuman":
        raise RuntimeError("Anny must strictly use topology='makehuman' and rig='makehuman'")

    for lbl in model.blendshape_labels:
        low = lbl.lower()
        if any(tok in low for tok in ("genital", "nipple", "penis", "vagina", "vulva", "scrotum", "testis")):
            raise RuntimeError(f"Forbidden blendshape label present in Anny model: {lbl}")

    anny_root = Path(anny.__file__).resolve().parent
    base_obj_path = anny_root / "data" / "mpfb2" / "3dobjs" / "base.obj"
    weights_path = anny_root / "data" / "mpfb2" / "rigs" / "standard" / "weights.default.json"

    v_base_obj, body_tris_19k, vid_19k = _parse_body_obj(base_obj_path)
    if model.template_vertices.shape[-2] != len(v_base_obj) or len(v_base_obj) != 19158:
        raise RuntimeError(f"Unexpected MakeHuman base vertex count: {model.template_vertices.shape}")

    used_v = subdiv["used_v"].astype(np.int64)
    if len(used_v) != 12532:
        raise RuntimeError(f"Expected 12,532 cage vertices, got {len(used_v)}")
    orig_m = used_v < 13380
    orig_old = used_v[orig_m]
    cap_m = ~orig_m

    old_to_cage = {int(old): int(ci) for ci, old in enumerate(used_v) if int(old) < 13380}
    body_v_idx = np.array([old_to_cage[int(v)] for v in vid_19k], dtype=np.int32)
    vid_to_local = {int(v): li for li, v in enumerate(vid_19k)}
    body_tris_local = np.array(
        [[vid_to_local[int(a)], vid_to_local[int(b)], vid_to_local[int(c)]] for a, b, c in body_tris_19k],
        dtype=np.int32,
    )

    mhw_data = json.loads(weights_path.read_text(encoding="utf-8"))
    hand_v_w = np.zeros(len(v_base_obj), dtype=np.float64)
    for bn_w, pairs in mhw_data["weights"].items():
        if any(bn_w.startswith(k) for k in ("wrist", "metacarpal", "finger")):
            for vi_w, w_val in pairs:
                if vi_w < len(v_base_obj):
                    hand_v_w[vi_w] += w_val
    is_hand_body = (hand_v_w[vid_19k] > 0.35).astype(np.uint8)

    # Bone hierarchy & pose masks
    bone_labels = list(model.bone_labels)
    bone_parents = [int(p) if (p is not None and p >= 0) else -1 for p in model.bone_parents]
    n_bones = len(bone_labels)
    i_head_bone = bone_labels.index("head")

    def ancestors_of(bi: int) -> List[str]:
        out: List[str] = []
        cur: int | None = bi
        while cur is not None and cur >= 0:
            out.append(bone_labels[cur])
            p = bone_parents[cur]
            cur = p if p >= 0 else None
        return out

    pose_mask = np.zeros(n_bones, dtype=np.uint8)
    finger_pen = np.zeros(n_bones, dtype=np.float64)
    for bi, bname in enumerate(bone_labels):
        anc = ancestors_of(bi)
        if "head" in anc[1:] or bname.startswith("toe") or bname.startswith("metacarpal") or bname == "root":
            continue
        pose_mask[bi] = 1
        if bname.startswith("finger"):
            finger_pen[bi] = 20.0 if ("-2" in bname or "-3" in bname) else 12.0

    # Phenotype piecewise-linear anchor tables
    phenotype_labels = list(model.phenotype_labels)
    variation_keys = [z for vals in PHENOTYPE_VARIATIONS.values() for z in vals]
    interp_param_idx = np.array([phenotype_labels.index(f) for f in INTERP_FEATURES], dtype=np.int32)
    anchors_chunks: List[np.ndarray] = []
    var_cols_chunks: List[np.ndarray] = []
    offsets = [0]
    for feat in INTERP_FEATURES:
        anc_np = model.anchors[feat].detach().cpu().numpy().astype(np.float64)
        cols_np = np.array([variation_keys.index(k) for k in PHENOTYPE_VARIATIONS[feat]], dtype=np.int32)
        anchors_chunks.append(anc_np)
        var_cols_chunks.append(cols_np)
        offsets.append(offsets[-1] + len(anc_np))

    interp_anchors_flat = np.concatenate(anchors_chunks)
    interp_anchors_offsets = np.array(offsets, dtype=np.int32)
    interp_var_cols = np.concatenate(var_cols_chunks)
    race_param_idx = np.array([phenotype_labels.index(r) for r in RACE_FEATURES], dtype=np.int32)
    race_var_cols = np.array([variation_keys.index(r) for r in RACE_FEATURES], dtype=np.int32)

    pheno_mask = model.stacked_phenotype_blend_shapes_mask.detach().cpu().numpy().astype(np.float64)
    if model.phenotype_blendshape_projection is not None:
        pheno_projection = model.phenotype_blendshape_projection.detach().cpu().numpy().astype(np.float64)
    else:
        pheno_projection = np.eye(pheno_mask.shape[0], dtype=np.float64)
    k_pheno = pheno_projection.shape[1]

    # Local change symmetrized SFW groups
    ll_all = list(model.local_change_labels)
    if len(model.facial_action_labels) != 0:
        raise RuntimeError("Expected 0 facial_action_labels in makehuman init configuration")
    if model.blendshapes.shape[0] != k_pheno + 2 * len(ll_all):
        raise RuntimeError(
            f"Unexpected blendshape tensor rows: {model.blendshapes.shape[0]} vs {k_pheno} + 2*{len(ll_all)}"
        )

    groups: Dict[str, List[int]] = {}
    for j, lbl in enumerate(ll_all):
        key = lbl[2:] if lbl.startswith(("l-", "r-")) else lbl
        groups.setdefault(key, []).append(j)
    gkeys = [k for k in groups if k not in EXCLUDE_LOCAL]
    for k in gkeys:
        low = k.lower()
        if any(tok in low for tok in FORBIDDEN_TARGET_TOKENS):
            raise RuntimeError(f"Forbidden local target group retained: {k}")

    local_pen_mult = np.ones(len(gkeys), dtype=np.float64)
    for gi, k in enumerate(gkeys):
        if "hand-fingers-length" in k or "hand-fingers-distance" in k or "hand-scale" in k:
            local_pen_mult[gi] = 12.0

    # Extract raw 19k template & blendshapes in float64
    v0_19k = model.template_vertices.detach().cpu().numpy().astype(np.float64)
    bs_19k = model.blendshapes.detach().cpu().numpy().astype(np.float64)
    bh0 = model.template_bone_heads.detach().cpu().numpy().astype(np.float64)
    bh_bs = model.bone_heads_blendshapes.detach().cpu().numpy().astype(np.float64)

    eye_r_vids = subdiv["eye_r_vids"].astype(np.int64)
    eye_l_vids = subdiv["eye_l_vids"].astype(np.int64)

    # Base cage (12,532 x 3): exact Anny template vertices on orig_m, closed cap vertices on cap_m
    v_closed_0 = _close_anny_rest_to_cage(v0_19k, subdiv)
    v_cage_base = np.empty((len(used_v), 3), dtype=np.float64)
    v_cage_base[orig_m] = v0_19k[orig_old]
    v_cage_base[cap_m] = v_closed_0[cap_m]

    # Phenotype deltas on cage (k_pheno x 12,532 x 3)
    pheno_deltas = np.zeros((k_pheno, len(used_v), 3), dtype=np.float32)
    for ki in range(k_pheno):
        d_19k = bs_19k[ki]
        d_cage = np.empty((len(used_v), 3), dtype=np.float64)
        d_cage[orig_m] = d_19k[orig_old]
        d_cage[cap_m] = (_close_anny_rest_to_cage(v0_19k + d_19k, subdiv) - v_closed_0)[cap_m]
        pheno_deltas[ki] = d_cage.astype(np.float32)

    eye_r_base = v0_19k[eye_r_vids].astype(np.float64)
    eye_l_base = v0_19k[eye_l_vids].astype(np.float64)
    eye_r_pheno_deltas = bs_19k[:k_pheno][:, eye_r_vids, :].astype(np.float32)
    eye_l_pheno_deltas = bs_19k[:k_pheno][:, eye_l_vids, :].astype(np.float32)
    bone_heads_pheno_deltas = bh_bs[:k_pheno].astype(np.float64)

    # Local group pos & neg deltas on cage (sparse CSR 169 x (12532*3))
    n_groups = len(gkeys)
    pos_rows = np.zeros((n_groups, len(used_v) * 3), dtype=np.float32)
    neg_rows = np.zeros((n_groups, len(used_v) * 3), dtype=np.float32)
    eye_r_local_pos = np.zeros((n_groups, len(eye_r_vids), 3), dtype=np.float32)
    eye_r_local_neg = np.zeros((n_groups, len(eye_r_vids), 3), dtype=np.float32)
    eye_l_local_pos = np.zeros((n_groups, len(eye_l_vids), 3), dtype=np.float32)
    eye_l_local_neg = np.zeros((n_groups, len(eye_l_vids), 3), dtype=np.float32)
    bone_heads_local_pos = np.zeros((n_groups, n_bones, 3), dtype=np.float64)
    bone_heads_local_neg = np.zeros((n_groups, n_bones, 3), dtype=np.float64)

    for gi, k in enumerate(gkeys):
        d_pos_19k = np.zeros_like(v0_19k)
        d_neg_19k = np.zeros_like(v0_19k)
        for j in groups[k]:
            idx_pos = k_pheno + 2 * j
            idx_neg = k_pheno + 2 * j + 1
            d_pos_19k += bs_19k[idx_pos]
            d_neg_19k += bs_19k[idx_neg]
            bone_heads_local_pos[gi] += bh_bs[idx_pos]
            bone_heads_local_neg[gi] += bh_bs[idx_neg]

        dp_cage = np.zeros((len(used_v), 3), dtype=np.float64)
        dn_cage = np.zeros((len(used_v), 3), dtype=np.float64)
        dp_cage[orig_m] = d_pos_19k[orig_old]
        dn_cage[orig_m] = d_neg_19k[orig_old]
        if np.any(d_pos_19k != 0.0):
            dp_cage[cap_m] = (_close_anny_rest_to_cage(v0_19k + d_pos_19k, subdiv) - v_closed_0)[cap_m]
        if np.any(d_neg_19k != 0.0):
            dn_cage[cap_m] = (_close_anny_rest_to_cage(v0_19k + d_neg_19k, subdiv) - v_closed_0)[cap_m]

        dp_cage[np.abs(dp_cage) < 1e-12] = 0.0
        dn_cage[np.abs(dn_cage) < 1e-12] = 0.0
        pos_rows[gi] = dp_cage.astype(np.float32).ravel()
        neg_rows[gi] = dn_cage.astype(np.float32).ravel()

        eye_r_local_pos[gi] = d_pos_19k[eye_r_vids].astype(np.float32)
        eye_r_local_neg[gi] = d_neg_19k[eye_r_vids].astype(np.float32)
        eye_l_local_pos[gi] = d_pos_19k[eye_l_vids].astype(np.float32)
        eye_l_local_neg[gi] = d_neg_19k[eye_l_vids].astype(np.float32)

    pos_csr = sp.csr_matrix(pos_rows)
    neg_csr = sp.csr_matrix(neg_rows)

    # Sparse LBS weights on 12,532 cage vertices (12532 x 163)
    w_dense_19k = model.dense_vertex_bone_weights.detach().cpu().numpy().astype(np.float64)
    w_cage_dense = np.zeros((len(used_v), n_bones), dtype=np.float64)
    w_cage_dense[orig_m] = w_dense_19k[orig_old]
    w_cage_dense[cap_m, i_head_bone] = 1.0
    w_cage_csr = sp.csr_matrix(w_cage_dense)

    shape_basis_path = pkg_dir / "shape_basis.npz"
    np.savez_compressed(
        shape_basis_path,
        V_cage_base=v_cage_base,
        pheno_deltas=pheno_deltas,
        phenotype_labels=np.array(phenotype_labels),
        variation_keys=np.array(variation_keys),
        interp_feature_names=np.array(INTERP_FEATURES),
        interp_param_idx=interp_param_idx,
        interp_anchors_flat=interp_anchors_flat,
        interp_anchors_offsets=interp_anchors_offsets,
        interp_var_cols=interp_var_cols,
        race_param_idx=race_param_idx,
        race_var_cols=race_var_cols,
        pheno_mask=pheno_mask,
        pheno_projection=pheno_projection,
        local_group_labels=np.array(gkeys),
        local_pen_mult=local_pen_mult,
        local_pos_data=pos_csr.data.astype(np.float32),
        local_pos_indices=pos_csr.indices.astype(np.int32),
        local_pos_indptr=pos_csr.indptr.astype(np.int32),
        local_neg_data=neg_csr.data.astype(np.float32),
        local_neg_indices=neg_csr.indices.astype(np.int32),
        local_neg_indptr=neg_csr.indptr.astype(np.int32),
        local_shape=np.array(pos_csr.shape, dtype=np.int64),
        eye_r_base=eye_r_base,
        eye_l_base=eye_l_base,
        eye_r_pheno_deltas=eye_r_pheno_deltas,
        eye_l_pheno_deltas=eye_l_pheno_deltas,
        eye_r_local_pos=eye_r_local_pos,
        eye_r_local_neg=eye_r_local_neg,
        eye_l_local_pos=eye_l_local_pos,
        eye_l_local_neg=eye_l_local_neg,
        bone_labels=np.array(bone_labels),
        bone_parents=np.array(bone_parents, dtype=np.int32),
        i_head_bone=np.int32(i_head_bone),
        pose_mask=pose_mask,
        finger_pen=finger_pen,
        bone_heads_base=bh0,
        bone_heads_pheno_deltas=bone_heads_pheno_deltas,
        bone_heads_local_pos=bone_heads_local_pos,
        bone_heads_local_neg=bone_heads_local_neg,
        cage_w_data=w_cage_csr.data.astype(np.float64),
        cage_w_indices=w_cage_csr.indices.astype(np.int32),
        cage_w_indptr=w_cage_csr.indptr.astype(np.int32),
        cage_w_shape=np.array(w_cage_csr.shape, dtype=np.int64),
        body_v_idx=body_v_idx,
        body_tris_local=body_tris_local,
        is_hand_body=is_hand_body,
    )

    # Reload strictly via allow_pickle=False to verify pure-NumPy parity against live Anny
    with np.load(shape_basis_path, allow_pickle=False) as basis_arch:
        basis_loaded = {k: basis_arch[k] for k in basis_arch.files}
    with np.load(subdiv_dst, allow_pickle=False) as sub_arch2:
        subdiv_loaded = {k: sub_arch2[k] for k in sub_arch2.files}

    G_torch = torch.zeros(len(gkeys), len(ll_all), dtype=torch.float64)
    for gi, k in enumerate(gkeys):
        for j in groups[k]:
            G_torch[gi, j] = 1.0
    fa_zero = torch.zeros(1, len(model.facial_action_labels), dtype=torch.float64)
    pmask_bool = pose_mask.astype(bool)

    S_cc_verify = sp.csr_matrix(
        (subdiv_loaded["S_data"], subdiv_loaded["S_indices"], subdiv_loaded["S_indptr"]),
        shape=tuple(subdiv_loaded["S_shape"]),
    )

    rng = np.random.default_rng(20261221)
    max_err_weights = 0.0
    max_err_rest_body_m = 0.0
    max_err_posed_body_m = 0.0
    max_err_bone_heads_m = 0.0
    max_err_closed_cage_m = 0.0
    max_err_subdiv_50k_m = 0.0

    for trial in range(args.num_verify):
        if trial == 0:
            # Neutral baseline
            ph_draw = np.full(len(phenotype_labels), 0.5, dtype=np.float64)
            lc_draw = np.zeros(n_groups, dtype=np.float64)
            rv_draw = np.zeros((n_bones, 3), dtype=np.float64)
        elif trial == 1:
            # Boundary / out-of-range clamping + zero race sum edge case
            ph_draw = rng.uniform(-0.4, 1.2, size=len(phenotype_labels))
            ph_draw[race_param_idx] = 0.0
            lc_draw = rng.uniform(-1.0, 1.0, size=n_groups)
            rv_draw = rng.normal(0.0, 0.25, size=(n_bones, 3))
        else:
            ph_draw = rng.uniform(-0.35, 1.05, size=len(phenotype_labels))
            lc_draw = rng.uniform(-0.85, 0.85, size=n_groups) * (rng.random(n_groups) < 0.35)
            rv_draw = rng.normal(0.0, 0.22, size=(n_bones, 3))
        rv_draw[~pmask_bool] = 0.0

        np_out = _eval_numpy_basis(basis_loaded, subdiv_loaded, ph_draw, lc_draw, rv_draw)

        with torch.no_grad():
            ph_t = torch.as_tensor(ph_draw[None, :], dtype=torch.float64)
            lc_t = torch.as_tensor(lc_draw[None, :], dtype=torch.float64) @ G_torch
            coeffs_t = model._get_phenotype_blendshape_coefficients(ph_t, lc_t, fa_zero)
            rest_t = model.get_rest_model(coeffs_t)
            vr_anny = rest_t["rest_vertices"][0].cpu().numpy()
            bh_anny = rest_t["rest_bone_heads"][0].cpu().numpy()

            # Build exact Anny FK matrices
            R_np = _rotvec_to_mat_np(rv_draw)
            t_np = bh_anny - np.einsum("bij,bj->bi", R_np, bh_anny)
            T_anny = np.zeros((n_bones, 4, 4), dtype=np.float64)
            for bi in range(n_bones):
                A = np.eye(4, dtype=np.float64)
                A[:3, :3] = R_np[bi]
                A[:3, 3] = t_np[bi]
                p = bone_parents[bi]
                T_anny[bi] = A if p < 0 else (T_anny[p] @ A)
            vp_anny = model.get_skinned_vertices(
                rest_t["rest_vertices"],
                torch.as_tensor(T_anny[None, ...], dtype=torch.float64),
            )[0].cpu().numpy()

        v_closed_anny = _close_anny_rest_to_cage(vr_anny, subdiv_loaded)
        R_head_a = T_anny[i_head_bone, :3, :3]
        t_head_a = T_anny[i_head_bone, :3, 3]
        v_cage_posed_anny = np.empty_like(v_closed_anny)
        v_cage_posed_anny[orig_m] = vp_anny[orig_old] + ((v_closed_anny[orig_m] - vr_anny[orig_old]) @ R_head_a.T)
        v_cage_posed_anny[cap_m] = (v_closed_anny[cap_m] @ R_head_a.T) + t_head_a[None, :]
        x_subdiv_anny = S_cc_verify @ v_cage_posed_anny

        err_w = float(np.max(np.abs(np_out["w_pheno"] - coeffs_t[0, :k_pheno].cpu().numpy())))
        err_rest = float(np.linalg.norm(np_out["v_cage_raw"][orig_m] - vr_anny[orig_old], axis=1).max())
        err_posed = float(np.linalg.norm(np_out["v_posed_raw"][orig_m] - vp_anny[orig_old], axis=1).max())
        err_bh = float(np.linalg.norm(np_out["bone_heads"] - bh_anny, axis=1).max())
        err_closed = float(np.linalg.norm(np_out["v_cage_closed_rest"] - v_closed_anny, axis=1).max())
        err_subdiv = float(np.linalg.norm(np_out["x_subdiv_posed"] - x_subdiv_anny, axis=1).max())

        max_err_weights = max(max_err_weights, err_w)
        max_err_rest_body_m = max(max_err_rest_body_m, err_rest)
        max_err_posed_body_m = max(max_err_posed_body_m, err_posed)
        max_err_bone_heads_m = max(max_err_bone_heads_m, err_bh)
        max_err_closed_cage_m = max(max_err_closed_cage_m, err_closed)
        max_err_subdiv_50k_m = max(max_err_subdiv_50k_m, err_subdiv)

    overall_max_m = max(
        max_err_rest_body_m,
        max_err_posed_body_m,
        max_err_bone_heads_m,
        max_err_closed_cage_m,
        max_err_subdiv_50k_m,
    )
    if overall_max_m >= 1e-5:
        raise RuntimeError(
            f"NumPy vs Anny verification exceeded 1e-5 m threshold: max_err={overall_max_m:.3e} m"
        )

    # Update template.json capabilities + SHA-256 file registry
    manifest_path = pkg_dir / "template.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    caps = dict(manifest.get("capabilities") or {})
    caps["shape_basis"] = True
    manifest["capabilities"] = caps
    manifest["files"] = {
        "template.npz": _sha256_file(pkg_dir / "template.npz"),
        "shape_basis.npz": _sha256_file(shape_basis_path),
        "subdiv.npz": _sha256_file(subdiv_dst),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(f"EXPORTED shape_basis.npz ({shape_basis_path.stat().st_size / (1024 * 1024):.2f} MB) "
          f"and subdiv.npz ({subdiv_dst.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"  k_pheno={k_pheno}, n_local_groups={n_groups}, n_bones={n_bones} (active_pose={int(pose_mask.sum())})")
    print(f"VERIFIED {args.num_verify} random draws against live anny.Anny:")
    print(f"  max_weight_diff        = {max_err_weights:.3e}")
    print(f"  max_rest_body_err_m    = {max_err_rest_body_m:.3e} m")
    print(f"  max_posed_body_err_m   = {max_err_posed_body_m:.3e} m")
    print(f"  max_bone_heads_err_m   = {max_err_bone_heads_m:.3e} m")
    print(f"  max_closed_cage_err_m  = {max_err_closed_cage_m:.3e} m")
    print(f"  max_subdiv_50k_err_m   = {max_err_subdiv_50k_m:.3e} m")
    print(f"  overall_max_err_m      = {overall_max_m:.3e} m (< 1.000e-05 m PASS)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
