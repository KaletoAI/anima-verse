"""The Taichi kernels of an accelerated garment transfer (``garment_transfer.transfer(accelerate=True)``).

f32 only, built through ``gpu_compute.session`` (rules in ``app/core/gpu_compute.py``): every kernel computes each vertex
on its own, in a fixed order inside it, so a device repeats its result bit for bit for any thread count.
"""
# No ``from __future__ import annotations`` here: Taichi reads the kernels' annotations as objects (as ``drape.py``).
from typing import Any, Dict


def build_kernels(ti) -> Dict[str, Any]:
    """The Taichi kernels of an accelerated transfer (``gpu_compute.session`` builds them once per runtime)."""

    @ti.kernel
    def blend(G: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), nbr: ti.types.ndarray(dtype=ti.i32, ndim=2),
              phi: ti.types.ndarray(dtype=ti.f32, ndim=2), sV: ti.types.ndarray(dtype=ti.math.vec3, ndim=1),
              dV: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), fs: ti.types.ndarray(dtype=ti.math.mat3, ndim=1),
              ft: ti.types.ndarray(dtype=ti.math.mat3, ndim=1), out: ti.types.ndarray(dtype=ti.math.vec3, ndim=1)):
        # kernel_smooth: sum_k phi_k (X'_k + Rk (P - X_k)); the frame matrices hold (t1, t2, n) as rows, so
        # Rk v = ft^T (fs v) (``_carry``); K in a fixed order per vertex
        for i in range(G.shape[0]):
            acc = ti.math.vec3(0.0)
            for j in range(nbr.shape[1]):
                k = nbr[i, j]
                acc += phi[i, j] * (dV[k] + ft[k].transpose() @ (fs[k] @ (G[i] - sV[k])))
            out[i] = acc

    @ti.kernel
    def laplace(D: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), off: ti.types.ndarray(dtype=ti.i32, ndim=1),
                adj: ti.types.ndarray(dtype=ti.i32, ndim=1), lam: ti.f32, out: ti.types.ndarray(dtype=ti.math.vec3, ndim=1)):
        # one smoothing step: D_i + lambda sum_j (D_j - D_i) / deg_i (deg at least 1, ``_smooth_displacement``)
        for i in range(D.shape[0]):
            s = ti.math.vec3(0.0)
            for e in range(off[i], off[i + 1]):
                s += D[adj[e]] - D[i]
            out[i] = D[i] + lam * s / ti.max(off[i + 1] - off[i], 1)

    @ti.func
    def bary(p, a, b, c):
        # the closest point of the triangle as barycentrics: Ericson's regions in his order (``_closest_on_triangles``)
        ab, ac = b - a, c - a
        ap, bp, cp = p - a, p - b, p - c
        d1, d2 = ab.dot(ap), ac.dot(ap)
        d3, d4 = ab.dot(bp), ac.dot(bp)
        d5, d6 = ab.dot(cp), ac.dot(cp)
        va = d3 * d6 - d5 * d4
        vb = d5 * d2 - d1 * d6
        vc = d1 * d4 - d3 * d2
        res = ti.math.vec3(0.0)
        done = False
        if d1 <= 0 and d2 <= 0:
            res, done = ti.math.vec3(1.0, 0.0, 0.0), True
        if not done and d3 >= 0 and d4 <= d3:
            res, done = ti.math.vec3(0.0, 1.0, 0.0), True
        if not done and vc <= 0 and d1 >= 0 and d3 <= 0:
            den = d1 - d3
            t = d1 / den if ti.abs(den) > 1e-30 else d1
            res, done = ti.math.vec3(1.0 - t, t, 0.0), True
        if not done and d6 >= 0 and d5 <= d6:
            res, done = ti.math.vec3(0.0, 0.0, 1.0), True
        if not done and vb <= 0 and d2 >= 0 and d6 <= 0:
            den = d2 - d6
            t = d2 / den if ti.abs(den) > 1e-30 else d2
            res, done = ti.math.vec3(1.0 - t, 0.0, t), True
        if not done and va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
            den = (d4 - d3) + (d5 - d6)
            t = (d4 - d3) / den if ti.abs(den) > 1e-30 else (d4 - d3)
            res, done = ti.math.vec3(0.0, 1.0 - t, t), True
        if not done:
            den = va + vb + vc
            den = den if ti.abs(den) > 1e-30 else 1.0
            v, w = vb / den, vc / den
            res = ti.math.vec3(1.0 - v - w, v, w)
        return res

    @ti.kernel
    def closest(P: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), nb: ti.types.ndarray(dtype=ti.i32, ndim=2),
                off: ti.types.ndarray(dtype=ti.i32, ndim=1), v2t: ti.types.ndarray(dtype=ti.i32, ndim=1),
                F: ti.types.ndarray(dtype=ti.i32, ndim=2), V: ti.types.ndarray(dtype=ti.math.vec3, ndim=1),
                out_t: ti.types.ndarray(dtype=ti.i32, ndim=1), out_b: ti.types.ndarray(dtype=ti.math.vec3, ndim=1)):
        # the closest point on the triangles incident to the point's nearest body vertices; a tie goes to the lowest
        # triangle index (``_Body.closest``)
        for i in range(P.shape[0]):
            best = 3.0e38
            bt = 2147483647
            bb = ti.math.vec3(0.0)
            p = P[i]
            for j in range(nb.shape[1]):
                k = nb[i, j]
                for e in range(off[k], off[k + 1]):
                    t = v2t[e]
                    a, b, c = V[F[t, 0]], V[F[t, 1]], V[F[t, 2]]
                    bc = bary(p, a, b, c)
                    q = bc[0] * a + bc[1] * b + bc[2] * c
                    d2 = (p - q).norm_sqr()
                    if d2 < best or (d2 == best and t < bt):
                        best, bt, bb = d2, t, bc
            out_t[i] = bt
            out_b[i] = bb

    @ti.kernel
    def strain_push(V: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), off: ti.types.ndarray(dtype=ti.i32, ndim=1),
                    arow: ti.types.ndarray(dtype=ti.i32, ndim=1), adj: ti.types.ndarray(dtype=ti.i32, ndim=1), lo: ti.types.ndarray(dtype=ti.f32, ndim=1),
                    hi: ti.types.ndarray(dtype=ti.f32, ndim=1), heads: ti.types.ndarray(dtype=ti.i32, ndim=1),
                    Wq: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), sd0: ti.types.ndarray(dtype=ti.f32, ndim=1),
                    n0: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), T: ti.types.ndarray(dtype=ti.f32, ndim=1),
                    tol: ti.f32, step: ti.types.ndarray(dtype=ti.math.vec3, ndim=1)):
        # one Jacobi pass of the strain limit for every column head (``garment_transfer._strain_limit``): the violated
        # edges of its column's rows in CSR order, then the linearised push onto its clearance target
        for q in range(heads.shape[0]):
            i = heads[q]
            s = ti.math.vec3(0.0)
            c = 0
            for e in range(off[i], off[i + 1]):
                d = V[adj[e]] - V[arow[e]]
                ln = ti.max(d.norm(), 1e-12)
                t = ti.min(ti.max(ln, lo[e]), hi[e])
                if ti.abs(ln - t) > tol:
                    s += 0.5 * (ln - t) / ln * d
                    c += 1
            st = s / ti.max(c, 1)
            need = T[q] - (sd0[q] + (V[i] + st - Wq[q]).dot(n0[q]))
            if need > 0.0:
                st += need * n0[q]
            step[i] = st

    @ti.kernel
    def apply_col(V: ti.types.ndarray(dtype=ti.math.vec3, ndim=1), step: ti.types.ndarray(dtype=ti.math.vec3, ndim=1),
                  col: ti.types.ndarray(dtype=ti.i32, ndim=1)):
        # every row moves with its column's head
        for i in range(V.shape[0]):
            V[i] += step[col[i]]

    return {"blend": blend, "laplace": laplace, "closest": closest, "strain_push": strain_push,
            "apply_col": apply_col}
