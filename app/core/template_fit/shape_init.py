"""Pure-NumPy Anny shape-space + pose initialization (Step 2 of Template-Fit).

Evaluates and optimizes the exported CC0 MakeHuman/Anny shape basis
(``shape_basis.npz`` + ``subdiv.npz``) using analytical vector-Jacobian
products and 4-stage Adam optimization — with zero PyTorch dependency — then
projects the posed closed cage directly onto the 50,122-vertex frozen template
via the exact Catmull-Clark limit matrix ``S_cc`` and extracts the initial
52-joint Mixamo pose rotations via weighted Kabsch registration.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import threading
import time
from typing import Any, Dict, List, Mapping, Tuple

import numpy as np
import scipy.sparse as sp

from app.core import body_templates as bt
from app.core import fit_kernels
from app.core.template_fit.prepare import PreparedTarget

REFRESH_ITERS = 10


@dataclass(frozen=True)
class ShapeInitResult:
    """Output of the pure-NumPy shape-space initialization and Kabsch pose fit."""

    X_init: np.ndarray          # (50122, 3) float64 raw Catmull-Clark limit surface
    X_init_fixed: np.ndarray    # (50122, 3) float64 SI-relaxed ARAP starting surface
    R_pose: np.ndarray          # (52, 3, 3) float64 per-Mixamo-bone Kabsch rotations
    root_shift: np.ndarray      # (3,) float64 root Hips translation offset
    scale_height: float         # height_m / template_height_m
    phenotypes: Dict[str, float]
    meta: Dict[str, Any]


# --- Numba kernels for point-to-triangle correspondence & SI detection --------

_KERNELS_LOCK = threading.Lock()
_CALL_LOCK = threading.Lock()
_SERIAL = True
_COMPILED: Dict[str, Any] = {}


def _get_kernels() -> Dict[str, Any]:
    if _COMPILED:
        return _COMPILED
    with _KERNELS_LOCK:
        if _COMPILED:
            return _COMPILED
        import numba

        @numba.njit(parallel=True, cache=True, fastmath=False)
        def closest_point_and_normal(Q, P, P_vn, F, cand_tri_idx):
            n = Q.shape[0]
            k_cand = cand_tri_idx.shape[1]
            out_q = np.empty((n, 3), dtype=np.float64)
            out_n = np.empty((n, 3), dtype=np.float64)
            out_d = np.empty(n, dtype=np.float64)
            eps = 1e-30

            for i in numba.prange(n):
                px, py, pz = Q[i, 0], Q[i, 1], Q[i, 2]
                best_d2 = 1e30
                bx_q, by_q, bz_q = px, py, pz
                bnx, bny, bnz = 0.0, -1.0, 0.0

                for j in range(k_cand):
                    ti = cand_tri_idx[i, j]
                    ia, ib, ic = F[ti, 0], F[ti, 1], F[ti, 2]
                    ax, ay, az = P[ia, 0], P[ia, 1], P[ia, 2]
                    bx, by, bz = P[ib, 0], P[ib, 1], P[ib, 2]
                    cx, cy, cz = P[ic, 0], P[ic, 1], P[ic, 2]

                    abx, aby, abz = bx - ax, by - ay, bz - az
                    acx, acy, acz = cx - ax, cy - ay, cz - az
                    apx, apy, apz = px - ax, py - ay, pz - az
                    d1 = abx * apx + aby * apy + abz * apz
                    d2 = acx * apx + acy * apy + acz * apz
                    bpx, bpy, bpz = px - bx, py - by, pz - bz
                    d3 = abx * bpx + aby * bpy + abz * bpz
                    d4 = acx * bpx + acy * bpy + acz * bpz
                    cpx, cpy, cpz = px - cx, py - cy, pz - cz
                    d5 = abx * cpx + aby * cpy + abz * cpz
                    d6 = acx * cpx + acy * cpy + acz * cpz
                    va = d3 * d6 - d5 * d4
                    vb = d5 * d2 - d1 * d6
                    vc = d1 * d4 - d3 * d2

                    if d1 <= 0.0 and d2 <= 0.0:
                        u, v, w = 1.0, 0.0, 0.0
                    elif d3 >= 0.0 and d4 <= d3:
                        u, v, w = 0.0, 1.0, 0.0
                    elif d6 >= 0.0 and d5 <= d6:
                        u, v, w = 0.0, 0.0, 1.0
                    elif vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
                        v = min(max(d1 / max(abx * abx + aby * aby + abz * abz, eps), 0.0), 1.0)
                        u, w = 1.0 - v, 0.0
                    elif vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
                        w = min(max(d2 / max(acx * acx + acy * acy + acz * acz, eps), 0.0), 1.0)
                        u, v = 1.0 - w, 0.0
                    elif va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
                        ex, ey, ez = cx - bx, cy - by, cz - bz
                        w = min(max((bpx * ex + bpy * ey + bpz * ez) / max(ex * ex + ey * ey + ez * ez, eps), 0.0), 1.0)
                        u, v = 0.0, 1.0 - w
                    else:
                        den = va + vb + vc
                        if abs(den) <= eps:
                            u, v, w = 1.0, 0.0, 0.0
                        else:
                            v = vb / den
                            w = vc / den
                            u = 1.0 - v - w

                    qx = u * ax + v * bx + w * cx
                    qy = u * ay + v * by + w * cy
                    qz = u * az + v * bz + w * cz
                    dx, dy, dz = px - qx, py - qy, pz - qz
                    d2_cur = dx * dx + dy * dy + dz * dz
                    if d2_cur < best_d2:
                        best_d2 = d2_cur
                        bx_q, by_q, bz_q = qx, qy, qz
                        nx = u * P_vn[ia, 0] + v * P_vn[ib, 0] + w * P_vn[ic, 0]
                        ny = u * P_vn[ia, 1] + v * P_vn[ib, 1] + w * P_vn[ic, 1]
                        nz = u * P_vn[ia, 2] + v * P_vn[ib, 2] + w * P_vn[ic, 2]
                        nn = math.sqrt(nx * nx + ny * ny + nz * nz)
                        if nn > 1e-12:
                            bnx, bny, bnz = nx / nn, ny / nn, nz / nn

                out_q[i, 0], out_q[i, 1], out_q[i, 2] = bx_q, by_q, bz_q
                out_n[i, 0], out_n[i, 1], out_n[i, 2] = bnx, bny, bnz
                out_d[i] = math.sqrt(best_d2)
            return out_q, out_n, out_d

        @numba.njit(cache=True, fastmath=False)
        def seg_pierces_tri(p0, p1, a, b, c):
            eps = 1e-11
            dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            e1x, e1y, e1z = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            e2x, e2y, e2z = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            hx = dy * e2z - dz * e2y
            hy = dz * e2x - dx * e2z
            hz = dx * e2y - dy * e2x
            det = e1x * hx + e1y * hy + e1z * hz
            if -eps < det < eps:
                return False
            inv_det = 1.0 / det
            sx, sy, sz = p0[0] - a[0], p0[1] - a[1], p0[2] - a[2]
            u = (sx * hx + sy * hy + sz * hz) * inv_det
            if u <= 1e-7 or u >= 1.0 - 1e-7:
                return False
            qx = sy * e1z - sz * e1y
            qy = sz * e1x - sx * e1z
            qz = sx * e1y - sy * e1x
            v = (dx * qx + dy * qy + dz * qz) * inv_det
            if v <= 1e-7 or u + v >= 1.0 - 1e-7:
                return False
            t = (e2x * qx + e2y * qy + e2z * qz) * inv_det
            return 1e-7 < t < 1.0 - 1e-7

        @numba.njit(parallel=True, cache=True, fastmath=False)
        def sweep_self_intersections(V, F, order, lo, hi):
            # ``lo`` / ``hi`` are the triangle boxes in ``order`` (ascending lower z). A pair is tested once, by its
            # member with the lower z; both are marked. Concurrent writes only ever store the same 1.
            n_f = F.shape[0]
            hit_tri = np.zeros(n_f, dtype=np.uint8)
            for s in numba.prange(n_f):
                i = order[s]
                i0, i1, i2 = F[i, 0], F[i, 1], F[i, 2]
                a0, a1, a2 = V[i0], V[i1], V[i2]
                lo0, hi0, lo1, hi1, hi2 = lo[s, 0], hi[s, 0], lo[s, 1], hi[s, 1], hi[s, 2]
                for t in range(s + 1, n_f):
                    if lo[t, 2] > hi2:
                        break
                    if hi[t, 0] < lo0 or lo[t, 0] > hi0 or hi[t, 1] < lo1 or lo[t, 1] > hi1:
                        continue
                    j = order[t]
                    if hit_tri[i] and hit_tri[j]:
                        continue
                    j0, j1, j2 = F[j, 0], F[j, 1], F[j, 2]
                    if (
                        i0 == j0 or i0 == j1 or i0 == j2
                        or i1 == j0 or i1 == j1 or i1 == j2
                        or i2 == j0 or i2 == j1 or i2 == j2
                    ):
                        continue
                    b0, b1, b2 = V[j0], V[j1], V[j2]
                    if (
                        seg_pierces_tri(a0, a1, b0, b1, b2)
                        or seg_pierces_tri(a1, a2, b0, b1, b2)
                        or seg_pierces_tri(a2, a0, b0, b1, b2)
                        or seg_pierces_tri(b0, b1, a0, a1, a2)
                        or seg_pierces_tri(b1, b2, a0, a1, a2)
                        or seg_pierces_tri(b2, b0, a0, a1, a2)
                    ):
                        hit_tri[i] = 1
                        hit_tri[j] = 1
            return hit_tri

        @numba.njit(parallel=True, cache=True, fastmath=False)
        def sweep_active_self_intersections(V, F, order, lo, hi, active, max_z):
            # Only pairs with at least one ``active`` triangle (positions into ``order``): each active one looks both
            # ways along z, downwards as far as the tallest box can reach.
            n_f = F.shape[0]
            hit_tri = np.zeros(n_f, dtype=np.uint8)
            for k in numba.prange(active.shape[0]):
                s = active[k]
                i = order[s]
                i0, i1, i2 = F[i, 0], F[i, 1], F[i, 2]
                a0, a1, a2 = V[i0], V[i1], V[i2]
                lo0, hi0, lo1, hi1, lo2, hi2 = lo[s, 0], hi[s, 0], lo[s, 1], hi[s, 1], lo[s, 2], hi[s, 2]
                first = s
                while first > 0 and lo[first - 1, 2] >= lo2 - max_z:
                    first -= 1
                for t in range(first, n_f):
                    if lo[t, 2] > hi2:
                        break
                    if t == s or hi[t, 2] < lo2:
                        continue
                    if hi[t, 0] < lo0 or lo[t, 0] > hi0 or hi[t, 1] < lo1 or lo[t, 1] > hi1:
                        continue
                    j = order[t]
                    if hit_tri[i] and hit_tri[j]:
                        continue
                    j0, j1, j2 = F[j, 0], F[j, 1], F[j, 2]
                    if (
                        i0 == j0 or i0 == j1 or i0 == j2
                        or i1 == j0 or i1 == j1 or i1 == j2
                        or i2 == j0 or i2 == j1 or i2 == j2
                    ):
                        continue
                    b0, b1, b2 = V[j0], V[j1], V[j2]
                    if (
                        seg_pierces_tri(a0, a1, b0, b1, b2)
                        or seg_pierces_tri(a1, a2, b0, b1, b2)
                        or seg_pierces_tri(a2, a0, b0, b1, b2)
                        or seg_pierces_tri(b0, b1, a0, a1, a2)
                        or seg_pierces_tri(b1, b2, a0, a1, a2)
                        or seg_pierces_tri(b2, b0, a0, a1, a2)
                    ):
                        hit_tri[i] = 1
                        hit_tri[j] = 1
            return hit_tri

        @numba.njit(cache=True, fastmath=False)
        def body_normals_vjp(F, e1, e2, nb, n_len, g_nb, g_xb):
            n, m = nb.shape[0], F.shape[0]
            g_n = np.zeros((n, 3), dtype=np.float64)
            for i in range(n):
                if n_len[i, 0] > 1e-12:
                    dot = g_nb[i, 0] * nb[i, 0] + g_nb[i, 1] * nb[i, 1] + g_nb[i, 2] * nb[i, 2]
                    for c in range(3):
                        g_n[i, c] = (g_nb[i, c] - nb[i, c] * dot) / n_len[i, 0]
            for f in range(m):
                i0, i1, i2 = F[f, 0], F[f, 1], F[f, 2]
                gx = g_n[i0, 0] + g_n[i1, 0] + g_n[i2, 0]
                gy = g_n[i0, 1] + g_n[i1, 1] + g_n[i2, 1]
                gz = g_n[i0, 2] + g_n[i1, 2] + g_n[i2, 2]
                ax = e2[f, 1] * gz - e2[f, 2] * gy
                ay = e2[f, 2] * gx - e2[f, 0] * gz
                az = e2[f, 0] * gy - e2[f, 1] * gx
                bx = gy * e1[f, 2] - gz * e1[f, 1]
                by = gz * e1[f, 0] - gx * e1[f, 2]
                bz = gx * e1[f, 1] - gy * e1[f, 0]
                g_xb[i1, 0] += ax
                g_xb[i1, 1] += ay
                g_xb[i1, 2] += az
                g_xb[i2, 0] += bx
                g_xb[i2, 1] += by
                g_xb[i2, 2] += bz
                g_xb[i0, 0] -= ax + bx
                g_xb[i0, 1] -= ay + by
                g_xb[i0, 2] -= az + bz

        @numba.njit(cache=True, fastmath=False)
        def lbs_vjp(blend, vr, g_vp):
            # Gradients of v' = B[:, :3] v + B[:, 3] on v and on the twelve entries of B, per vertex.
            n = vr.shape[0]
            g_vr = np.empty((n, 3), dtype=np.float64)
            m_v = np.empty((n, 12), dtype=np.float64)
            for i in range(n):
                for c in range(3):
                    g_vr[i, c] = (blend[i, 0, c] * g_vp[i, 0] + blend[i, 1, c] * g_vp[i, 1] + blend[i, 2, c] * g_vp[i, 2])
                    for d in range(3):
                        m_v[i, 4 * c + d] = g_vp[i, c] * vr[i, d]
                    m_v[i, 4 * c + 3] = g_vp[i, c]
            return g_vr, m_v

        @numba.njit(cache=True, fastmath=False)
        def fk_vjp(parents, T_all, A_all, R_loc, bh, g_T):
            # Reverse sweep over the bone tree; ``g_T`` (b, 4, 4) is accumulated in place.
            b = parents.shape[0]
            g_R = np.zeros((b, 3, 3), dtype=np.float64)
            g_bh = np.zeros((b, 3), dtype=np.float64)
            g_A = np.zeros((4, 4), dtype=np.float64)
            for bi in range(b - 1, -1, -1):
                p = parents[bi]
                if p < 0:
                    g_A[:] = g_T[bi]
                else:
                    for r in range(4):
                        for c in range(4):
                            acc_a, acc_t = 0.0, 0.0
                            for k in range(4):
                                acc_a += T_all[p, k, r] * g_T[bi, k, c]
                                acc_t += g_T[bi, r, k] * A_all[bi, c, k]
                            g_A[r, c] = acc_a
                            g_T[p, r, c] += acc_t
                for r in range(3):
                    acc = 0.0
                    for c in range(3):
                        g_R[bi, r, c] = g_A[r, c] - g_A[r, 3] * bh[bi, c]
                        acc += R_loc[bi, c, r] * g_A[c, 3]
                    g_bh[bi, r] = g_A[r, 3] - acc
            return g_R, g_bh

        @numba.njit(cache=True, fastmath=False)
        def add_rows_at(out, idx, vals):
            for i in range(idx.shape[0]):
                r = idx[i]
                for c in range(vals.shape[1]):
                    out[r, c] += vals[i, c]

        @numba.njit(cache=True, fastmath=False)
        def body_normals(P, F):
            m = F.shape[0]
            e1 = np.empty((m, 3), dtype=np.float64)
            e2 = np.empty((m, 3), dtype=np.float64)
            fn = np.empty((m, 3), dtype=np.float64)
            for f in range(m):
                for c in range(3):
                    e1[f, c] = P[F[f, 1], c] - P[F[f, 0], c]
                    e2[f, c] = P[F[f, 2], c] - P[F[f, 0], c]
                fn[f, 0] = e1[f, 1] * e2[f, 2] - e1[f, 2] * e2[f, 1]
                fn[f, 1] = e1[f, 2] * e2[f, 0] - e1[f, 0] * e2[f, 2]
                fn[f, 2] = e1[f, 0] * e2[f, 1] - e1[f, 1] * e2[f, 0]
            n_raw = np.zeros_like(P)
            for k in range(3):
                for f in range(m):
                    for c in range(3):
                        n_raw[F[f, k], c] += fn[f, c]
            return e1, e2, n_raw

        @numba.njit(cache=True, fastmath=False)
        def surface_loss(xb, nb, pt1, nt1, w1, sv_sub, i2, w2, s_n2, s_p2):
            # Geman-McClure point-to-plane + 0.2 point-to-point, both directions; gradients on positions and normals.
            g_xb = np.empty_like(xb)
            g_nb = np.zeros_like(nb)
            l1 = 0.0
            for i in range(xb.shape[0]):
                dx, dy, dz = xb[i, 0] - pt1[i, 0], xb[i, 1] - pt1[i, 1], xb[i, 2] - pt1[i, 2]
                r = dx * nt1[i, 0] + dy * nt1[i, 1] + dz * nt1[i, 2]
                r_sq = r * r
                d_sq = dx * dx + dy * dy + dz * dz
                l1 += (r_sq / (r_sq + s_n2) + 0.20 * (d_sq / (d_sq + s_p2))) * w1[i]
                a = w1[i] * (2.0 * r * s_n2 / ((r_sq + s_n2) ** 2))
                b = w1[i] * (0.20 * 2.0 * s_p2 / ((d_sq + s_p2) ** 2))
                g_xb[i, 0] = a * nt1[i, 0] + b * dx
                g_xb[i, 1] = a * nt1[i, 1] + b * dy
                g_xb[i, 2] = a * nt1[i, 2] + b * dz
            l2 = 0.0
            for i in range(sv_sub.shape[0]):
                if w2[i] == 0.0:
                    continue
                v = i2[i]
                dx, dy, dz = sv_sub[i, 0] - xb[v, 0], sv_sub[i, 1] - xb[v, 1], sv_sub[i, 2] - xb[v, 2]
                r = dx * nb[v, 0] + dy * nb[v, 1] + dz * nb[v, 2]
                r_sq = r * r
                d_sq = dx * dx + dy * dy + dz * dz
                l2 += (r_sq / (r_sq + s_n2) + 0.20 * (d_sq / (d_sq + s_p2))) * w2[i]
                a = w2[i] * (2.0 * r * s_n2 / ((r_sq + s_n2) ** 2))
                b = w2[i] * (0.20 * 2.0 * s_p2 / ((d_sq + s_p2) ** 2))
                g_xb[v, 0] -= a * nb[v, 0] + b * dx
                g_xb[v, 1] -= a * nb[v, 1] + b * dy
                g_xb[v, 2] -= a * nb[v, 2] + b * dz
                g_nb[v, 0] += a * dx
                g_nb[v, 1] += a * dy
                g_nb[v, 2] += a * dz
            return l1, l2, g_xb, g_nb

        _COMPILED["sweep_active_self_intersections"] = sweep_active_self_intersections
        _COMPILED["body_normals_vjp"] = body_normals_vjp
        _COMPILED["lbs_vjp"] = lbs_vjp
        _COMPILED["fk_vjp"] = fk_vjp
        _COMPILED["add_rows_at"] = add_rows_at
        _COMPILED["body_normals"] = body_normals
        _COMPILED["surface_loss"] = surface_loss
        _COMPILED["closest_point_and_normal"] = closest_point_and_normal
        _COMPILED["sweep_self_intersections"] = sweep_self_intersections
        return _COMPILED


def run_parallel_kernel(name: str, *args):
    global _SERIAL
    import numba

    fn = _get_kernels()[name]
    numba.set_num_threads(min(fit_kernels.threads(), numba.config.NUMBA_NUM_THREADS))
    if not _SERIAL:
        return fn(*args)
    with _CALL_LOCK:
        out = fn(*args)
        _SERIAL = numba.threading_layer() == "workqueue"
    return out


def add_at(out: np.ndarray, idx: np.ndarray, vals: np.ndarray) -> None:
    """``np.add.at(out, idx, vals)`` for row indices — same order, same bits, some 30 times faster. ``out`` is a
    C-contiguous float64 array and is changed in place."""
    if not (out.flags.c_contiguous and out.dtype == np.float64):
        raise ValueError("add_at needs a C-contiguous float64 target")
    if not len(idx):
        return
    _get_kernels()["add_rows_at"](
        out.reshape(len(out), -1),
        np.ascontiguousarray(idx, dtype=np.int64),
        np.ascontiguousarray(vals, dtype=np.float64).reshape(len(idx), -1),
    )


class SelfIntersections:
    """Which triangles pierce, or are pierced by, a triangle they share no vertex with (uint8 per triangle).

    Exact: every pair with overlapping boxes is tested (boxes sorted by their lower z and swept). A nearest-centroid
    candidate list may miss pairs in fine regions and cost 80 % of the whole fit (2026-12-22)."""

    def __init__(self, F: np.ndarray) -> None:
        self.F = np.ascontiguousarray(F, dtype=np.int64)
        self._lo = self._hi = None

    def find(self, V: np.ndarray, moved: np.ndarray | None = None) -> np.ndarray:
        """All hits of ``V``. With ``moved`` (bool per vertex) only pairs with a moved triangle are tested, which is
        complete when EVERY triangle hit in the previous call has moved: two resting triangles that did not touch
        before do not touch now."""
        V = np.ascontiguousarray(V, dtype=np.float64)
        if moved is None or self._lo is None:
            corners = V[self.F]
            self._lo, self._hi = corners.min(axis=1), corners.max(axis=1)
            order = np.argsort(self._lo[:, 2], kind="stable")
            return run_parallel_kernel("sweep_self_intersections", V, self.F, order, self._lo[order], self._hi[order])
        tri_moved = moved[self.F].any(axis=1)
        corners = V[self.F[tri_moved]]
        self._lo[tri_moved], self._hi[tri_moved] = corners.min(axis=1), corners.max(axis=1)
        order = np.argsort(self._lo[:, 2], kind="stable")
        return run_parallel_kernel(
            "sweep_active_self_intersections", V, self.F, order, self._lo[order], self._hi[order],
            np.flatnonzero(tri_moved[order]), float((self._hi[:, 2] - self._lo[:, 2]).max()),
        )


# --- Pure-NumPy Rodrigues, Phenotype Basis, FK & LBS + Analytical VJP ---------

_SKEW_BASIS = np.array(
    [
        [[0.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
        [[0.0, 0.0, 1.0], [0.0, 0.0, 0.0], [-1.0, 0.0, 0.0]],
        [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
    ],
    dtype=np.float64,
)


def rotvec_to_mat_and_jac(rv: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Batch Rodrigues ``rv`` ``(B, 3)`` -> ``(R (B, 3, 3), dR_drv (B, 3, 3, 3))`` where ``dR_drv[b, m] = dR[b]/drv[b, m]``."""
    rv = np.asarray(rv, dtype=np.float64)
    single = rv.ndim == 1
    if single:
        rv = rv[None, :]
    n = len(rv)
    V = np.einsum("bm,mij->bij", rv, _SKEW_BASIS)
    V2 = np.einsum("bij,bjk->bik", V, V)
    th2 = np.sum(rv * rv, axis=1)

    small = th2 < 1e-10
    th_safe = np.sqrt(np.where(small, 1.0, th2))
    th2_safe = np.where(small, 1.0, th2)
    s = np.sin(th_safe)
    c = np.cos(th_safe)

    a = np.where(small, 1.0 - th2 / 6.0 + (th2 * th2) / 120.0, s / th_safe)
    da_dth2 = np.where(
        small,
        -1.0 / 6.0 + th2 / 60.0,
        (th_safe * c - s) / (2.0 * th2_safe * th_safe),
    )
    b = np.where(small, 0.5 - th2 / 24.0 + (th2 * th2) / 720.0, (1.0 - c) / th2_safe)
    db_dth2 = np.where(
        small,
        -1.0 / 24.0 + th2 / 360.0,
        (th_safe * s - 2.0 * (1.0 - c)) / (2.0 * th2_safe * th2_safe),
    )

    eye = np.broadcast_to(np.eye(3, dtype=np.float64), (n, 3, 3))
    R = eye + a[:, None, None] * V + b[:, None, None] * V2

    # EV + VE for m = 0, 1, 2: shape (n, 3, 3, 3)
    EV_p_VE = np.einsum("mij,bjk->bmik", _SKEW_BASIS, V) + np.einsum("bij,mjk->bmik", V, _SKEW_BASIS)
    dR = (
        (2.0 * da_dth2[:, None] * rv)[:, :, None, None] * V[:, None, :, :]
        + a[:, None, None, None] * _SKEW_BASIS[None, :, :, :]
        + (2.0 * db_dth2[:, None] * rv)[:, :, None, None] * V2[:, None, :, :]
        + b[:, None, None, None] * EV_p_VE
    )
    if single:
        return R[0], dR[0]
    return R, dR


def phenotype_weights_and_jac(
    ph: np.ndarray,
    basis: Mapping[str, np.ndarray],
) -> Tuple[np.ndarray, np.ndarray]:
    """Evaluate piecewise-linear Anny phenotype weights ``w_pheno`` ``(K_pheno,)`` and ``dw_pheno/dph`` ``(K_pheno, 11)``."""
    ph = np.asarray(ph, dtype=np.float64).ravel()
    n_params = len(ph)
    n_vars = len(basis["variation_keys"])
    phens = np.zeros(n_vars, dtype=np.float64)
    dphens_dph = np.zeros((n_vars, n_params), dtype=np.float64)

    offsets = basis["interp_anchors_offsets"]
    anchors_flat = basis["interp_anchors_flat"]
    var_cols = basis["interp_var_cols"]
    param_idx = basis["interp_param_idx"]

    for fi in range(len(param_idx)):
        pi = int(param_idx[fi])
        val = float(ph[pi])
        a0, a1 = int(offsets[fi]), int(offsets[fi + 1])
        anc = anchors_flat[a0:a1]
        cols = var_cols[a0:a1]
        lo_bnd = float(anc[0])
        hi_bnd = float(anc[-1])

        in_range = (val >= lo_bnd) and (val <= hi_bnd)
        v_clamped = min(max(val, lo_bnd), hi_bnd)
        idx = int(np.searchsorted(anc, v_clamped, side="left"))
        idx = min(max(idx, 1), len(anc) - 1)
        lo = float(anc[idx - 1])
        hi = float(anc[idx])
        inv_span = 1.0 / (hi - lo)
        alpha = (v_clamped - lo) * inv_span

        c_lo = int(cols[idx - 1])
        c_hi = int(cols[idx])
        phens[c_lo] = 1.0 - alpha
        phens[c_hi] = alpha
        if in_range:
            dphens_dph[c_lo, pi] = -inv_span
            dphens_dph[c_hi, pi] = inv_span

    r_pidx = basis["race_param_idx"]
    r_vcols = basis["race_var_cols"]
    r_vals = ph[r_pidx]
    r_sum = float(r_vals.sum())
    if r_sum != 0.0 and math.isfinite(r_sum):
        phens[r_vcols] = r_vals / r_sum
        inv_s2 = 1.0 / (r_sum * r_sum)
        for a_i in range(3):
            vc = int(r_vcols[a_i])
            for b_i in range(3):
                pc = int(r_pidx[b_i])
                num = (r_sum - r_vals[a_i]) if a_i == b_i else (-r_vals[a_i])
                dphens_dph[vc, pc] = num * inv_s2
    else:
        phens[r_vcols] = 1.0 / 3.0

    pheno_mask = basis["pheno_mask"]  # (K_orig, 26)
    factors = phens[None, :] * pheno_mask + (1.0 - pheno_mask)
    k_orig, m_cols = factors.shape

    pref = np.ones((k_orig, m_cols), dtype=np.float64)
    suff = np.ones((k_orig, m_cols), dtype=np.float64)
    for c in range(1, m_cols):
        pref[:, c] = pref[:, c - 1] * factors[:, c - 1]
    for c in range(m_cols - 2, -1, -1):
        suff[:, c] = suff[:, c + 1] * factors[:, c + 1]

    w_orig = pref[:, -1] * factors[:, -1]
    dw_orig_dphens = pheno_mask * pref * suff  # (K_orig, 26)

    proj = basis["pheno_projection"]  # (K_orig, K_pheno)
    w_pheno = w_orig @ proj
    dw_pheno_dph = proj.T @ (dw_orig_dphens @ dphens_dph)  # (K_pheno, 11)
    return w_pheno, dw_pheno_dph


def _solve_harmonic_grid_np(bnd_loop_pts: np.ndarray, width: int, height: int) -> np.ndarray:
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


def close_cage_from_basis(
    v_cage_raw_m: np.ndarray,
    eye_r_m: np.ndarray,
    eye_l_m: np.ndarray,
    recipe: Mapping[str, np.ndarray],
) -> np.ndarray:
    """Close mouth and eye caps + 2-ring rim smoothing on the 12,532-vertex cage."""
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


class NumpyAnnyBasis:
    """Fast pure-NumPy runtime evaluator for ``shape_basis.npz`` + ``subdiv.npz``."""

    def __init__(self, basis: Mapping[str, np.ndarray], subdiv: Mapping[str, np.ndarray]) -> None:
        self.basis = basis
        self.subdiv = subdiv

        self.v_cage_base = np.ascontiguousarray(basis["V_cage_base"], dtype=np.float64)
        self.n_cage = len(self.v_cage_base)
        self.pheno_deltas_flat = np.ascontiguousarray(
            basis["pheno_deltas"], dtype=np.float64
        ).reshape(basis["pheno_deltas"].shape[0], -1)

        self.b_pos_csr = sp.csr_matrix(
            (
                basis["local_pos_data"].astype(np.float64),
                basis["local_pos_indices"],
                basis["local_pos_indptr"],
            ),
            shape=tuple(basis["local_shape"]),
        )
        self.b_neg_csr = sp.csr_matrix(
            (
                basis["local_neg_data"].astype(np.float64),
                basis["local_neg_indices"],
                basis["local_neg_indptr"],
            ),
            shape=tuple(basis["local_shape"]),
        )

        self.bone_parents = np.asarray(basis["bone_parents"], dtype=np.int32)
        self.n_bones = len(self.bone_parents)
        if any(int(p) >= i for i, p in enumerate(self.bone_parents) if int(p) >= 0):
            raise ValueError("bone_parents must be topologically ordered")

        self.i_head_bone = int(basis["i_head_bone"])
        self.pose_mask = np.asarray(basis["pose_mask"], dtype=bool)
        self.pmask_f = self.pose_mask.astype(np.float64)[:, None]
        self.finger_pen = np.asarray(basis["finger_pen"], dtype=np.float64)
        self.local_pen_mult = np.asarray(basis["local_pen_mult"], dtype=np.float64)
        self.phenotype_labels = [str(x) for x in basis["phenotype_labels"]]
        self.local_group_labels = [str(x) for x in basis["local_group_labels"]]

        self.bh_base = np.ascontiguousarray(basis["bone_heads_base"], dtype=np.float64)
        self.bh_pheno_flat = np.ascontiguousarray(
            basis["bone_heads_pheno_deltas"], dtype=np.float64
        ).reshape(basis["bone_heads_pheno_deltas"].shape[0], -1)
        self.bh_pos_flat = np.ascontiguousarray(
            basis["bone_heads_local_pos"], dtype=np.float64
        ).reshape(len(self.local_group_labels), -1)
        self.bh_neg_flat = np.ascontiguousarray(
            basis["bone_heads_local_neg"], dtype=np.float64
        ).reshape(len(self.local_group_labels), -1)

        self.w_cage_csr = sp.csr_matrix(
            (basis["cage_w_data"], basis["cage_w_indices"], basis["cage_w_indptr"]),
            shape=tuple(basis["cage_w_shape"]),
        )
        self.w_cage_t_csr = self.w_cage_csr.T.tocsr()

        self.body_v_idx = np.asarray(basis["body_v_idx"], dtype=np.int64)
        self.body_tris = np.asarray(basis["body_tris_local"], dtype=np.int64)
        self.n_body = len(self.body_v_idx)

        # Subset weights for body_v_idx alone during the 980 inner optimization steps
        self.w_body_csr = self.w_cage_csr[self.body_v_idx].tocsr()
        self.w_body_t_csr = self.w_body_csr.T.tocsr()
        body_cols = np.concatenate(
            [3 * self.body_v_idx[:, None] + k for k in range(3)], axis=1
        ).ravel()
        self.v_body_base = np.ascontiguousarray(self.v_cage_base[self.body_v_idx], dtype=np.float64)
        self.pheno_body_flat = np.ascontiguousarray(self.pheno_deltas_flat[:, body_cols], dtype=np.float64)
        self.b_pos_body_csr = self.b_pos_csr[:, body_cols].tocsr()
        self.b_neg_body_csr = self.b_neg_csr[:, body_cols].tocsr()

        self.S_cc = sp.csr_matrix(
            (subdiv["S_data"], subdiv["S_indices"], subdiv["S_indptr"]),
            shape=tuple(subdiv["S_shape"]),
        )

    def eval_rest_cage_and_bones(
        self,
        ph: np.ndarray,
        lc_g: np.ndarray,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return ``(V_cage_raw (12532, 3), bone_heads (163, 3), eye_r, eye_l)`` for ``(ph, lc_g)``."""
        w_pheno, _ = phenotype_weights_and_jac(ph, self.basis)
        w_pos = np.where(lc_g >= 0.0, lc_g, 0.0)
        w_neg = np.where(lc_g <= 0.0, -lc_g, 0.0)

        v_cage = (
            self.v_cage_base
            + (w_pheno @ self.pheno_deltas_flat).reshape(-1, 3)
            + (w_pos @ self.b_pos_csr).reshape(-1, 3)
            + (w_neg @ self.b_neg_csr).reshape(-1, 3)
        )
        bh = (
            self.bh_base
            + (w_pheno @ self.bh_pheno_flat).reshape(-1, 3)
            + (w_pos @ self.bh_pos_flat).reshape(-1, 3)
            + (w_neg @ self.bh_neg_flat).reshape(-1, 3)
        )
        eye_r = (
            self.basis["eye_r_base"].astype(np.float64)
            + np.einsum("k,kvd->vd", w_pheno, self.basis["eye_r_pheno_deltas"].astype(np.float64))
            + np.einsum("g,gvd->vd", w_pos, self.basis["eye_r_local_pos"].astype(np.float64))
            + np.einsum("g,gvd->vd", w_neg, self.basis["eye_r_local_neg"].astype(np.float64))
        )
        eye_l = (
            self.basis["eye_l_base"].astype(np.float64)
            + np.einsum("k,kvd->vd", w_pheno, self.basis["eye_l_pheno_deltas"].astype(np.float64))
            + np.einsum("g,gvd->vd", w_pos, self.basis["eye_l_local_pos"].astype(np.float64))
            + np.einsum("g,gvd->vd", w_neg, self.basis["eye_l_local_neg"].astype(np.float64))
        )
        return v_cage, bh, eye_r, eye_l

    def forward_kinematics(self, bh: np.ndarray, rv_masked: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Compute ``(T_all (163, 4, 4), A_all (163, 4, 4), R_loc (163, 3, 3), dR_loc (163, 3, 3, 3))``."""
        R_loc, dR_loc = rotvec_to_mat_and_jac(rv_masked)
        t_loc = bh - np.einsum("bij,bj->bi", R_loc, bh)
        A_all = np.zeros((self.n_bones, 4, 4), dtype=np.float64)
        A_all[:, :3, :3] = R_loc
        A_all[:, :3, 3] = t_loc
        A_all[:, 3, 3] = 1.0

        T_all = np.empty_like(A_all)
        parents = self.bone_parents
        for bi in range(self.n_bones):
            p = int(parents[bi])
            if p < 0:
                T_all[bi] = A_all[bi]
            else:
                T_all[bi] = T_all[p] @ A_all[bi]
        return T_all, A_all, R_loc, dR_loc

    def eval_posed_subdivided(
        self,
        ph: np.ndarray,
        lc_g: np.ndarray,
        rv: np.ndarray,
        scale: float = 1.0,
        R_root: np.ndarray | None = None,
        trans: np.ndarray | None = None,
    ) -> Dict[str, np.ndarray]:
        """Evaluate closed 12,532-vertex rest/posed cage and 50,122-vertex Catmull-Clark ``X_init``."""
        if R_root is None:
            R_root = np.eye(3, dtype=np.float64)
        if trans is None:
            trans = np.zeros(3, dtype=np.float64)

        v_cage_raw, bh, eye_r, eye_l = self.eval_rest_cage_and_bones(ph, lc_g)
        T_all, _, _, _ = self.forward_kinematics(bh, rv * self.pmask_f)
        blend_3x4 = (self.w_cage_csr @ T_all[:, :3, :].reshape(self.n_bones, 12)).reshape(-1, 3, 4)
        vp_cage_raw = np.einsum("vij,vj->vi", blend_3x4[:, :, :3], v_cage_raw) + blend_3x4[:, :, 3]
        x_cage_raw = scale * (vp_cage_raw @ R_root.T) + trans[None, :]

        v_cage_closed_rest = close_cage_from_basis(v_cage_raw, eye_r, eye_l, self.subdiv)
        T_head = T_all[self.i_head_bone]
        R_head_world = scale * (R_root @ T_head[:3, :3])
        t_head_world = scale * (R_root @ T_head[:3, 3]) + trans

        used_v = self.subdiv["used_v"]
        orig_m = used_v < 13380
        cap_m = ~orig_m
        v_cage_posed = np.empty_like(v_cage_closed_rest)
        delta_rest = v_cage_closed_rest[orig_m] - v_cage_raw[orig_m]
        v_cage_posed[orig_m] = x_cage_raw[orig_m] + (delta_rest @ R_head_world.T)
        v_cage_posed[cap_m] = (v_cage_closed_rest[cap_m] @ R_head_world.T) + t_head_world[None, :]
        x_subdiv = np.ascontiguousarray(self.S_cc @ v_cage_posed, dtype=np.float64)

        return {
            "V_cage_raw_rest": v_cage_raw,
            "V_cage_closed_rest": v_cage_closed_rest,
            "V_cage_posed": v_cage_posed,
            "X_subdiv": x_subdiv,
            "bone_heads_rest": bh,
        }

    def forward_body_and_normals(
        self,
        log_s: float,
        root_rv: np.ndarray,
        trans: np.ndarray,
        rv: np.ndarray,
        ph_raw: np.ndarray,
        lc_raw: np.ndarray,
    ) -> Dict[str, Any]:
        """Forward pass on the 12,440 body vertices during optimization, caching state for VJP."""
        ph = 1.0 / (1.0 + np.exp(-2.0 * ph_raw))
        w_pheno, dw_pheno_dph = phenotype_weights_and_jac(ph, self.basis)
        lc_g = np.tanh(lc_raw)
        w_pos = np.where(lc_g >= 0.0, lc_g, 0.0)
        w_neg = np.where(lc_g < 0.0, -lc_g, 0.0)

        vr_b = (
            self.v_body_base
            + (w_pheno @ self.pheno_body_flat).reshape(-1, 3)
            + (w_pos @ self.b_pos_body_csr).reshape(-1, 3)
            + (w_neg @ self.b_neg_body_csr).reshape(-1, 3)
        )
        bh = (
            self.bh_base
            + (w_pheno @ self.bh_pheno_flat).reshape(-1, 3)
            + (w_pos @ self.bh_pos_flat).reshape(-1, 3)
            + (w_neg @ self.bh_neg_flat).reshape(-1, 3)
        )

        rv_masked = rv * self.pmask_f
        T_all, A_all, R_loc, dR_loc = self.forward_kinematics(bh, rv_masked)

        blend_3x4 = (self.w_body_csr @ T_all[:, :3, :].reshape(self.n_bones, 12)).reshape(-1, 3, 4)
        vp_b = np.einsum("vij,vj->vi", blend_3x4[:, :, :3], vr_b) + blend_3x4[:, :, 3]

        s = math.exp(float(log_s))
        R_root, dR_root = rotvec_to_mat_and_jac(root_rv)
        vp_rot = vp_b @ R_root.T
        xb = s * vp_rot + trans[None, :]

        F_b = self.body_tris
        e1, e2, n_raw = _get_kernels()["body_normals"](np.ascontiguousarray(xb), F_b)
        n_len = np.linalg.norm(n_raw, axis=1, keepdims=True)
        n_denom = np.maximum(n_len, 1e-12)
        nb = n_raw / n_denom

        return {
            "ph": ph,
            "dw_pheno_dph": dw_pheno_dph,
            "lc_g": lc_g,
            "vr_b": vr_b,
            "bh": bh,
            "T_all": T_all,
            "A_all": A_all,
            "R_loc": R_loc,
            "dR_loc": dR_loc,
            "blend_3x4": blend_3x4,
            "vp_b": vp_b,
            "vp_rot": vp_rot,
            "s": s,
            "R_root": R_root,
            "dR_root": dR_root,
            "xb": xb,
            "nb": nb,
            "e1": e1,
            "e2": e2,
            "n_len": n_len,
        }

    def loss_and_grads(
        self,
        log_s: float,
        root_rv: np.ndarray,
        trans: np.ndarray,
        rv: np.ndarray,
        ph_raw: np.ndarray,
        lc_raw: np.ndarray,
        corr: Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray],
        sv_sub: np.ndarray,
        w_cfg: Mapping[str, float],
        *,
        need_ph: bool = True,
        need_lc: bool = True,
    ) -> Tuple[float, Dict[str, Any]]:
        """Evaluate exact B1g Geman-McClure + regularization loss and analytical parameter gradients."""
        st = self.forward_body_and_normals(log_s, root_rv, trans, rv, ph_raw, lc_raw)
        xb = st["xb"]
        nb = st["nb"]
        pt1, nt1, ok1, i2, ok2 = corr

        s_n2 = 0.015 * 0.015
        s_p2 = 0.020 * 0.020

        # Term 1: template body vertices -> target surface. Term 2: stratified target samples -> template body
        # vertices & normals.
        denom1 = max(float(ok1.sum()), 1.0)
        denom2 = max(float(ok2.sum()), 1.0)
        l1, l2, g_xb, g_nb = _get_kernels()["surface_loss"](
            np.ascontiguousarray(xb), np.ascontiguousarray(nb), pt1, nt1, ok1 / denom1, sv_sub, i2, ok2 / denom2, s_n2, s_p2
        )

        # Backprop through the vertex normals (``n_denom`` = ``n_len`` wherever the kernel uses it)
        _get_kernels()["body_normals_vjp"](self.body_tris, st["e1"], st["e2"], np.ascontiguousarray(nb), st["n_len"], g_nb, g_xb)

        # Backprop through similarity transform: xb = s * (vp_b @ R_root.T) + trans
        s = st["s"]
        R_root = st["R_root"]
        vp_b = st["vp_b"]
        g_trans = g_xb.sum(axis=0)
        g_log_s = float(np.sum(g_xb * (s * st["vp_rot"])))
        g_R_root = s * (g_xb.T @ vp_b)
        g_root_rv = np.einsum("mij,ij->m", st["dR_root"], g_R_root)
        g_vp_b = s * (g_xb @ R_root)

        # Backprop through sparse LBS on body_v_idx
        vr_b = st["vr_b"]
        blend_3x4 = st["blend_3x4"]
        g_vr_b, m_v = _get_kernels()["lbs_vjp"](blend_3x4, np.ascontiguousarray(vr_b), np.ascontiguousarray(g_vp_b))
        g_T_3x4 = (self.w_body_t_csr @ m_v).reshape(self.n_bones, 3, 4)

        # Backprop through FK on 163 bones
        g_T = np.zeros((self.n_bones, 4, 4), dtype=np.float64)
        g_T[:, :3, :4] = g_T_3x4
        g_R_loc, g_bh = _get_kernels()["fk_vjp"](
            self.bone_parents, st["T_all"], st["A_all"], np.ascontiguousarray(st["R_loc"]), np.ascontiguousarray(st["bh"]), g_T
        )

        g_rv_data = np.einsum("bmij,bij->bm", st["dR_loc"], g_R_loc) * self.pmask_f

        # Regularization terms
        rv_masked = rv * self.pmask_f
        pose_weights = (1.0 + self.finger_pen)[:, None]
        reg_pose = float(np.sum((rv_masked ** 2) * pose_weights))
        g_rv = g_rv_data + (2.0 * float(w_cfg["pose"])) * rv_masked * pose_weights

        ph = st["ph"]
        lc_g = st["lc_g"]
        reg_ph = float(np.sum((ph - 0.5) ** 2))
        reg_lc = float(np.sum((lc_g ** 2) * self.local_pen_mult))

        total_loss = (
            l1
            + l2
            + float(w_cfg["pose"]) * reg_pose
            + float(w_cfg["lc"]) * reg_lc
            + float(w_cfg["ph"]) * reg_ph
        )

        g_vr_flat = g_vr_b.ravel()
        g_bh_flat = g_bh.ravel()

        if need_ph:
            g_w_pheno = self.pheno_body_flat @ g_vr_flat + self.bh_pheno_flat @ g_bh_flat
            g_ph = g_w_pheno @ st["dw_pheno_dph"] + (2.0 * float(w_cfg["ph"])) * (ph - 0.5)
            dph_dph_raw = 2.0 * ph * (1.0 - ph)
            g_ph_raw = g_ph * dph_dph_raw
        else:
            g_ph_raw = np.zeros_like(ph_raw)

        if need_lc:
            g_w_pos = self.b_pos_body_csr @ g_vr_flat + self.bh_pos_flat @ g_bh_flat
            g_w_neg = self.b_neg_body_csr @ g_vr_flat + self.bh_neg_flat @ g_bh_flat
            # ReLU split matching Anny: pos when lc_g >= 0, neg when lc_g <= 0 (0 at lc_g == 0 -> slope 1 on pos, -1 on neg)
            dlc_data = np.where(lc_g >= 0.0, g_w_pos, 0.0) - np.where(lc_g <= 0.0, g_w_neg, 0.0)
            g_lc_g = dlc_data + (2.0 * float(w_cfg["lc"])) * lc_g * self.local_pen_mult
            g_lc_raw = g_lc_g * (1.0 - lc_g * lc_g)
        else:
            g_lc_raw = np.zeros_like(lc_raw)

        return total_loss, {
            "l1": l1,
            "l2": l2,
            "g_log_s": g_log_s,
            "g_root_rv": g_root_rv,
            "g_trans": g_trans,
            "g_rv": g_rv,
            "g_ph_raw": g_ph_raw,
            "g_lc_raw": g_lc_raw,
        }


class _AdamOptimizer:
    """Standard Adam optimizer (beta1=0.9, beta2=0.999, eps=1e-8) matching ``torch.optim.Adam``."""

    def __init__(self, arrays: List[np.ndarray], lr: float) -> None:
        self.arrays = arrays
        self.lr = float(lr)
        self.m = [np.zeros_like(a) for a in arrays]
        self.v = [np.zeros_like(a) for a in arrays]
        self.step_num = 0

    def step(self, grads: List[np.ndarray]) -> None:
        self.step_num += 1
        b1, b2, eps = 0.9, 0.999, 1e-8
        bc1 = 1.0 - (b1 ** self.step_num)
        bc2 = 1.0 - (b2 ** self.step_num)
        step_size = self.lr / bc1
        inv_sqrt_bc2 = 1.0 / math.sqrt(bc2)
        for i, (arr, g) in enumerate(zip(self.arrays, grads)):
            m_i = b1 * self.m[i] + (1.0 - b1) * g
            v_i = b2 * self.v[i] + (1.0 - b2) * (g * g)
            self.m[i] = m_i
            self.v[i] = v_i
            arr -= step_size * m_i / (np.sqrt(v_i) * inv_sqrt_bc2 + eps)


def relax_init_si(v_in: np.ndarray, f_tris: np.ndarray, max_passes: int = 60) -> Tuple[np.ndarray, int]:
    """Local Laplacian relaxation on self-intersecting triangles of the 50,122-vertex initial surface."""
    v_cur = v_in.copy()
    n_v = len(v_cur)
    edges = np.unique(
        np.sort(np.vstack([f_tris[:, [0, 1]], f_tris[:, [1, 2]], f_tris[:, [2, 0]]]), axis=1),
        axis=0,
    )
    off_r = np.concatenate([edges[:, 0], edges[:, 1]])
    off_c = np.concatenate([edges[:, 1], edges[:, 0]])
    a_unw = sp.coo_matrix((np.ones(len(off_r)), (off_r, off_c)), shape=(n_v, n_v)).tocsr()
    deg_unw = np.maximum(np.asarray(a_unw.sum(axis=1)).ravel(), 1.0)

    passes = 0
    crossing = SelfIntersections(f_tris)
    moved = None
    for _ in range(max_passes):
        si_tri = crossing.find(v_cur, moved) > 0
        if not si_tri.any():
            break
        passes += 1
        bad_v = np.zeros(n_v, dtype=np.float64)
        bad_v[np.unique(f_tris[si_tri].ravel())] = 1.0
        r1 = np.clip((a_unw @ bad_v) > 0, 0.0, 1.0)
        r2 = np.clip((a_unw @ r1) > 0, 0.0, 1.0)
        alpha = 0.65 * bad_v + 0.35 * (r1 - bad_v) + 0.15 * (r2 - r1)
        moved = alpha != 0.0
        avg_v = (a_unw @ v_cur) / deg_unw[:, None]
        v_cur = (1.0 - alpha[:, None]) * v_cur + alpha[:, None] * avg_v
    return v_cur, passes


def estimate_kabsch_pose(
    v_tpl_scaled: np.ndarray,
    j_tpl_scaled_head: np.ndarray,
    parent_idx: np.ndarray,
    w52: np.ndarray,
    bone_names: List[str],
    x_init_fixed: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
    """Extract per-Mixamo-bone rotations ``R_pose`` ``(52, 3, 3)`` and ``root_shift`` via weighted Kabsch."""
    n_bones = len(bone_names)
    r_pose = np.zeros((n_bones, 3, 3), dtype=np.float64)
    kabsch_rms_mm: Dict[str, float] = {}

    for j in range(n_bones):
        w = w52[:, j] ** 2
        sel = w52[:, j] > 0.3
        if int(sel.sum()) < 12:
            sel = w52[:, j] > 0.05
        ws = w[sel] / w[sel].sum()
        a = v_tpl_scaled[sel]
        b = x_init_fixed[sel]
        ca = ws @ a
        cb = ws @ b
        h_mat = ((a - ca) * ws[:, None]).T @ (b - cb)
        u_s, _, vt_s = np.linalg.svd(h_mat)
        d_mat = np.diag([1.0, 1.0, float(np.sign(np.linalg.det(vt_s.T @ u_s.T)))])
        r_pose[j] = vt_s.T @ d_mat @ u_s.T
        res = (a - ca) @ r_pose[j].T + cb - b
        kabsch_rms_mm[bone_names[j]] = round(float(np.sqrt(ws @ (res ** 2).sum(1)) * 1000.0), 2)

    i_root = int(np.where(parent_idx < 0)[0][0])
    sel_r = w52[:, i_root] > 0.5
    root_shift = (
        x_init_fixed[sel_r]
        - (v_tpl_scaled[sel_r] - j_tpl_scaled_head[i_root]) @ r_pose[i_root].T
        - j_tpl_scaled_head[i_root]
    ).mean(axis=0)

    # Measure forward-LBS approximation error vs X_init_fixed
    j_posed = np.zeros_like(j_tpl_scaled_head)
    for j in range(n_bones):
        p = int(parent_idx[j])
        if p < 0:
            j_posed[j] = j_tpl_scaled_head[j] + root_shift
        else:
            j_posed[j] = j_posed[p] + r_pose[p] @ (j_tpl_scaled_head[j] - j_tpl_scaled_head[p])
    t_lbs = j_posed - np.einsum("jkl,jl->jk", r_pose, j_tpl_scaled_head)
    a_lbs = np.einsum("vj,jkl->vkl", w52, r_pose)
    v_posed_lbs = np.einsum("vkl,vl->vk", a_lbs, v_tpl_scaled) + (w52 @ t_lbs)
    lbs_vs_init = np.linalg.norm(v_posed_lbs - x_init_fixed, axis=1)

    pose_meta = {
        "source": "anny_shape_init_numpy_direct",
        "kabsch_rms_mm_per_bone": kabsch_rms_mm,
        "template_lbs_vs_anny_init_mm": {
            "p50": round(float(np.median(lbs_vs_init) * 1000.0), 2),
            "p95": round(float(np.percentile(lbs_vs_init, 95) * 1000.0), 2),
            "max": round(float(lbs_vs_init.max() * 1000.0), 2),
        },
    }
    return r_pose, root_shift, pose_meta


#: A fitted index finger or wrist beyond this has slipped: the fingers sit one place further on, or the palm is
#: turned. Sound fits stay below 18 / 30 degrees, slipped ones start at 28 / 63 (12 characters, 2026-12-22).
SLIPPED_INDEX_DEG = 23.0
SLIPPED_WRIST_DEG = 45.0


def slipped_hands(bone_labels: List[str], rv: np.ndarray) -> List[str]:
    """The sides (``"L"``, ``"R"``) whose hand slipped onto the wrong fingers, from the bones' rotation vectors."""
    deg = np.degrees(np.linalg.norm(rv, axis=1))
    at = {name: i for i, name in enumerate(bone_labels)}
    return [side for side in ("L", "R")
            if deg[at[f"finger2-1.{side}"]] > SLIPPED_INDEX_DEG or deg[at[f"wrist.{side}"]] > SLIPPED_WRIST_DEG]


def reset_hands(bone_labels: List[str], rv: np.ndarray, sides: List[str]) -> None:
    """Put the wrist and fingers of ``sides`` back, in place: to the mirror of the sound hand, or to the rest pose
    when both slipped. Rotation vectors are in world axes; mirroring x keeps their x and turns y and z."""
    at = {name: i for i, name in enumerate(bone_labels)}
    for name, i in at.items():
        stem, _, side = name.rpartition(".")
        if side in sides and stem.startswith(("wrist", "metacarpal", "finger")):
            other = at[f"{stem}.{'R' if side == 'L' else 'L'}"]
            rv[i] = 0.0 if len(sides) == 2 else rv[other] * np.array([1.0, -1.0, -1.0])


def _restart_slipped_hands(
    bone_labels: List[str],
    params: List[np.ndarray],
    rv: np.ndarray,
    refine: Any,
    stage_stats: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """The closest-point fit has two resting places for a hand, and which one it finds hangs on rounding (about one
    fit in four lands wrong). The surface distance hardly shows it, the rotations do. Refit from a reset hand and
    keep whichever result has the lower loss."""
    sides = slipped_hands(bone_labels, rv)
    if not sides:
        return {"slipped": []}
    before, loss = [p.copy() for p in params], stage_stats[-1]["loss"]
    reset_hands(bone_labels, rv, sides)
    refine()
    kept = stage_stats[-1]["loss"] < loss
    if not kept:
        for p, old in zip(params, before):
            p[...] = old
    return {"slipped": sides, "kept": kept, "loss_before": loss, "loss_after": stage_stats[-1]["loss"],
            "still_slipped": slipped_hands(bone_labels, rv)}


def fit_shape_init(
    tpl: bt.BodyTemplate,
    target: PreparedTarget,
) -> ShapeInitResult:
    """Run 4-stage pure-NumPy Anny shape + pose optimization and Catmull-Clark handoff."""
    t0 = time.perf_counter()
    tpl_arrays = bt.load_arrays(tpl)
    basis_arrays = bt.load_companion_arrays(tpl, "shape_basis.npz")
    subdiv_arrays = bt.load_companion_arrays(tpl, "subdiv.npz")

    nb = NumpyAnnyBasis(basis_arrays, subdiv_arrays)

    p_t = np.ascontiguousarray(target.P_tgt, dtype=np.float64)
    f_tgt = np.ascontiguousarray(target.F_tgt, dtype=np.int64)
    n_t = np.ascontiguousarray(target.P_vn, dtype=np.float64)
    sv = np.ascontiguousarray(target.SV, dtype=np.float64)
    sn = np.ascontiguousarray(target.SN, dtype=np.float64)
    h_t = float(target.target_height_m)

    tgt_tri_cent = np.ascontiguousarray(p_t[f_tgt].mean(axis=1), dtype=np.float64)
    tree_tgt_c = fit_kernels.kdtree(tgt_tri_cent)

    # Stratified target samples (16k arm/hand + 32k head/torso/legs/feet = 48k total)
    rng = np.random.default_rng(0)
    arm_hand_m = (np.abs(sv[:, 0]) > 0.12 * h_t) & (sv[:, 2] > 0.36 * h_t) & (sv[:, 2] < 0.80 * h_t)
    idx_ah = np.where(arm_hand_m)[0]
    idx_ot = np.where(~arm_hand_m)[0]
    sidx = np.concatenate([
        rng.choice(idx_ah, min(16000, len(idx_ah)), replace=False),
        rng.choice(idx_ot, min(32000, len(idx_ot)), replace=False),
    ])
    sv_sub = np.ascontiguousarray(sv[sidx], dtype=np.float64)
    sn_sub = np.ascontiguousarray(sn[sidx], dtype=np.float64)

    # Neutral rest body height for initial scale/translation alignment
    ph0 = np.full(len(nb.phenotype_labels), 0.5, dtype=np.float64)
    lc0 = np.zeros(len(nb.local_group_labels), dtype=np.float64)
    v_cage0, _, _, _ = nb.eval_rest_cage_and_bones(ph0, lc0)
    b0 = v_cage0[nb.body_v_idx]
    height0 = float(b0[:, 2].max() - b0[:, 2].min())
    s0 = h_t / height0
    t0_init = np.array(
        [
            float(p_t[:, 0].mean() - s0 * b0[:, 0].mean()),
            float(p_t[:, 1].mean() - s0 * b0[:, 1].mean()),
            float(-s0 * b0[:, 2].min()),
        ],
        dtype=np.float64,
    )

    log_s_arr = np.array([math.log(s0)], dtype=np.float64)
    root_rv = np.zeros(3, dtype=np.float64)
    trans = t0_init.copy()
    rv = np.zeros((nb.n_bones, 3), dtype=np.float64)
    ph_raw = np.zeros(len(nb.phenotype_labels), dtype=np.float64)
    lc_raw = np.zeros(len(nb.local_group_labels), dtype=np.float64)

    w_cfg = {"pose": 1e-3, "lc": 1e-3, "ph": 1e-3}
    stage_stats: List[Dict[str, Any]] = []

    def run_stage(
        name: str,
        use_ph: bool,
        use_lc: bool,
        iters: int,
        lr: float,
        max_dist: float,
        min_ndot: float,
    ) -> None:
        param_list = [log_s_arr, root_rv, trans, rv]
        if use_ph:
            param_list.append(ph_raw)
        if use_lc:
            param_list.append(lc_raw)
        opt = _AdamOptimizer(param_list, lr=lr)
        corr = None

        for it in range(iters):
            if it % REFRESH_ITERS == 0 or corr is None:
                st_cur = nb.forward_body_and_normals(float(log_s_arr[0]), root_rv, trans, rv, ph_raw, lc_raw)
                xb_cur = np.ascontiguousarray(st_cur["xb"], dtype=np.float64)
                nb_cur = np.ascontiguousarray(st_cur["nb"], dtype=np.float64)
                _, cand_ti = tree_tgt_c.query(xb_cur, k=16)
                q1, n1, d1 = run_parallel_kernel(
                    "closest_point_and_normal",
                    xb_cur,
                    p_t,
                    n_t,
                    f_tgt,
                    cand_ti.astype(np.int32),
                )
                ok1 = ((np.einsum("ij,ij->i", nb_cur, n1) > min_ndot) & (d1 < max_dist)).astype(np.float64)

                kd_b = fit_kernels.kdtree(xb_cur)
                d2, i2 = kd_b.query(sv_sub)
                ok2 = ((np.einsum("ij,ij->i", nb_cur[i2], sn_sub) > min_ndot) & (d2 < max_dist)).astype(np.float64)
                corr = (q1, n1, ok1, i2.astype(np.int64), ok2)

            loss_val, grads = nb.loss_and_grads(
                float(log_s_arr[0]),
                root_rv,
                trans,
                rv,
                ph_raw,
                lc_raw,
                corr,
                sv_sub,
                w_cfg,
                need_ph=use_ph,
                need_lc=use_lc,
            )
            grad_list = [
                np.array([grads["g_log_s"]], dtype=np.float64),
                grads["g_root_rv"],
                grads["g_trans"],
                grads["g_rv"],
            ]
            if use_ph:
                grad_list.append(grads["g_ph_raw"])
            if use_lc:
                grad_list.append(grads["g_lc_raw"])
            opt.step(grad_list)

            if it == 0 or it == iters - 1:
                stage_stats.append(
                    {
                        "stage": name,
                        "it": it,
                        "loss": round(loss_val, 6),
                        "l_t2t": round(float(grads["l1"]), 6),
                        "l_tgt2t": round(float(grads["l2"]), 6),
                        "in1": round(float(corr[2].mean()), 4),
                        "in2": round(float(corr[4].mean()), 4),
                        "scale": round(math.exp(float(log_s_arr[0])), 5),
                    }
                )

    run_stage("global+pose", False, False, 200, 0.012, max_dist=0.10, min_ndot=0.20)
    run_stage("+phenotypes", True, False, 200, 0.010, max_dist=0.085, min_ndot=0.22)
    run_stage("+local_changes", True, True, 380, 0.010, max_dist=0.075, min_ndot=0.25)
    run_stage("refine", True, True, 200, 0.003, max_dist=0.065, min_ndot=0.30)
    hand_restart = _restart_slipped_hands(
        [str(x) for x in basis_arrays["bone_labels"]],
        [log_s_arr, root_rv, trans, rv, ph_raw, lc_raw],
        rv,
        lambda: run_stage("hand restart", True, True, 200, 0.003, max_dist=0.065, min_ndot=0.30),
        stage_stats,
    )

    ph_final = 1.0 / (1.0 + np.exp(-2.0 * ph_raw))
    lc_final = np.tanh(lc_raw)
    s_val = math.exp(float(log_s_arr[0]))
    R_root_np, _ = rotvec_to_mat_and_jac(root_rv)

    eval_out = nb.eval_posed_subdivided(
        ph_final,
        lc_final,
        rv,
        scale=s_val,
        R_root=R_root_np,
        trans=trans,
    )
    x_init = eval_out["X_subdiv"]
    f_frozen = np.ascontiguousarray(tpl_arrays["F"], dtype=np.int64)
    x_init_fixed, si_passes = relax_init_si(x_init, f_frozen, max_passes=60)
    init_relax_max_mm = float(np.linalg.norm(x_init_fixed - x_init, axis=1).max() * 1000.0)

    # Surface distance diagnostics on X_init_fixed
    _, cand_f2t = tree_tgt_c.query(x_init_fixed, k=16)
    _, _, d_init2tgt = run_parallel_kernel(
        "closest_point_and_normal",
        x_init_fixed,
        p_t,
        n_t,
        f_tgt,
        cand_f2t.astype(np.int32),
    )
    init_tri_cent = np.ascontiguousarray(x_init_fixed[f_frozen].mean(axis=1), dtype=np.float64)
    _, cand_t2f = fit_kernels.kdtree(init_tri_cent).query(sv_sub, k=16)
    d_tgt2init = fit_kernels.band_distance(sv_sub, x_init_fixed, f_frozen[cand_t2f])

    # Extract initial 52-joint Mixamo pose via weighted Kabsch
    v0_tpl = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    j0_head = np.asarray(tpl_arrays["J0_head"], dtype=np.float64)
    w52 = np.asarray(tpl_arrays["W52"], dtype=np.float64)
    parent_idx = np.asarray(tpl_arrays["parent_idx"], dtype=np.int32)
    bone_names_52 = [str(x) for x in tpl_arrays["bone_names"]]

    lo0, hi0 = v0_tpl.min(axis=0), v0_tpl.max(axis=0)
    s_h = h_t / float(hi0[2] - lo0[2])
    tpl_origin = np.array([0.5 * (lo0[0] + hi0[0]), 0.5 * (lo0[1] + hi0[1]), lo0[2]], dtype=np.float64)
    v_tpl_s = (v0_tpl - tpl_origin[None, :]) * s_h
    j_tpl_s_head = (j0_head - tpl_origin[None, :]) * s_h

    r_pose, root_shift, kabsch_meta = estimate_kabsch_pose(
        v_tpl_s, j_tpl_s_head, parent_idx, w52, bone_names_52, x_init_fixed
    )

    pheno_dict = {k: round(float(v), 4) for k, v in zip(nb.phenotype_labels, ph_final)}
    wall_s = round(time.perf_counter() - t0, 3)

    meta: Dict[str, Any] = {
        "scale_anny": round(s_val, 6),
        "scale_height": round(s_h, 6),
        "phenotypes": pheno_dict,
        "pose_bones_active": int(nb.pose_mask.sum()),
        "subdiv_handoff": {
            "verts": int(len(x_init_fixed)),
            "si_relax_passes": int(si_passes),
            "si_relax_max_disp_mm": round(init_relax_max_mm, 3),
        },
        "init_surface_dist_mm": {
            "tgt_to_init_p50_mm": round(float(np.median(d_tgt2init) * 1000.0), 2),
            "tgt_to_init_p95_mm": round(float(np.percentile(d_tgt2init, 95) * 1000.0), 2),
            "init_to_tgt_p50_mm": round(float(np.median(d_init2tgt) * 1000.0), 2),
            "init_to_tgt_p95_mm": round(float(np.percentile(d_init2tgt, 95) * 1000.0), 2),
        },
        "kabsch_pose": kabsch_meta,
        "stages": stage_stats,
        "hand_restart": hand_restart,
        "wall_time_s": wall_s,
    }
    return ShapeInitResult(
        X_init=x_init,
        X_init_fixed=x_init_fixed,
        R_pose=r_pose,
        root_shift=root_shift,
        scale_height=s_h,
        phenotypes=pheno_dict,
        meta=meta,
    )
