"""Target mesh preparation for template fitting (Step 1 of Template-Fit).

Normalizes an unrigged character GLB to its profile height in metres (Z-up,
soles at ``z = 0``, XY bounding-box centre at ``(0, 0)``), filters out internal
double-wall cavities via a 32-ray Fibonacci-hemisphere BVH visibility test
(rescuing inverted outer triangles), welds the outer skin, and draws oriented
area-weighted surface samples.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

import numpy as np

from app.core import fit_kernels, glb_mesh


@dataclass(frozen=True)
class PreparedTarget:
    """Normalized outer target surface and oriented point samples."""

    P_tgt: np.ndarray          # (V_t, 3) float64 welded outer vertices in metres (Z-up)
    F_tgt: np.ndarray          # (T_t, 3) int64 outer triangles
    P_vn: np.ndarray           # (V_t, 3) float64 area-weighted vertex normals
    F_nrm: np.ndarray          # (T_t, 3) float64 unit triangle normals
    F_area: np.ndarray         # (T_t,) float64 triangle areas in m^2
    SV: np.ndarray             # (N_s, 3) float64 area-weighted surface sample points
    SN: np.ndarray             # (N_s, 3) float64 oriented normals at SV
    target_height_m: float
    scale: float
    shift: np.ndarray          # (3,) float64 translation applied after uniform scaling
    meta: Dict[str, Any]


def _fib_hemi(n: int) -> np.ndarray:
    dirs = np.empty((n, 3), dtype=np.float64)
    ga = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        z = 1.0 - (i + 0.5) / n
        r = math.sqrt(max(0.0, 1.0 - z * z))
        th = ga * i
        dirs[i, 0] = math.cos(th) * r
        dirs[i, 1] = math.sin(th) * r
        dirs[i, 2] = z
    return dirs


_HEMI_32 = _fib_hemi(32)


def _extract_unrigged_mesh_zup(glb_bytes: bytes) -> Tuple[np.ndarray, np.ndarray, str]:
    """Extract the primary mesh from a GLB in Blender Z-up metres ``(x, -z_gltf, y_gltf)``."""
    parsed = glb_mesh._parse(glb_bytes, "Target")
    gltf = parsed["gltf"]
    nodes = gltf.get("nodes") or []
    meshes = gltf.get("meshes") or []
    scenes = gltf.get("scenes") or []

    roots: List[int] = []
    scene_idx = gltf.get("scene", 0)
    if scenes:
        if isinstance(scene_idx, int) and 0 <= scene_idx < len(scenes):
            roots = [int(r) for r in (scenes[scene_idx].get("nodes") or []) if isinstance(r, int)]
        else:
            for sc in scenes:
                roots.extend(int(r) for r in (sc.get("nodes") or []) if isinstance(r, int))
    if not roots:
        roots = list(range(len(nodes)))

    candidates: List[Tuple[np.ndarray, np.ndarray, str]] = []
    stack: List[Tuple[int, np.ndarray, Tuple[int, ...]]] = [
        (r, np.eye(4, dtype=np.float64), ()) for r in reversed(roots)
    ]
    visited_mesh_nodes = False
    while stack:
        idx, parent_mat, chain = stack.pop()
        if not (0 <= idx < len(nodes)) or idx in chain:
            continue
        node = nodes[idx]
        world = parent_mat @ glb_mesh._local_matrix(node)
        mesh_idx = node.get("mesh")
        if isinstance(mesh_idx, int) and 0 <= mesh_idx < len(meshes):
            visited_mesh_nodes = True
            mesh_obj = meshes[mesh_idx]
            p_parts: List[np.ndarray] = []
            f_parts: List[np.ndarray] = []
            base = 0
            flip_winding = float(np.linalg.det(world[:3, :3])) < 0.0
            for prim in mesh_obj.get("primitives") or []:
                attrs = prim.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                pos = np.asarray(glb_mesh.accessor_array(parsed, attrs["POSITION"]), dtype=np.float64)
                tris = glb_mesh._triangles(parsed, prim, len(pos))
                if flip_winding:
                    tris = tris[:, [0, 2, 1]]
                pos_w = pos @ world[:3, :3].T + world[:3, 3]
                # Convert glTF Y-up (x, y, z) to Blender Z-up (x, -z, y)
                pos_zup = np.column_stack([pos_w[:, 0], -pos_w[:, 2], pos_w[:, 1]])
                p_parts.append(pos_zup)
                f_parts.append(tris + base)
                base += len(pos)
            if p_parts:
                name = str(node.get("name") or mesh_obj.get("name") or f"mesh_{mesh_idx}")
                candidates.append((np.concatenate(p_parts, axis=0), np.concatenate(f_parts, axis=0), name))
        for child in reversed(node.get("children") or []):
            if isinstance(child, int):
                stack.append((child, world, chain + (idx,)))

    if not visited_mesh_nodes and meshes:
        for mesh_idx, mesh_obj in enumerate(meshes):
            p_parts = []
            f_parts = []
            base = 0
            for prim in mesh_obj.get("primitives") or []:
                attrs = prim.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                pos = np.asarray(glb_mesh.accessor_array(parsed, attrs["POSITION"]), dtype=np.float64)
                tris = glb_mesh._triangles(parsed, prim, len(pos))
                pos_zup = np.column_stack([pos[:, 0], -pos[:, 2], pos[:, 1]])
                p_parts.append(pos_zup)
                f_parts.append(tris + base)
                base += len(pos)
            if p_parts:
                name = str(mesh_obj.get("name") or f"mesh_{mesh_idx}")
                candidates.append((np.concatenate(p_parts, axis=0), np.concatenate(f_parts, axis=0), name))

    valid = [c for c in candidates if len(c[0]) >= 500 and len(c[1]) > 0]
    if not valid:
        raise ValueError("No mesh with >= 500 vertices found in target GLB")
    return max(valid, key=lambda item: len(item[0]))


# --- Numba flat AABB BVH & visibility kernels ---------------------------------

_KERNELS_LOCK = threading.Lock()
_CALL_LOCK = threading.Lock()
_SERIAL = True
_COMPILED: Dict[str, Any] = {}


def _get_bvh_kernels() -> Dict[str, Any]:
    if _COMPILED:
        return _COMPILED
    with _KERNELS_LOCK:
        if _COMPILED:
            return _COMPILED
        import numba

        @numba.njit(cache=True, fastmath=False)
        def build_bvh(t0, t1, t2):
            n_tris = t0.shape[0]
            tri_lo = np.minimum(np.minimum(t0, t1), t2)
            tri_hi = np.maximum(np.maximum(t0, t1), t2)
            tri_c = (t0 + t1 + t2) * (1.0 / 3.0)

            max_nodes = max(2 * n_tris + 4, 8)
            node_lo = np.zeros((max_nodes, 3), dtype=np.float64)
            node_hi = np.zeros((max_nodes, 3), dtype=np.float64)
            node_left = np.full(max_nodes, -1, dtype=np.int32)
            node_right = np.full(max_nodes, -1, dtype=np.int32)
            node_start = np.zeros(max_nodes, dtype=np.int32)
            node_count = np.zeros(max_nodes, dtype=np.int32)
            order = np.arange(n_tris, dtype=np.int32)

            # Explicit build stack: (node_idx, start, count)
            st_node = np.empty(128, dtype=np.int32)
            st_start = np.empty(128, dtype=np.int32)
            st_count = np.empty(128, dtype=np.int32)
            sp_top = 0
            st_node[0] = 0
            st_start[0] = 0
            st_count[0] = n_tris
            sp_top = 1
            next_free = 1

            while sp_top > 0:
                sp_top -= 1
                ni = st_node[sp_top]
                start = st_start[sp_top]
                count = st_count[sp_top]

                b_lo0, b_lo1, b_lo2 = 1e30, 1e30, 1e30
                b_hi0, b_hi1, b_hi2 = -1e30, -1e30, -1e30
                c_lo0, c_lo1, c_lo2 = 1e30, 1e30, 1e30
                c_hi0, c_hi1, c_hi2 = -1e30, -1e30, -1e30

                for k in range(start, start + count):
                    ti = order[k]
                    if tri_lo[ti, 0] < b_lo0:
                        b_lo0 = tri_lo[ti, 0]
                    if tri_lo[ti, 1] < b_lo1:
                        b_lo1 = tri_lo[ti, 1]
                    if tri_lo[ti, 2] < b_lo2:
                        b_lo2 = tri_lo[ti, 2]
                    if tri_hi[ti, 0] > b_hi0:
                        b_hi0 = tri_hi[ti, 0]
                    if tri_hi[ti, 1] > b_hi1:
                        b_hi1 = tri_hi[ti, 1]
                    if tri_hi[ti, 2] > b_hi2:
                        b_hi2 = tri_hi[ti, 2]

                    cx, cy, cz = tri_c[ti, 0], tri_c[ti, 1], tri_c[ti, 2]
                    if cx < c_lo0:
                        c_lo0 = cx
                    if cy < c_lo1:
                        c_lo1 = cy
                    if cz < c_lo2:
                        c_lo2 = cz
                    if cx > c_hi0:
                        c_hi0 = cx
                    if cy > c_hi1:
                        c_hi1 = cy
                    if cz > c_hi2:
                        c_hi2 = cz

                node_lo[ni, 0], node_lo[ni, 1], node_lo[ni, 2] = b_lo0, b_lo1, b_lo2
                node_hi[ni, 0], node_hi[ni, 1], node_hi[ni, 2] = b_hi0, b_hi1, b_hi2

                if count <= 8 or sp_top + 2 >= 126 or next_free + 2 >= max_nodes:
                    node_start[ni] = start
                    node_count[ni] = count
                    continue

                ex0 = c_hi0 - c_lo0
                ex1 = c_hi1 - c_lo1
                ex2 = c_hi2 - c_lo2
                if ex0 >= ex1 and ex0 >= ex2:
                    ax = 0
                    split = 0.5 * (c_lo0 + c_hi0)
                    span = ex0
                elif ex1 >= ex2:
                    ax = 1
                    split = 0.5 * (c_lo1 + c_hi1)
                    span = ex1
                else:
                    ax = 2
                    split = 0.5 * (c_lo2 + c_hi2)
                    span = ex2

                if span <= 1e-12:
                    mid = start + (count // 2)
                else:
                    i_l = start
                    i_r = start + count - 1
                    while i_l <= i_r:
                        while i_l <= i_r and tri_c[order[i_l], ax] < split:
                            i_l += 1
                        while i_l <= i_r and tri_c[order[i_r], ax] >= split:
                            i_r -= 1
                        if i_l < i_r:
                            tmp = order[i_l]
                            order[i_l] = order[i_r]
                            order[i_r] = tmp
                            i_l += 1
                            i_r -= 1
                    mid = i_l
                    if mid <= start or mid >= start + count:
                        mid = start + (count // 2)

                left_idx = next_free
                right_idx = next_free + 1
                next_free += 2
                node_left[ni] = left_idx
                node_right[ni] = right_idx

                st_node[sp_top] = right_idx
                st_start[sp_top] = mid
                st_count[sp_top] = start + count - mid
                sp_top += 1

                st_node[sp_top] = left_idx
                st_start[sp_top] = start
                st_count[sp_top] = mid - start
                sp_top += 1

            return (
                node_lo[:next_free],
                node_hi[:next_free],
                node_left[:next_free],
                node_right[:next_free],
                node_start[:next_free],
                node_count[:next_free],
                order,
            )

        @numba.njit(cache=True, fastmath=False)
        def aabb_hit_dist(ox, oy, oz, dx, dy, dz, max_t, b_lo, b_hi):
            tmin = 0.0
            tmax = max_t

            if abs(dx) < 1e-15:
                if ox < b_lo[0] or ox > b_hi[0]:
                    return 1e30
            else:
                inv_d = 1.0 / dx
                t1 = (b_lo[0] - ox) * inv_d
                t2 = (b_hi[0] - ox) * inv_d
                if t1 > t2:
                    t1, t2 = t2, t1
                if t1 > tmin:
                    tmin = t1
                if t2 < tmax:
                    tmax = t2
                if tmin > tmax:
                    return 1e30

            if abs(dy) < 1e-15:
                if oy < b_lo[1] or oy > b_hi[1]:
                    return 1e30
            else:
                inv_d = 1.0 / dy
                t1 = (b_lo[1] - oy) * inv_d
                t2 = (b_hi[1] - oy) * inv_d
                if t1 > t2:
                    t1, t2 = t2, t1
                if t1 > tmin:
                    tmin = t1
                if t2 < tmax:
                    tmax = t2
                if tmin > tmax:
                    return 1e30

            if abs(dz) < 1e-15:
                if oz < b_lo[2] or oz > b_hi[2]:
                    return 1e30
            else:
                inv_d = 1.0 / dz
                t1 = (b_lo[2] - oz) * inv_d
                t2 = (b_hi[2] - oz) * inv_d
                if t1 > t2:
                    t1, t2 = t2, t1
                if t1 > tmin:
                    tmin = t1
                if t2 < tmax:
                    tmax = t2
                if tmin > tmax:
                    return 1e30

            return tmin

        @numba.njit(cache=True, fastmath=False)
        def ray_tri_hit(ox, oy, oz, dx, dy, dz, max_t, a, b, c):
            e1x, e1y, e1z = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            e2x, e2y, e2z = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            hx = dy * e2z - dz * e2y
            hy = dz * e2x - dx * e2z
            hz = dx * e2y - dy * e2x
            det = e1x * hx + e1y * hy + e1z * hz
            if -1e-13 < det < 1e-13:
                return -1.0
            inv_det = 1.0 / det
            sx, sy, sz = ox - a[0], oy - a[1], oz - a[2]
            u = (sx * hx + sy * hy + sz * hz) * inv_det
            if u < -1e-7 or u > 1.0 + 1e-7:
                return -1.0
            qx = sy * e1z - sz * e1y
            qy = sz * e1x - sx * e1z
            qz = sx * e1y - sy * e1x
            v = (dx * qx + dy * qy + dz * qz) * inv_det
            if v < -1e-7 or u + v > 1.0 + 1e-7:
                return -1.0
            t = (e2x * qx + e2y * qy + e2z * qz) * inv_det
            if 1e-7 < t <= max_t:
                return t
            return -1.0

        @numba.njit(cache=True, fastmath=False)
        def bvh_any_hit(
            ox, oy, oz, dx, dy, dz, max_t, skip_ti,
            t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
        ):
            stack = np.empty(128, dtype=np.int32)
            sp_top = 0
            if aabb_hit_dist(ox, oy, oz, dx, dy, dz, max_t, node_lo[0], node_hi[0]) > max_t:
                return False
            stack[0] = 0
            sp_top = 1
            while sp_top > 0:
                sp_top -= 1
                ni = stack[sp_top]
                left = node_left[ni]
                if left < 0:
                    s0 = node_start[ni]
                    c0 = node_count[ni]
                    for k in range(s0, s0 + c0):
                        ti = order[k]
                        if ti == skip_ti:
                            continue
                        if ray_tri_hit(ox, oy, oz, dx, dy, dz, max_t, t0[ti], t1[ti], t2[ti]) > 0.0:
                            return True
                else:
                    right = node_right[ni]
                    dl = aabb_hit_dist(ox, oy, oz, dx, dy, dz, max_t, node_lo[left], node_hi[left])
                    dr = aabb_hit_dist(ox, oy, oz, dx, dy, dz, max_t, node_lo[right], node_hi[right])
                    if dl <= max_t and dr <= max_t:
                        if dl < dr:
                            stack[sp_top] = right
                            stack[sp_top + 1] = left
                        else:
                            stack[sp_top] = left
                            stack[sp_top + 1] = right
                        sp_top += 2
                    elif dl <= max_t:
                        stack[sp_top] = left
                        sp_top += 1
                    elif dr <= max_t:
                        stack[sp_top] = right
                        sp_top += 1
            return False

        @numba.njit(cache=True, fastmath=False)
        def bvh_closest_tri(
            ox, oy, oz, dx, dy, dz, max_t,
            t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
        ):
            best_t = max_t
            best_ti = -1
            if aabb_hit_dist(ox, oy, oz, dx, dy, dz, best_t, node_lo[0], node_hi[0]) > best_t:
                return -1
            stack = np.empty(128, dtype=np.int32)
            stack[0] = 0
            sp_top = 1
            while sp_top > 0:
                sp_top -= 1
                ni = stack[sp_top]
                if aabb_hit_dist(ox, oy, oz, dx, dy, dz, best_t, node_lo[ni], node_hi[ni]) > best_t:
                    continue
                left = node_left[ni]
                if left < 0:
                    s0 = node_start[ni]
                    c0 = node_count[ni]
                    for k in range(s0, s0 + c0):
                        ti = order[k]
                        th = ray_tri_hit(ox, oy, oz, dx, dy, dz, best_t, t0[ti], t1[ti], t2[ti])
                        if th > 0.0 and th < best_t:
                            best_t = th
                            best_ti = ti
                else:
                    right = node_right[ni]
                    dl = aabb_hit_dist(ox, oy, oz, dx, dy, dz, best_t, node_lo[left], node_hi[left])
                    dr = aabb_hit_dist(ox, oy, oz, dx, dy, dz, best_t, node_lo[right], node_hi[right])
                    if dl <= best_t and dr <= best_t:
                        if dl < dr:
                            stack[sp_top] = right
                            stack[sp_top + 1] = left
                        else:
                            stack[sp_top] = left
                            stack[sp_top + 1] = right
                        sp_top += 2
                    elif dl <= best_t:
                        stack[sp_top] = left
                        sp_top += 1
                    elif dr <= best_t:
                        stack[sp_top] = right
                        sp_top += 1
            return best_ti

        @numba.njit(parallel=True, cache=True, fastmath=False)
        def filter_outer_faces(
            t0, t1, t2, hdirs,
            node_lo, node_hi, node_left, node_right, node_start, node_count, order,
        ):
            n_tris = t0.shape[0]
            n_rays = hdirs.shape[0]
            status = np.zeros(n_tris, dtype=np.int8)  # 0=drop, 1=keep, 2=keep_flipped
            areas = np.zeros(n_tris, dtype=np.float64)
            normals = np.zeros((n_tris, 3), dtype=np.float64)

            for fi in numba.prange(n_tris):
                a = t0[fi]
                b = t1[fi]
                c = t2[fi]
                e1x, e1y, e1z = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                e2x, e2y, e2z = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                fnx = e1y * e2z - e1z * e2y
                fny = e1z * e2x - e1x * e2z
                fnz = e1x * e2y - e1y * e2x
                dbl_a = math.sqrt(fnx * fnx + fny * fny + fnz * fnz)
                area = 0.5 * dbl_a
                areas[fi] = area
                if area < 1e-10 or dbl_a < 1e-12:
                    continue

                nx, ny, nz = fnx / dbl_a, fny / dbl_a, fnz / dbl_a
                normals[fi, 0], normals[fi, 1], normals[fi, 2] = nx, ny, nz
                cx = (a[0] + b[0] + c[0]) * (1.0 / 3.0)
                cy = (a[1] + b[1] + c[1]) * (1.0 / 3.0)
                cz = (a[2] + b[2] + c[2]) * (1.0 / 3.0)

                if abs(nz) < 0.9:
                    ux, uy, uz = 0.0, 0.0, 1.0
                else:
                    ux, uy, uz = 1.0, 0.0, 0.0
                tx = ny * uz - nz * uy
                ty = nz * ux - nx * uz
                tz = nx * uy - ny * ux
                tn = math.sqrt(tx * tx + ty * ty + tz * tz)
                if tn < 1e-12:
                    continue
                tx, ty, tz = tx / tn, ty / tn, tz / tn
                bx = ny * tz - nz * ty
                by = nz * tx - nx * tz
                bz = nx * ty - ny * tx

                ox = cx + nx * 0.0004
                oy = cy + ny * 0.0004
                oz = cz + nz * 0.0004
                esc = 0
                for r in range(n_rays):
                    hx, hy, hz = hdirs[r, 0], hdirs[r, 1], hdirs[r, 2]
                    dx = tx * hx + bx * hy + nx * hz
                    dy = ty * hx + by * hy + ny * hz
                    dz = tz * hx + bz * hy + nz * hz
                    if not bvh_any_hit(
                        ox, oy, oz, dx, dy, dz, 3.0, fi,
                        t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
                    ):
                        esc += 1
                        if esc >= 2:
                            break
                if esc >= 2:
                    status[fi] = 1
                else:
                    ox2 = cx - nx * 0.0004
                    oy2 = cy - ny * 0.0004
                    oz2 = cz - nz * 0.0004
                    esc2 = 0
                    for r in range(n_rays):
                        hx, hy, hz = hdirs[r, 0], hdirs[r, 1], hdirs[r, 2]
                        dx = -(tx * hx + bx * hy + nx * hz)
                        dy = -(ty * hx + by * hy + ny * hz)
                        dz = -(tz * hx + bz * hy + nz * hz)
                        if not bvh_any_hit(
                            ox2, oy2, oz2, dx, dy, dz, 3.0, fi,
                            t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
                        ):
                            esc2 += 1
                            if esc2 >= 8:
                                break
                    if esc2 >= 8:
                        status[fi] = 2
                        normals[fi, 0], normals[fi, 1], normals[fi, 2] = -nx, -ny, -nz
            return status, areas, normals

        @numba.njit(parallel=True, cache=True, fastmath=False)
        def eval_ortho_recall(
            origins, dirs, kept_flag,
            t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
        ):
            n_q = origins.shape[0]
            hit_flags = np.zeros(n_q, dtype=np.int8)
            for qi in numba.prange(n_q):
                ti = bvh_closest_tri(
                    origins[qi, 0], origins[qi, 1], origins[qi, 2],
                    dirs[qi, 0], dirs[qi, 1], dirs[qi, 2], 4.0,
                    t0, t1, t2, node_lo, node_hi, node_left, node_right, node_start, node_count, order,
                )
                if ti >= 0:
                    hit_flags[qi] = 2 if kept_flag[ti] else 1
            return hit_flags

        _COMPILED["build_bvh"] = build_bvh
        _COMPILED["filter_outer_faces"] = filter_outer_faces
        _COMPILED["eval_ortho_recall"] = eval_ortho_recall
        return _COMPILED


def _run_parallel_numba(fn, *args):
    global _SERIAL
    import numba

    numba.set_num_threads(min(fit_kernels.threads(), numba.config.NUMBA_NUM_THREADS))
    if not _SERIAL:
        return fn(*args)
    with _CALL_LOCK:
        out = fn(*args)
        _SERIAL = numba.threading_layer() == "workqueue"
    return out


def prepare_target(
    unrigged_glb: Union[str, Path, bytes],
    height_m: float,
    *,
    n_samples: int = 250_000,
) -> PreparedTarget:
    """Normalize and outer-skin-filter an unrigged character GLB."""
    t_wall0 = time.perf_counter()
    height_m = float(height_m)
    if not math.isfinite(height_m) or height_m <= 0.0:
        raise ValueError(f"height_m must be positive and finite, got {height_m!r}")
    if isinstance(unrigged_glb, (bytes, bytearray)):
        glb_bytes = bytes(unrigged_glb)
        src_name = "<bytes>"
    else:
        src_path = Path(unrigged_glb)
        glb_bytes = src_path.read_bytes()
        src_name = src_path.name

    v_raw, f_raw, mesh_name = _extract_unrigged_mesh_zup(glb_bytes)
    lo_raw = v_raw.min(axis=0)
    hi_raw = v_raw.max(axis=0)
    raw_height = float(hi_raw[2] - lo_raw[2])
    if raw_height <= 1e-6:
        raise ValueError(f"Degenerate vertical extent {raw_height} in {src_name}")

    scale = height_m / raw_height
    v_scaled = v_raw * scale
    lo_sc = v_scaled.min(axis=0)
    hi_sc = v_scaled.max(axis=0)
    shift = np.array(
        [-0.5 * (lo_sc[0] + hi_sc[0]), -0.5 * (lo_sc[1] + hi_sc[1]), -lo_sc[2]],
        dtype=np.float64,
    )
    v_norm = np.ascontiguousarray(v_scaled + shift[None, :], dtype=np.float64)
    lo_after = v_norm.min(axis=0)
    hi_after = v_norm.max(axis=0)

    t0 = np.ascontiguousarray(v_norm[f_raw[:, 0]], dtype=np.float64)
    t1 = np.ascontiguousarray(v_norm[f_raw[:, 1]], dtype=np.float64)
    t2 = np.ascontiguousarray(v_norm[f_raw[:, 2]], dtype=np.float64)

    kernels = _get_bvh_kernels()
    bvh_arrays = kernels["build_bvh"](t0, t1, t2)
    status, all_areas, all_normals = _run_parallel_numba(
        kernels["filter_outer_faces"], t0, t1, t2, _HEMI_32, *bvh_arrays
    )

    total_area = float(all_areas.sum())
    kept_mask = status > 0
    kept_indices = np.where(kept_mask)[0]
    if len(kept_indices) == 0:
        raise ValueError(f"Outer-skin visibility filter kept 0 faces in {src_name}")

    flipped_mask = status == 2
    flipped_rescued = int(flipped_mask.sum())
    dropped_area = float(all_areas[(status == 0) & (all_areas >= 1e-10)].sum())

    # 4-direction orthographic outer-recall check
    step = 0.015
    ortho_origins: List[np.ndarray] = []
    ortho_dirs: List[np.ndarray] = []
    axes = (
        ((0.0, 1.0, 0.0), 0, 2, float(lo_after[1] - 0.5)),
        ((0.0, -1.0, 0.0), 0, 2, float(hi_after[1] + 0.5)),
        ((1.0, 0.0, 0.0), 1, 2, float(lo_after[0] - 0.5)),
        ((-1.0, 0.0, 0.0), 1, 2, float(hi_after[0] + 0.5)),
    )
    for dvec, uax, vax, wpos in axes:
        us = np.arange(lo_after[uax], hi_after[uax], step)
        vs = np.arange(lo_after[vax], hi_after[vax], step)
        if len(us) == 0 or len(vs) == 0:
            continue
        uu, vv = np.meshgrid(us, vs, indexing="ij")
        pts = np.zeros((uu.size, 3), dtype=np.float64)
        pts[:, uax] = uu.ravel()
        pts[:, vax] = vv.ravel()
        pts[:, 3 - uax - vax] = wpos
        ortho_origins.append(pts)
        ortho_dirs.append(np.broadcast_to(np.array(dvec, dtype=np.float64), pts.shape).copy())

    if ortho_origins:
        origins_arr = np.ascontiguousarray(np.concatenate(ortho_origins, axis=0), dtype=np.float64)
        dirs_arr = np.ascontiguousarray(np.concatenate(ortho_dirs, axis=0), dtype=np.float64)
        hit_flags = _run_parallel_numba(
            kernels["eval_ortho_recall"], origins_arr, dirs_arr, kept_mask, t0, t1, t2, *bvh_arrays
        )
        hits_total = int((hit_flags > 0).sum())
        hits_kept = int((hit_flags == 2).sum())
    else:
        hits_total, hits_kept = 0, 0
    recall = hits_kept / max(hits_total, 1)

    # Assemble kept outer triangles with consistent outward winding
    k_kept = len(kept_indices)
    f_pos = np.empty((k_kept, 3, 3), dtype=np.float64)
    f_pos[:, 0] = t0[kept_indices]
    f_pos[:, 1] = t1[kept_indices]
    f_pos[:, 2] = t2[kept_indices]
    flp_sub = status[kept_indices] == 2
    if flp_sub.any():
        tmp_c = f_pos[flp_sub, 1].copy()
        f_pos[flp_sub, 1] = f_pos[flp_sub, 2]
        f_pos[flp_sub, 2] = tmp_c
    f_nrm = np.ascontiguousarray(all_normals[kept_indices], dtype=np.float64)
    kept_areas = np.ascontiguousarray(all_areas[kept_indices], dtype=np.float64)
    kept_area_sum = float(kept_areas.sum())

    # Weld outer vertices at 0.05 mm quantization grid
    flat_p = f_pos.reshape(-1, 3)
    quant = np.round(flat_p * 20000.0).astype(np.int64)
    _, uniq_first_idx, inv = np.unique(quant, axis=0, return_index=True, return_inverse=True)
    p_tgt = np.ascontiguousarray(flat_p[uniq_first_idx], dtype=np.float64)
    f_tgt = np.ascontiguousarray(inv.reshape(k_kept, 3), dtype=np.int64)
    n_uniq = len(p_tgt)

    area_w_n = f_nrm * kept_areas[:, None]
    vn = np.zeros((n_uniq, 3), dtype=np.float64)
    for c in range(3):
        np.add.at(vn, f_tgt[:, c], area_w_n)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    f_vn = vn[f_tgt]
    for c in range(3):
        bad = np.sum(f_vn[:, c] * f_nrm, axis=1) < 0.5
        f_vn[bad, c] = f_nrm[bad]

    rng = np.random.default_rng(42)
    probs = kept_areas / kept_area_sum
    pick = rng.choice(k_kept, size=n_samples, replace=True, p=probs)
    r1 = np.sqrt(rng.random(n_samples))
    r2 = rng.random(n_samples)
    b0 = 1.0 - r1
    b1 = r1 * (1.0 - r2)
    b2 = r1 * r2
    sv = np.ascontiguousarray(
        b0[:, None] * f_pos[pick, 0] + b1[:, None] * f_pos[pick, 1] + b2[:, None] * f_pos[pick, 2],
        dtype=np.float64,
    )
    sn = b0[:, None] * f_vn[pick, 0] + b1[:, None] * f_vn[pick, 1] + b2[:, None] * f_vn[pick, 2]
    sn /= np.maximum(np.linalg.norm(sn, axis=1, keepdims=True), 1e-12)
    sn = np.ascontiguousarray(sn, dtype=np.float64)

    wall_s = round(time.perf_counter() - t_wall0, 3)
    meta: Dict[str, Any] = {
        "source_file": src_name,
        "selected_mesh": mesh_name,
        "target_height_m": round(height_m, 5),
        "raw_bbox_min_m": [round(float(x), 5) for x in lo_raw],
        "raw_bbox_max_m": [round(float(x), 5) for x in hi_raw],
        "scale_applied": round(float(scale), 6),
        "shift_applied_m": [round(float(x), 6) for x in shift],
        "norm_bbox_min_m": [round(float(x), 5) for x in lo_after],
        "norm_bbox_max_m": [round(float(x), 5) for x in hi_after],
        "total_tris": int(len(f_raw)),
        "kept_outer_tris": int(k_kept),
        "welded_outer_verts": int(n_uniq),
        "total_area_m2": round(total_area, 4),
        "kept_area_m2": round(kept_area_sum, 4),
        "dropped_inner_area_m2": round(dropped_area, 5),
        "dropped_inner_area_pct": round(100.0 * dropped_area / max(total_area, 1e-12), 4),
        "is_double_walled": bool(dropped_area / max(total_area, 1e-12) > 0.05),
        "flipped_rescued_tris": flipped_rescued,
        "outer_recall": round(float(recall), 5),
        "outer_recall_hits": [hits_kept, hits_total],
        "n_samples": int(n_samples),
        "wall_time_s": wall_s,
    }
    return PreparedTarget(
        P_tgt=p_tgt,
        F_tgt=f_tgt,
        P_vn=vn,
        F_nrm=f_nrm,
        F_area=kept_areas,
        SV=sv,
        SN=sn,
        target_height_m=height_m,
        scale=scale,
        shift=shift,
        meta=meta,
    )
