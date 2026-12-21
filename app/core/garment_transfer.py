"""CPU garment transfer between two bodies of the same template topology (plan
``docs/superpowers/plans/2026-12-20-garment-transfer.md``, stage 0: the compute kernel, not wired in anywhere yet).

A garment really draped once on a template-fitted body (the *source*) is carried over to any other body with the
same ``topology_id`` (the *target*) without a drape: every garment vertex is anchored to the source body once
(``compute_anchor``) and rebuilt on the target body from the same body vertices (``transfer``).

Pure functions on numpy arrays: no storage, no Blender, no server.

Local frames. Every rotation below is built from a FULL local frame on source and target, never from the minimal
rotation between two normals: a frame is the body normal plus a body edge projected onto the tangent plane, the same
edge (same vertex indices) on both bodies because the topology is the same. Since an edge also turns under a mere
stretch or shear (a diagonal edge of a tube that grows more around than along), the target frame is then turned
back about its normal by the rotation part (2-D polar angle) of the local tangent deformation, fitted from the
anchor triangle's two edges (``bary_push``) or from the vertex's one-ring edges (``kernel_smooth``). Under a rigid
motion of the target body (rotation R, translation t) every edge and normal is R times the source one and the fitted
deformation is the identity, so every frame rotation is R and both modes give exactly ``P' = R P + t`` (up to
rounding); under a pure stretch along the surface's principal directions the frame rotation is the identity.

``bary_push``
    Each garment vertex P keeps its closest point Q on the source body as ``(tri, u, v, w)`` (barycentric on the
    template triangle), its offset ``h`` along the interpolated smooth normal n at Q and the tangential residual
    ``tan = P - Q - h n``. The frame at Q is n plus the triangle's edge AB projected onto the plane of n
    (polar-corrected, above). On the target:
    ``Q' = bary(tri, u, v, w)`` and ``P' = Q' + Rf (P - Q)``, Rf the frame rotation (it takes n to n'). Exact for any
    change that maps the anchor triangle and its normals consistently (uniform scale s: ``P' - sP = (1 - s)(P - Q)``);
    it follows every facet, so a triangle jump of Q (armpit, crotch) shows on the garment.

``kernel_smooth``
    Each garment vertex keeps its K nearest source body vertices (``nbr``) and weights ``phi``. Every anchor vertex k
    places P rigidly in its own frame (normal N_k plus the projected edge to a fixed one-ring neighbour: the next
    corner of k's lowest-index triangle; polar-corrected, above), ``X'_k + Rk (P - X_k)``, and the placements are
    blended with ``phi``.
    ``phi`` are Gaussian weights over the distance P - X_k made *linear-reproducing* (moving least squares of degree 1
    in the tangent plane at Q): ``sum phi = 1`` and ``sum phi x_k = 0`` for the anchors' tangent-plane coordinates x_k
    around Q. So a displacement that is affine along the surface (an axial stretch, a local shear) is reproduced
    exactly instead of being dragged towards the weighted centroid of the anchors. What remains is the curvature term
    of the blend: on a coaxial cylinder r -> R the result lies at radius ``R + h - (R - r) sum phi_k (1 - cos dtheta_k)``
    (derived in ``scripts/smoke_garment_transfer.py``). Where Q lies outside the anchor cloud (Mahalanobis length of
    the weighted centroid offset above 1) the correction is scaled back towards the plain Gaussian weights instead of
    extrapolating; by Cauchy-Schwarz ``sum |phi| <= 2`` always.

Displacement smoothing (``smooth_iters``, default 0). The rebuilt displacement ``V' - V`` can be smoothed on the garment's
edge graph (``smooth_iters`` Laplace passes, lambda 0.5, then ``smooth_iters // 2`` Taubin pairs 0.35 / -0.37, as in the
C3 spike) before the walls and the push-out. It smooths the DISPLACEMENT, not the positions, so the garment's own
shape never shrinks, and a constant displacement passes unchanged. It is not free either: on a curved garment the
neighbours' displacement vectors point apart (a radially growing tube: their mean is shorter by the cosine of the
angular step), so a growth lags, and at a hem the one-sided neighbourhood drags the boundary row towards the row above.
Whether its damping of triangle jumps is worth that is measured in stage 1, which sets the default.

Welding. Without ``n_single`` the garment is welded first (positions on a 1e-5 m grid; a UV seam's duplicates become
one vertex) and the result is scattered back, so coincident vertices stay coincident through every step. With
``n_single`` the garment must already be welded (the builder's welded positions, ``garment_template_build``); the
vertices are taken as they are.

Wall pairs. ``n_single`` = the builder's Solidify (exactly two layers: vertex i and i + n_single are one wall, so the
garment has 2 * n_single vertices and every wall is at most ``PAIR_MAX_M`` thick, else ValueError); 0 = a single sheet;
None = find them geometrically as in the C3 spike (mutual nearest neighbours 0.5-8 mm apart with opposing normals).
The member with the smaller source offset ``h`` is the wall's inner vertex. After the rebuild the outer member is set to
``inner' + t Rf_inner (G_outer - G_inner) / t``: its SOURCE direction turned with the inner anchor's frame rotation, so
the wall keeps its thickness and orientation. The rebuild turns a wall exactly as its anchor frame, so whether an outer
member lies below its inner one along the normal is a property of the SOURCE: ``wall_reversed_src`` in the anchor.

Push-out. Each column (a wall, or a single vertex) has the clearance target ``min(min_clearance_m, max(h_inner, 1 mm))``
(C3 spike: a piece that hugged the source body closer than the clearance is not widened). A column whose member
needs more than ``PUSH_TOL_M`` is moved by ONE vector: along the target normal at its neediest member's closest point,
by that member's need, times the column's relaxation factor omega (1 at the start). When a column's step turns
against its previous one (scalar product < 0: two body parts closer than twice the clearance, a crotch or between the
legs), its omega halves and the column counts as *pinched*: between two parallel plates g < 2 c apart the second step
lands it exactly in the middle (g/2 off both), where it stays. A vertex's clearance depends only on its own position
(the body does not move), so after the first pass only the moved columns are queried again. In a convex spot one pass
lands exactly; at a concave crease the foot point moves and the passes converge on it. The loop stops when no
non-pinched column needs more than ``PUSH_TOL_M`` (``push_converged`` True) or after ``push_passes`` (False, the
remaining need is ``push_need_max_mm``); ``pinched_share`` gives the pinched vertices, whose remaining clearance shows
in ``min_clearance_mm``. The sign of a
distance is the side of the *interpolated area-weighted vertex normal* at the closest point, never of one face
normal, so a single flipped body triangle among its neighbours does not turn a vertex "inside".

Skin weights are NOT computed here: ``JOINTS_0`` / ``WEIGHTS_0`` of a transferred garment are later taken over byte for
byte from the source garment, because its pose-shape deltas depend on exactly those weights.

Determinism: KD-trees only through ``fit_kernels.kdtree`` (its OpenMP threads follow ``fit_kernels.threads()`` once the
budget is explicit; pykdtree has no ``workers=`` argument). Every query row is computed on its own and every reduction
runs in a fixed order (``np.add.at``, explicit loops over K, no BLAS), so the result is bit for bit the same for any
thread count — on one machine: ``np.exp`` and friends may round differently between CPU generations (SIMD paths).
"""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

from app.core import fit_kernels

#: Version of the anchor bundle's layout and meaning; an anchor with another version must be recomputed.
ANCHOR_VERSION = 1

MODES = ("bary_push", "kernel_smooth")

#: Geometric wall-pair detection (no ``n_single``): partner distance band and opposing-normal limit (C3 spike). A
#: given ``n_single`` wall may not be thicker than PAIR_MAX_M either.
PAIR_MIN_M = 0.0005
PAIR_MAX_M = 0.008
PAIR_NORMAL_DOT = -0.5
#: Weld grid without ``n_single`` (metres).
WELD_M = 1e-5
#: Body vertices around a point whose incident triangles are searched for its closest point.
CLOSEST_K = 8
#: Push-out: at most this many passes; a column needing less than PUSH_TOL_M counts as clear.
PUSH_PASSES = 8
PUSH_TOL_M = 1e-6
#: Lower limit of a column's clearance target (a piece hugging the source closer than this is pushed to it).
CLEAR_FLOOR_M = 0.001

_EPS = 1e-12


class TopologyMismatch(ValueError):
    """Source and target body do not share the template topology: a transfer between them is meaningless."""


def topology_guard(src_topology_id: str, dst_topology_id: str, n_src: int, n_dst: int) -> None:
    """Hard refusal unless both bodies carry the same non-empty ``topology_id`` AND the same vertex count."""
    if not src_topology_id or not dst_topology_id:
        raise TopologyMismatch("topology_id missing on the source or the target body")
    if str(src_topology_id) != str(dst_topology_id):
        raise TopologyMismatch(f"topology_id differs: {src_topology_id} != {dst_topology_id}")
    if int(n_src) != int(n_dst):
        raise TopologyMismatch(f"vertex count differs: {int(n_src)} != {int(n_dst)}")


def faces_sha256(F: np.ndarray) -> str:
    """SHA-256 of the body faces as int64 rows (the anchor's guard against another face list)."""
    return hashlib.sha256(np.ascontiguousarray(F, np.int64).tobytes()).hexdigest()


# --- stretch_gate (numpy only, beside the Blender scripts; that directory is no Python package) -------------------

_SG: Dict[str, Any] = {}


def _stretch_gate():
    """``app/blender/scripts/stretch_gate.py``, loaded from its file once."""
    mod = _SG.get("mod")
    if mod is None:
        path = Path(__file__).resolve().parents[1] / "blender" / "scripts" / "stretch_gate.py"
        spec = importlib.util.spec_from_file_location("anima_stretch_gate", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SG["mod"] = mod
    return mod


# --- geometry helpers ------------------------------------------------------------------------------------------------

def _dot(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.einsum("ij,ij->i", a, b)


def _norm(v: np.ndarray) -> np.ndarray:
    return np.sqrt(_dot(v, v))


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(_norm(v), _EPS)[:, None]


def _finite(name: str, a: np.ndarray) -> np.ndarray:
    a = np.asarray(a, np.float64)
    if a.ndim != 2 or a.shape[1] != 3:
        raise ValueError(f"{name} must be an (n, 3) array, got {a.shape}")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name} holds non-finite values")
    return np.ascontiguousarray(a)


def vertex_normals(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    """Area-weighted unit vertex normals (``np.add.at``: a fixed summation order)."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    N = np.zeros_like(V)
    for c in range(3):
        np.add.at(N, F[:, c], fn)
    return _unit(N)


def _frame(n: np.ndarray, e: np.ndarray, e2: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Tangents (t1, t2) of the frame (t1, t2, n): t1 = edge ``e`` projected onto the plane of unit ``n``; ``e2`` where ``e``
    is (nearly) parallel to n; a fixed axis only when both are."""
    def proj(x):
        p = x - _dot(x, n)[:, None] * n
        return p, _norm(p) > 1e-9 * np.maximum(_norm(x), 1e-30)
    p1, ok1 = proj(e)
    p2, ok2 = proj(e2)
    ref = np.where((np.abs(n[:, 0]) < 0.9)[:, None], [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]])
    p3 = np.cross(n, ref)
    t1 = _unit(np.where(ok1[:, None], p1, np.where(ok2[:, None], p2, p3)))
    return t1, np.cross(n, t1)


def _twist(t1t: np.ndarray, t2t: np.ndarray, sxx, sxy, syy, m00, m01, m10, m11) -> Tuple[np.ndarray, np.ndarray]:
    """Target tangents turned by the rotation part of the tangent-plane deformation A = M S^-1 (S = sum x_s x_s^T,
    M = sum x_t x_s^T over edges in the source / target edge bases): the 2-D polar angle
    atan2(A10 - A01, A00 + A11). A pure stretch or shear then adds no twist about the normal, a rigid motion gives
    A = I. Where S is singular the edge bases are kept as they are."""
    det = sxx * syy - sxy * sxy
    ok = det > 1e-24 * np.maximum((sxx + syy) ** 2, 1e-300)
    det = np.where(ok, det, 1.0)
    i00, i01, i11 = syy / det, -sxy / det, sxx / det
    a00 = m00 * i00 + m01 * i01
    a01 = m00 * i01 + m01 * i11
    a10 = m10 * i00 + m11 * i01
    a11 = m10 * i01 + m11 * i11
    # det(A) < 0: the local patch is mirrored (a folded or flipped region); a reflection has no polar rotation, so
    # the edge bases are kept there (angle 0) instead of reading a twist out of it
    ok &= (a00 * a11 - a01 * a10) > 0.0
    th = np.where(ok, np.arctan2(a10 - a01, a00 + a11), 0.0)
    c, s = np.cos(th)[:, None], np.sin(th)[:, None]
    return c * t1t + s * t2t, c * t2t - s * t1t


def _carry(fs, ft, v: np.ndarray) -> np.ndarray:
    """Turn ``v`` from source frame ``fs = (t1, t2, n)`` into target frame ``ft`` (the frame rotation)."""
    a, b, c = _dot(v, fs[0]), _dot(v, fs[1]), _dot(v, fs[2])
    return a[:, None] * ft[0] + b[:, None] * ft[1] + c[:, None] * ft[2]


def _closest_on_triangles(P, A, B, C):
    """Barycentrics (u, v, w) of the closest point Q = uA + vB + wC of each P on its triangle (Ericson's regions,
    checked in his order)."""
    ab, ac = B - A, C - A
    ap, bp, cp = P - A, P - B, P - C
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    den = va + vb + vc
    den = np.where(np.abs(den) > 1e-30, den, 1.0)
    v = vb / den
    w = vc / den
    u = 1.0 - v - w
    done = np.zeros(len(P), bool)

    def put(mask, uu, vv, ww):
        m = mask & ~done
        for arr, val in ((u, uu), (v, vv), (w, ww)):
            arr[m] = val[m] if np.ndim(val) else val
        done[m] = True

    put((d1 <= 0) & (d2 <= 0), 1.0, 0.0, 0.0)
    put((d3 >= 0) & (d4 <= d3), 0.0, 1.0, 0.0)
    t = d1 / np.where(np.abs(d1 - d3) > 1e-30, d1 - d3, 1.0)
    put((vc <= 0) & (d1 >= 0) & (d3 <= 0), 1.0 - t, t, 0.0)
    put((d6 >= 0) & (d5 <= d6), 0.0, 0.0, 1.0)
    t = d2 / np.where(np.abs(d2 - d6) > 1e-30, d2 - d6, 1.0)
    put((vb <= 0) & (d2 >= 0) & (d6 <= 0), 1.0 - t, 0.0, t)
    e = (d4 - d3) + (d5 - d6)
    t = (d4 - d3) / np.where(np.abs(e) > 1e-30, e, 1.0)
    put((va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0), 0.0, 1.0 - t, t)
    return u, v, w


class _Body:
    """One body: positions, faces, smooth normals, per-vertex frames, KD-tree and vertex -> triangle CSR."""

    def __init__(self, V: np.ndarray, F: np.ndarray):
        self.V = np.ascontiguousarray(V, np.float64)
        self.F = np.asarray(F, np.int64)
        self.N = vertex_normals(self.V, self.F)
        self._tree = None
        self._vframe = None
        flat = self.F.ravel()
        order = np.argsort(flat, kind="stable")
        self.v2t = order // 3
        self.v2c = order % 3
        self.cnt = np.bincount(flat, minlength=len(self.V))
        self.off = np.zeros(len(self.V) + 1, np.int64)
        np.cumsum(self.cnt, out=self.off[1:])

    @property
    def tree(self):
        if self._tree is None:
            self._tree = fit_kernels.kdtree(self.V)
        return self._tree

    def vframe(self):
        """Per body vertex (t1, t2, N): the edge basis — the edge to the next corner of its lowest-index triangle (the
        corner after that as fallback), the same vertex indices on every body of the topology."""
        if self._vframe is None:
            has = self.cnt > 0
            first = np.where(has, self.off[:-1], 0)
            t = self.v2t[first]
            c = self.v2c[first]
            a = self.F[t, (c + 1) % 3]
            b = self.F[t, (c + 2) % 3]
            e1 = np.where(has[:, None], self.V[a] - self.V, 0.0)
            e2 = np.where(has[:, None], self.V[b] - self.V, 0.0)
            t1, t2 = _frame(self.N, e1, e2)
            self._vframe = (t1, t2, self.N)
        return self._vframe

    def knn(self, P: np.ndarray, k: int) -> Tuple[np.ndarray, np.ndarray]:
        d, i = self.tree.query(np.ascontiguousarray(P, np.float64), k=int(k))
        d = np.asarray(d, np.float64).reshape(len(P), int(k))
        i = np.asarray(i, np.int64).reshape(len(P), int(k))
        return d, i

    def closest(self, P: np.ndarray, chunk: int = 8192) -> Dict[str, np.ndarray]:
        """Closest point on the triangles incident to the ``CLOSEST_K`` nearest vertices: triangle, barycentrics,
        point, interpolated unit normal and signed distance (the sign is the side of that smooth normal)."""
        P = np.ascontiguousarray(P, np.float64)
        n = len(P)
        tri = np.zeros(n, np.int64)
        bu, bv, bw = np.zeros(n), np.zeros(n), np.zeros(n)
        k = min(CLOSEST_K, len(self.V))
        for s in range(0, n, chunk):
            e = min(n, s + chunk)
            _, nb = self.knn(P[s:e], k)
            nbf = nb.ravel()
            cnt = self.cnt[nbf]
            if np.any(cnt.reshape(e - s, k).sum(1) == 0):
                raise ValueError("a point has no triangle candidate (its nearest body vertices belong to no face)")
            total = int(cnt.sum())
            p_rep = np.repeat(np.repeat(np.arange(s, e), k), cnt)
            intra = np.arange(total) - np.repeat(np.cumsum(cnt) - cnt, cnt)
            t_rep = self.v2t[np.repeat(self.off[nbf], cnt) + intra]
            Ft = self.F[t_rep]
            A, B, C = self.V[Ft[:, 0]], self.V[Ft[:, 1]], self.V[Ft[:, 2]]
            u, v, w = _closest_on_triangles(P[p_rep], A, B, C)
            d = P[p_rep] - (u[:, None] * A + v[:, None] * B + w[:, None] * C)
            order = np.lexsort((t_rep, _dot(d, d), p_rep))   # a tie goes to the lowest triangle index
            ps = p_rep[order]
            first = np.ones(len(ps), bool)
            first[1:] = ps[1:] != ps[:-1]
            pick = order[first]
            ids = p_rep[pick]
            tri[ids] = t_rep[pick]
            bu[ids], bv[ids], bw[ids] = u[pick], v[pick], w[pick]
        return self.at(tri, bu, bv, bw, P)

    def at(self, tri, u, v, w, P=None) -> Dict[str, np.ndarray]:
        """Surface point, interpolated unit normal and frame tangents (edge AB) at barycentrics, and the signed
        distance of ``P``."""
        Ft = self.F[tri]
        A, B, C = self.V[Ft[:, 0]], self.V[Ft[:, 1]], self.V[Ft[:, 2]]
        Q = u[:, None] * A + v[:, None] * B + w[:, None] * C
        nq = _unit(u[:, None] * self.N[Ft[:, 0]] + v[:, None] * self.N[Ft[:, 1]] + w[:, None] * self.N[Ft[:, 2]])
        t1, t2 = _frame(nq, B - A, C - A)
        out = {"tri": tri, "u": u, "v": v, "w": w, "Q": Q, "n": nq, "frame": (t1, t2, nq)}
        if P is not None:
            d = P - Q
            dist = _norm(d)
            out["sd"] = np.where(_dot(d, nq) < 0.0, -dist, dist)
        return out

    def ring_length(self, tri: np.ndarray) -> np.ndarray:
        """Summed edge lengths of every triangle touching one of the three corners of each ``tri`` (each such triangle
        once): the local body scale's numerator, same triangle set on every body of the topology."""
        F = self.F
        el = (_norm(self.V[F[:, 1]] - self.V[F[:, 0]]) + _norm(self.V[F[:, 2]] - self.V[F[:, 1]])
              + _norm(self.V[F[:, 0]] - self.V[F[:, 2]]))
        ut, inv = np.unique(tri, return_inverse=True)
        corners = F[ut].ravel()
        cnt = self.cnt[corners]
        row = np.repeat(np.repeat(np.arange(len(ut)), 3), cnt)
        intra = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        cand = self.v2t[np.repeat(self.off[corners], cnt) + intra]
        pairs = np.unique(row * len(F) + cand)
        r, t = pairs // len(F), pairs % len(F)
        s = np.zeros(len(ut))
        np.add.at(s, r, el[t])
        return s[inv.ravel()]


def _vertex_frames(src: _Body, dst: _Body):
    """Per body vertex the source frame and the matching target frame: edge bases, the target's turned by the polar
    angle of the one-ring's tangent deformation (every edge of every incident triangle, from the vertex)."""
    fs, ft = src.vframe(), dst.vframe()
    flat = src.F.ravel()
    order = np.argsort(flat, kind="stable")
    v = flat[order]
    t, c = order // 3, order % 3
    acc = np.zeros((len(src.V), 7))
    for nxt in (1, 2):
        o = src.F[t, (c + nxt) % 3]
        es, et = src.V[o] - src.V[v], dst.V[o] - dst.V[v]
        xs, ys = _dot(es, fs[0][v]), _dot(es, fs[1][v])
        xt, yt = _dot(et, ft[0][v]), _dot(et, ft[1][v])
        np.add.at(acc, v, np.stack([xs * xs, xs * ys, ys * ys, xt * xs, xt * ys, yt * xs, yt * ys], 1))
    t1, t2 = _twist(ft[0], ft[1], *acc.T)
    return fs, (t1, t2, ft[2])


def _tri_frames(s_at, t_at, src: _Body, dst: _Body, tri):
    """The anchor triangles' source frames and the matching target frames (target edge basis turned by the polar
    angle of the triangle's own tangent deformation, edges AB and AC)."""
    fs, ft = s_at["frame"], t_at["frame"]
    Ft = src.F[tri]
    acc = np.zeros((len(tri), 7))
    for k in (1, 2):
        es = src.V[Ft[:, k]] - src.V[Ft[:, 0]]
        et = dst.V[Ft[:, k]] - dst.V[Ft[:, 0]]
        xs, ys = _dot(es, fs[0]), _dot(es, fs[1])
        xt, yt = _dot(et, ft[0]), _dot(et, ft[1])
        acc += np.stack([xs * xs, xs * ys, ys * ys, xt * xs, xt * ys, yt * xs, yt * ys], 1)
    t1, t2 = _twist(ft[0], ft[1], *acc.T)
    return fs, (t1, t2, ft[2])


# --- garment preparation -------------------------------------------------------------------------------------------

def _weld(G: np.ndarray, GF: np.ndarray):
    """Positions on the WELD_M grid -> (unique vertices, faces on them without degenerate ones, inverse map)."""
    q = np.round(G / WELD_M).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    inv = inv.ravel()
    Gw = G[first]
    Fw = inv[GF]
    ok = (Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2]) & (Fw[:, 2] != Fw[:, 0])
    return Gw, Fw[ok], inv.astype(np.int64)


def _walls(G: np.ndarray, GF: np.ndarray, h: np.ndarray, n_single: Optional[int]) -> Tuple[np.ndarray, np.ndarray]:
    """``(inner, thick)`` per garment vertex: its wall's inner vertex (-1: no wall) and its source distance to it
    (0 for the inner vertex itself)."""
    n = len(G)
    inner = np.full(n, -1, np.int64)
    idx = np.arange(n)
    if n_single is not None:
        ns = int(n_single)
        if ns <= 0:
            return inner, np.zeros(n)
        if n != 2 * ns:
            raise ValueError(f"n_single={ns}: a Solidify wall has exactly 2 * n_single vertices, the garment has {n}")
        a, b = idx[:ns], idx[ns:]
        a_in = (h[a] <= h[b])                                    # the smaller offset; layer 0 on a tie
        inn = np.where(a_in, a, b)
        inner[a] = inn
        inner[b] = inn
    else:
        N = vertex_normals(G, GF)
        k = min(6, n)
        d, j = fit_kernels.kdtree(G).query(G, k=k)
        d = np.asarray(d, np.float64).reshape(n, k)
        j = np.asarray(j, np.int64).reshape(n, k)
        pair = np.full(n, -1, np.int64)
        for r in range(1, k):
            jj = j[:, r]
            ok = (pair < 0) & (d[:, r] >= PAIR_MIN_M) & (d[:, r] <= PAIR_MAX_M) & (_dot(N, N[jj]) < PAIR_NORMAL_DOT)
            pair[ok] = jj[ok]
        p = np.maximum(pair, 0)
        mutual = (pair >= 0) & (pair[p] == idx)
        i_am_inner = (h < h[p]) | ((h == h[p]) & (idx < p))
        inner[mutual] = np.where(i_am_inner, idx, p)[mutual]
    has = inner >= 0
    thick = np.zeros(n)
    thick[has] = _norm(G[has] - G[inner[has]])
    if n_single is not None and thick.max(initial=0.0) > PAIR_MAX_M:
        raise ValueError(f"n_single={int(n_single)}: a wall is {thick.max() * 1000:.2f} mm thick "
                         f"(limit {PAIR_MAX_M * 1000:.0f} mm) — not the builder's Solidify pairing")
    return inner, thick


# --- anchor ----------------------------------------------------------------------------------------------------------

def compute_anchor(garment_V: np.ndarray, garment_F: np.ndarray, body_V: np.ndarray, body_F: np.ndarray, *,
                   mode: str, n_single: Optional[int] = None, k: int = 48, sigma_m: float = 0.055
                   ) -> Dict[str, np.ndarray]:
    """Anchor a garment on its source body (once per garment). Returns a dict of numpy arrays (``np.savez``-able):
    ``mode``, ``anchor_version``, ``n_body``, ``body_F_sha256``, the source body, the (welded) garment and ``weld_inv``,
    ``tri/u/v/w``, ``h``, ``tan``, ``wall_inner/wall_t``, ``wall_reversed_src`` and for ``kernel_smooth`` also ``nbr``
    (int32), ``phi``, ``k``,
    ``sigma_m``.

    ``n_single``: the builder's Solidify (2 * n_single vertices, i and i + n_single one wall; the garment must be
    welded already), 0 = a single sheet, None = find walls geometrically. ``k`` / ``sigma_m``: the kernel.
    """
    if mode not in MODES:
        raise ValueError(f"unknown transfer mode {mode!r} (expected one of {MODES})")
    G0 = _finite("garment_V", garment_V)
    GF0 = np.asarray(garment_F, np.int64)
    BV = _finite("body_V", body_V)
    BF = np.asarray(body_F, np.int64)
    if n_single is not None and int(n_single) > 0:
        G, GF, inv = G0, GF0, np.arange(len(G0), dtype=np.int64)
    else:
        G, GF, inv = _weld(G0, GF0)
    body = _Body(BV, BF)
    c = body.closest(G)
    off = G - c["Q"]
    h = _dot(off, c["n"])
    inner, thick = _walls(G, GF, h, n_single)
    a: Dict[str, np.ndarray] = {
        "mode": np.array(mode),
        "anchor_version": np.array(ANCHOR_VERSION, np.int64),
        "n_body": np.array(len(body.V), np.int64),
        "body_F_sha256": np.array(faces_sha256(BF)),
        "body_V_src": body.V,
        "garment_V": G,
        "garment_F": GF,
        "weld_inv": inv,
        "tri": c["tri"], "u": c["u"], "v": c["v"], "w": c["w"],
        "h": h, "tan": off - h[:, None] * c["n"],
        "wall_inner": inner, "wall_t": thick,
        "wall_reversed_src": np.array(_reversed_share(G, inner, c["n"])),
    }
    if mode == "kernel_smooth":
        a.update(_kernel_weights(G, body, c["Q"], c["n"], int(min(k, len(body.V))), float(sigma_m)))
    return a


def _reversed_share(G, inner, n_foot) -> float:
    """Share of outer wall members lying below their inner vertex along the inner vertex's source normal."""
    mem = (inner >= 0) & (inner != np.arange(len(G)))
    if not np.any(mem):
        return 0.0
    return float((_dot(G[mem] - G[inner[mem]], n_foot[inner[mem]]) < 0.0).mean())


def _kernel_weights(G, body: _Body, Q, nq, kk: int, sigma: float) -> Dict[str, np.ndarray]:
    """K nearest body vertices and their linear-reproducing Gaussian weights (module docstring)."""
    n = len(G)
    dist, nbr = body.knn(G, kk)
    if np.any(body.cnt[nbr] == 0):
        raise ValueError("a kernel neighbour belongs to no body triangle (no frame, no normal)")
    d2 = dist * dist
    w = np.exp(-0.5 * (d2 - d2[:, :1]) / (sigma * sigma))        # relative to the nearest: no underflow to 0 / 0
    ws = np.zeros(n)
    for j in range(kk):
        ws += w[:, j]
    w = w / ws[:, None]
    t1 = _frame(nq, np.zeros_like(nq), np.zeros_like(nq))[0]     # any tangent basis: phi does not depend on it
    t2 = np.cross(nq, t1)
    x = np.empty((n, kk))
    y = np.empty((n, kk))
    for j in range(kk):
        rel = body.V[nbr[:, j]] - Q
        x[:, j] = _dot(rel, t1)
        y[:, j] = _dot(rel, t2)
    mx, my = np.zeros(n), np.zeros(n)
    for j in range(kk):
        mx += w[:, j] * x[:, j]
        my += w[:, j] * y[:, j]
    cxx, cxy, cyy = np.zeros(n), np.zeros(n), np.zeros(n)
    for j in range(kk):
        dx, dy = x[:, j] - mx, y[:, j] - my
        cxx += w[:, j] * dx * dx
        cxy += w[:, j] * dx * dy
        cyy += w[:, j] * dy * dy
    reg = 1e-12 * (cxx + cyy) + 1e-24
    cxx, cyy = cxx + reg, cyy + reg
    det = cxx * cyy - cxy * cxy
    det = np.where(det > 1e-40, det, 1e-40)
    gx = (cyy * mx - cxy * my) / det                             # g = C^-1 m
    gy = (cxx * my - cxy * mx) / det
    maha = mx * gx + my * gy
    damp = np.where(maha > 1.0, 1.0 / np.maximum(maha, _EPS), 1.0)
    gx, gy = gx * damp, gy * damp
    phi = w * (1.0 - ((x - mx[:, None]) * gx[:, None] + (y - my[:, None]) * gy[:, None]))
    return {"nbr": nbr.astype(np.int32), "phi": phi, "k": np.array(kk, np.int64), "sigma_m": np.array(sigma)}


# --- transfer --------------------------------------------------------------------------------------------------------

def _smooth_displacement(D: np.ndarray, GF: np.ndarray, iters: int) -> np.ndarray:
    """``iters`` Laplace passes (lambda 0.5), then ``iters // 2`` Taubin pairs (0.35 / -0.37) on the displacement field.
    Each step adds ``lambda * sum_j (D_j - D_i) / deg_i``: a constant field gives exactly zero."""
    E = np.concatenate([GF[:, [0, 1]], GF[:, [1, 2]], GF[:, [2, 0]]])
    E = np.unique(np.sort(E, axis=1), axis=0)
    src = np.concatenate([E[:, 0], E[:, 1]])
    dst = np.concatenate([E[:, 1], E[:, 0]])
    deg = np.maximum(np.bincount(src, minlength=len(D)), 1).astype(np.float64)
    D = D.copy()

    def step(lam):
        acc = np.zeros_like(D)
        np.add.at(acc, src, D[dst] - D[src])
        return D + lam * acc / deg[:, None]

    for _ in range(int(iters)):
        D = step(0.5)
    for _ in range(int(iters) // 2):
        D = step(0.35)
        D = step(-0.37)
    return D


def _push_out(V, body: _Body, inner, target_col, passes: int):
    """Columns below their clearance target moved as one, with a relaxation factor per column (module docstring).
    Returns (V, pushed, pinched, passes, converged, sd, need)."""
    V = V.copy()
    n = len(V)
    idx = np.arange(n)
    col = np.where(inner >= 0, inner, idx)
    heads = np.flatnonzero(col == idx)
    target = target_col[col]
    c = body.closest(V)
    sd, nrm = c["sd"], c["n"]
    pushed = np.zeros(n, bool)
    pinched = np.zeros(n, bool)                                  # per column head
    omega = np.ones(n)
    prev = np.zeros((n, 3))
    used = 0
    while True:
        need = target - sd
        open_ = (need > PUSH_TOL_M) & ~pinched[col]
        if not np.any(open_) or used >= int(passes):
            break
        used += 1
        need_p = np.where(need > PUSH_TOL_M, need, 0.0)
        order = np.lexsort((idx, -need_p, col))                  # per column: largest need first, then index
        cs = col[order]
        first = np.ones(n, bool)
        first[1:] = cs[1:] != cs[:-1]
        lead = np.full(n, -1, np.int64)
        lead[cs[first]] = order[first]
        lh = lead[heads]
        step = need_p[lh][:, None] * nrm[lh]
        mov_h = need_p[lh] > 0.0
        rev = mov_h & (_dot(step, prev[heads]) < 0.0)            # the step turned against the previous one: a gap
        hr = heads[rev]
        omega[hr] *= 0.5
        pinched[hr] = True
        step = step * omega[heads][:, None]
        prev[heads[mov_h]] = step[mov_h]
        S = np.zeros((n, 3))
        S[heads[mov_h]] = step[mov_h]
        moving_h = np.zeros(n, bool)
        moving_h[heads[mov_h]] = True
        moving = moving_h[col]
        V[moving] += S[col][moving]
        pushed |= moving
        m = np.flatnonzero(moving)                               # only they changed: requery them alone
        cm = body.closest(V[m])
        sd[m], nrm[m] = cm["sd"], cm["n"]
    need = target - sd
    pin_v = pinched[col]
    conv = bool(np.where(pin_v, 0.0, need).max(initial=0.0) <= PUSH_TOL_M)
    return V, pushed, pin_v, used, conv, sd, need


def _metrics(a, V, src: _Body, dst: _Body, fs_q, ft_q, sd, need, pushed, pinched, used, converged) -> Dict[str, Any]:
    G, GF = a["garment_V"], a["garment_F"]
    n = len(V)
    inside = sd < 0.0
    # flips: the source face normal turned by its first corner's anchor frame, against the rebuilt face normal
    fsn = np.cross(G[GF[:, 1]] - G[GF[:, 0]], G[GF[:, 2]] - G[GF[:, 0]])
    ftn = np.cross(V[GF[:, 1]] - V[GF[:, 0]], V[GF[:, 2]] - V[GF[:, 0]])
    area = 0.5 * _norm(fsn)
    c0 = GF[:, 0]
    expect = _carry(tuple(x[c0] for x in fs_q), tuple(x[c0] for x in ft_q), _unit(fsn))
    valid = area > 1e-14
    flip = valid & (_dot(_unit(ftn), expect) < 0.0)
    a_all = float(area[valid].sum())
    # stretch against the local body scale: the summed edge lengths of all triangles at the anchor triangle's corners
    tri = a["tri"]
    scale_v = dst.ring_length(tri) / np.maximum(src.ring_length(tri), _EPS)
    E = np.concatenate([GF[:, [0, 1]], GF[:, [1, 2]], GF[:, [2, 0]]])
    E = np.unique(np.sort(E, axis=1), axis=0)
    l0 = _norm(G[E[:, 1]] - G[E[:, 0]])
    l1 = _norm(V[E[:, 1]] - V[E[:, 0]])
    gate, every = _stretch_gate().stretch(l0 * 0.5 * (scale_v[E[:, 0]] + scale_v[E[:, 1]]), l1)
    inner, t0 = a["wall_inner"], a["wall_t"]
    mem = (inner >= 0) & (inner != np.arange(n))
    if np.any(mem):
        dv = V[mem] - V[inner[mem]]
        terr = float(np.abs(_norm(dv) - t0[mem]).max() * 1000.0)
    else:
        terr = 0.0
    return {
        "device": "cpu",
        "mode": str(a["mode"]),
        "n_garment": int(len(a["weld_inv"])),
        "n_welded": int(n),
        "n_wall_members": int(mem.sum()),
        "inside_share": float(inside.mean()) if n else 0.0,
        "max_penetration_mm": float(-sd[inside].min() * 1000.0) if np.any(inside) else 0.0,
        "min_clearance_mm": float(sd.min() * 1000.0) if n else 0.0,
        "pushed_share": float(pushed.mean()) if n else 0.0,
        "push_passes": int(used),
        "push_converged": bool(converged),
        "pinched_share": float(pinched.mean()) if n else 0.0,
        "push_need_max_mm": float(max(np.where(pinched, 0.0, need).max(initial=0.0), 0.0) * 1000.0),
        "flip_area_share": float(area[flip].sum() / a_all) if a_all > 0 else 0.0,
        "stretch_max": float(gate.max()) if len(gate) else 1.0,
        "stretch_p99": float(np.percentile(every, 99)) if len(every) else 1.0,
        "stretch_p01": float(np.percentile(every, 1)) if len(every) else 1.0,
        "thickness_err_mm": terr,
    }


def transfer(anchor: Dict[str, np.ndarray], body_V_dst: np.ndarray, body_F: np.ndarray, *,
             min_clearance_m: float = 0.002, push_passes: int = PUSH_PASSES, smooth_iters: int = 0
             ) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Rebuild the anchored garment on ``body_V_dst`` (same template faces ``body_F``). Returns ``(V_dst, metrics)``,
    V_dst in the caller's original vertex order (welded duplicates scattered back).

    Metrics: ``inside_share``, ``flip_area_share``, ``stretch_max`` / ``stretch_p99`` / ``stretch_p01`` (against the local
    body scale, through ``stretch_gate.stretch``), ``thickness_err_mm``, ``min_clearance_mm``,
    ``pushed_share``, ``pinched_share``, ``push_passes``, ``push_converged``, ``push_need_max_mm``, ``device: "cpu"``.
    ``push_passes=0`` returns the raw rebuild
    (smoothing and walls applied, no push-out), for measuring only. Skin weights stay the source garment's."""
    if int(anchor["anchor_version"]) != ANCHOR_VERSION:
        raise ValueError(f"anchor version {int(anchor['anchor_version'])} != {ANCHOR_VERSION}: recompute it")
    BV = _finite("body_V_dst", body_V_dst)
    F = np.asarray(body_F, np.int64)
    if len(BV) != int(anchor["n_body"]):
        raise TopologyMismatch(f"target body has {len(BV)} vertices, the anchor {int(anchor['n_body'])}")
    if faces_sha256(F) != str(anchor["body_F_sha256"]):
        raise TopologyMismatch("target body faces differ from the anchor's (body_F_sha256)")
    src = _Body(anchor["body_V_src"], F)
    dst = _Body(BV, F)
    G = anchor["garment_V"]
    mode = str(anchor["mode"])
    tri, u, v, w = anchor["tri"], anchor["u"], anchor["v"], anchor["w"]
    s_at = src.at(tri, u, v, w)
    t_at = dst.at(tri, u, v, w)
    fs_q, ft_q = _tri_frames(s_at, t_at, src, dst, tri)
    if mode == "bary_push":
        V = t_at["Q"] + _carry(fs_q, ft_q, G - s_at["Q"])
    elif mode == "kernel_smooth":
        nbr, phi = anchor["nbr"].astype(np.int64), anchor["phi"]
        fs_v, ft_v = _vertex_frames(src, dst)
        V = np.zeros_like(G)
        for j in range(nbr.shape[1]):
            kj = nbr[:, j]
            rel = G - src.V[kj]
            V += phi[:, j:j + 1] * (dst.V[kj] + _carry(tuple(x[kj] for x in fs_v), tuple(x[kj] for x in ft_v), rel))
    else:
        raise ValueError(f"unknown transfer mode {mode!r}")
    if smooth_iters > 0:
        V = G + _smooth_displacement(V - G, anchor["garment_F"], smooth_iters)
    # walls: the outer member at its source offset from the inner one, turned with the inner anchor's frame
    inner = anchor["wall_inner"]
    mem = (inner >= 0) & (inner != np.arange(len(V)))
    if np.any(mem):
        ii = inner[mem]
        V[mem] = V[ii] + _carry(tuple(x[ii] for x in fs_q), tuple(x[ii] for x in ft_q), G[mem] - G[ii])
    col_inner = np.where(inner >= 0, inner, np.arange(len(V)))
    # the clearance target, read per column at its inner vertex: target_col[col_inner]
    target_col = np.minimum(float(min_clearance_m), np.maximum(anchor["h"], CLEAR_FLOOR_M))
    if push_passes > 0:
        V, pushed, pinched, used, conv, sd, need = _push_out(V, dst, inner, target_col, push_passes)
    else:
        sd = dst.closest(V)["sd"]
        need = target_col[col_inner] - sd
        pushed, pinched, used = np.zeros(len(V), bool), np.zeros(len(V), bool), 0
        conv = bool(need.max(initial=0.0) <= PUSH_TOL_M)
    m = _metrics(anchor, V, src, dst, fs_q, ft_q, sd, need, pushed, pinched, used, conv)
    return V[anchor["weld_inv"]], m
