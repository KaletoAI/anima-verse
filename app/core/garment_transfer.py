"""Garment transfer between two bodies of the same template topology (plan
``docs/superpowers/plans/2026-12-20-garment-transfer.md``; stage 1: the source bundle, ``garment_transfer_bundle``, and the
judgement, ``judge_transfer``; the build path is ``garment_transfer_build``).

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
Its default for real pieces is ``garment_transfer_bundle.DEFAULT_SMOOTH_ITERS`` (measured there).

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

Clearance target. Each column (a wall, or a single vertex) has the stage-0 target ``min(min_clearance_m, max(h_inner,
1 mm))`` (C3 spike: a piece that hugged the source body closer than the clearance is not widened); a face sample
(``_face_samples``) its own source clearance under the same cap. ``keep_offset=True`` instead keeps the SOURCE offset
``max(h_inner, 1 mm)`` wherever the target has room for it: a probe push to the source offset finds the columns it pinches
(two body sides closer than twice the offset, a crotch) and those fall back to the stage-0 target, so no column is held
closer than before and none is pushed further than the target allows (``offset_capped_share``). It is off by default:
measured 2026-12-22 on 8 real transfers it lifts columns one by one and adds creases (strongly bent edges on Kai's top
on Kira +10.5 points against +5.5 with the stage-0 target), while the face samples and the strain limit alone already
leave no rest-pose poke (Kai's top on Kira: 11.6 % with neither, 0 with both).

Strain limiting (``strain_limit``, default ``STRAIN_LIMIT``). Every edge between two columns is held within
[1 / STRAIN_LIMIT, STRAIN_LIMIT] x its predicted length (Stretch metric, below) by ``STRAIN_ROUNDS`` rounds of
``STRAIN_STEPS`` Jacobi passes, each pass followed by a linearised push of every column onto its clearance target, each
round closed by the exact push-out. Without it a growth the rebuild concentrates in a few rows (crotch, hem, underbust)
shows as edges 2-3x their length.

Waviness metric. Inside and poke miss a transfer whose cloth crumples where the native drape lay smooth (wide trouser
legs pressed into creases). Two numbers catch it: ``bend_share`` is the share of interior edges whose two faces meet at
more than BEND_DEG (8 deg), on the target; ``bend_gain`` is that share minus the same share on the source drape — a
transfer may make the cloth smoother, never much rougher. ``normal_dev_p99_deg`` / ``normal_dev_share`` compare each face's
normal with the source normal carried by its anchor frame (the body's own turn taken out) and are reported only: two
correct drapes on two bodies already differ there by tens of degrees. Measured 2026-12-22, the strain limit does not
smooth creases away; the source-offset clearance (``keep_offset``) adds some, which is why it is off by default.

Push-out. A column whose member
needs more than ``PUSH_TOL_M`` is moved by ONE vector: along the target normal at its neediest member's closest point,
by that member's need, times the column's relaxation factor omega (1 at the start). When a column's step turns
against its previous one (scalar product < 0: two body parts closer than twice the clearance, a crotch or between the
legs), its omega halves and the column counts as *pinched*: between two parallel plates g < 2 c apart the second step
lands it exactly in the middle (g/2 off both), where it stays. A vertex's clearance depends only on its own position
(the body does not move), so after the first pass only the moved columns are queried again. In a convex spot one pass
lands exactly; at a concave crease the foot point moves and the passes converge on it. The loop stops when no
non-pinched column needs more than ``PUSH_TOL_M`` (``push_converged`` True) or after ``push_passes`` (False, the
remaining need is ``push_need_max_mm``); ``pinched_share`` gives the pinched vertices, whose remaining clearance shows
in ``min_clearance_mm``. Besides the rows, the points between them are probed (``_face_samples``: face centroids and edge
midpoints of the inner layer); a sample's need moves all its corners' columns. The sign of a
distance is the side of the *interpolated area-weighted vertex normal* at the closest point, never of one face
normal, so a single flipped body triangle among its neighbours does not turn a vertex "inside".

Stretch metric. An edge is measured against the length the BODY's deformation predicts for it: the source edge mapped
by the body's deformation gradient (``_vertex_J``, per body vertex the least-squares map of its one-ring edges and normal,
interpolated at the row's anchor point), averaged over its two ends (``_predicted_lengths``). A tube that grows around but
not along predicts exactly that per direction.

Skin weights: ``transfer`` moves positions only. ``transfer_weights`` carries the source garment's weights to the target:
its own weights plus the change of the BODY's weights under it (target minus source, interpolated with the anchor's
weights, filled like the positions where the target lacks a vertex), folded onto the target skeleton.

Pose shapes: ``carry_deltas`` carries the source drape's correctives by the body's deformation gradient; their driver
directions are read off the target armature by the ``measure_only`` run.

Surplus cloth: ``squash_by_zone`` (per body zone, against the flat pattern) catches what ``bend_gain`` averages away: a
bust's cloth pressed onto a flat chest.

Determinism: KD-trees only through ``fit_kernels.kdtree`` (its OpenMP threads follow ``fit_kernels.threads()`` once the
budget is explicit; pykdtree has no ``workers=`` argument). Every query row is computed on its own and every reduction
runs in a fixed order (``np.add.at`` / ``np.bincount``, explicit loops over K, an explicit 3x3 inverse, no BLAS), so the result is bit for bit the same for any
thread count — on one machine: ``np.exp`` and friends may round differently between CPU generations (SIMD paths).
"""
from __future__ import annotations

import hashlib
import importlib.util
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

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
#: Strain limiting (``transfer`` step 5): every edge between two columns is held within [1 / STRAIN_LIMIT, STRAIN_LIMIT] x
#: the length the body's deformation predicts for it. 1.15 is a SETTING, not a derivation: it sits inside the native
#: spread of two correct drapes of one piece (Kai's and Kira's skirt, one builder topology: edge ratio p99 1.19 / p01
#: 0.81, measured 2026-12-22) and leaves the final push-out room under the gate's 1.3. Because the limit clips the
#: edges first, the stretch gates (``stretch_max`` / ``stretch_p99`` / ``stretch_p01`` in ``TRANSFER_LIMITS``) measure only
#: what is left after it: the stretch the push-out puts back and what the limit could not resolve (a crotch).
STRAIN_LIMIT = 1.15
#: Jacobi passes of the strain limit: STRAIN_ROUNDS rounds of STRAIN_STEPS, the closest points requeried per round.
STRAIN_ROUNDS = 3
STRAIN_STEPS = 30
#: An edge within this of its band counts as held.
STRAIN_TOL_M = 1e-7
#: Waviness metrics (§§_metrics§§): a face whose normal is more than NORMAL_DEV_DEG off its frame-carried source normal; an
#: edge bent sharper than BEND_DEG (§§bend_share§§ / §§bend_gain§§).
NORMAL_DEV_DEG = 25.0
BEND_DEG = 8.0
#: Lower limit of a column's clearance target (a piece hugging the source closer than this is pushed to it).
CLEAR_FLOOR_M = 0.001

_EPS = 1e-12


class TopologyMismatch(ValueError):
    """Source and target body do not share the template topology: a transfer between them is meaningless."""


class AnchorMissing(ValueError):
    """The anchor needs template vertices the target body lacks and ``fill_missing`` could not stand in for."""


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


def fill_missing(src_V: np.ndarray, dst_V: np.ndarray, F: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Stand-ins for the template vertices the TARGET lacks (NaN rows) but the source has: the source position plus a
    harmonic displacement — every filled vertex's displacement (target - source) is the mean of its template-edge
    neighbours' (the discrete Laplace equation over the template's edges among the source's vertices, Dirichlet on
    the vertices both bodies have; one sparse direct solve, deterministic). A cut-out patch (an inset part) thus
    follows its surroundings' change smoothly; a patch with no neighbour both bodies have stays NaN. Returns
    ``(dst_V with the stand-ins, filled mask)``; without such vertices ``dst_V`` itself and an all-False mask. Any number
    of columns (positions: 3; ``transfer_weights``: one per joint)."""
    src_ok = np.isfinite(src_V).all(1)
    dst_ok = np.isfinite(dst_V).all(1)
    todo = src_ok & ~dst_ok
    filled = np.zeros(len(dst_V), bool)
    if not np.any(todo):
        return dst_V, filled
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import spsolve
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    E = np.unique(np.sort(E, axis=1), axis=0)
    E = E[src_ok[E].all(1)]
    E = np.concatenate([E, E[:, ::-1]])                          # both directions
    E = E[todo[E[:, 0]]]                                         # rows: the vertices to fill
    unk = np.flatnonzero(todo)
    pos = np.full(len(dst_V), -1, np.int64)
    pos[unk] = np.arange(len(unk))
    known = dst_ok[E[:, 1]]
    deg = np.bincount(pos[E[:, 0]], minlength=len(unk)).astype(np.float64)
    inner = E[~known]
    n = len(unk)
    A_uu = coo_matrix((np.ones(len(inner)), (pos[inner[:, 0]], pos[inner[:, 1]])), shape=(n, n)).tocsr()
    # a patch can be filled only when one of its vertices has a neighbour both bodies have
    _, comp = connected_components(A_uu, directed=False)
    edge = np.zeros(n, bool)
    edge[pos[E[known, 0]]] = True
    good_comp = np.zeros(comp.max() + 1, bool)
    good_comp[comp[edge]] = True
    good = good_comp[comp]
    if not np.any(good):
        return dst_V, filled
    keep = np.flatnonzero(good)
    re = np.full(n, -1, np.int64)
    re[keep] = np.arange(len(keep))
    sel = good[pos[inner[:, 0]]]
    m = len(keep)
    A = (coo_matrix((deg[keep], (np.arange(m), np.arange(m))), shape=(m, m))
         - coo_matrix((np.ones(int(sel.sum())), (re[pos[inner[sel, 0]]], re[pos[inner[sel, 1]]])), shape=(m, m))).tocsc()
    kn = E[known]
    kn = kn[good[pos[kn[:, 0]]]]
    D = np.where(dst_ok[:, None], np.asarray(dst_V, np.float64) - np.where(src_ok[:, None], src_V, 0.0), 0.0)
    b = np.zeros((m, D.shape[1]))
    np.add.at(b, re[pos[kn[:, 0]]], D[kn[:, 1]])
    X = np.asarray(spsolve(A, b)).reshape(m, D.shape[1])
    out = np.array(dst_V, np.float64, copy=True)
    idx = unk[keep]
    out[idx] = src_V[idx] + X
    filled[idx] = True
    return out, filled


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


def _body_rows(name: str, a: np.ndarray) -> np.ndarray:
    """A body's (n, 3) positions where a whole row may be NaN: a template vertex the model no longer has
    (``template_fit.regions.template_vertices``, cut out by an inset part). A partly NaN row or an infinity is an
    error."""
    a = np.asarray(a, np.float64)
    if a.ndim != 2 or a.shape[1] != 3:
        raise ValueError(f"{name} must be an (n, 3) array, got {a.shape}")
    nan = np.isnan(a)
    if np.any(np.isinf(a)) or np.any(nan.any(1) & ~nan.all(1)):
        raise ValueError(f"{name} holds infinite values or partly NaN rows")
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
    """One body: positions, faces, smooth normals, per-vertex frames, KD-tree and vertex -> triangle CSR.

    A NaN row of ``V`` is a vertex the body does not have (``ok`` False): every face with such a corner is left out
    (``fok``; no closest-point candidate, no normal, no frame), and so is every vertex without a remaining face (no
    KD-tree point, never a kernel neighbour). Face indices stay the template's. Without a NaN row every array is
    the one of the plain body."""

    def __init__(self, V: np.ndarray, F: np.ndarray):
        V = np.asarray(V, np.float64)
        self.ok = np.isfinite(V).all(1)
        self.V = np.ascontiguousarray(np.where(self.ok[:, None], V, 0.0))   # a finite stand-in, never read
        self.F = np.asarray(F, np.int64)
        self.fok = self.ok[self.F].all(1)
        fidx = np.flatnonzero(self.fok)
        self.N = vertex_normals(self.V, self.F[fidx])
        self._tree = None
        self._vframe = None
        flat = self.F[fidx].ravel()
        order = np.argsort(flat, kind="stable")
        self.v2t = fidx[order // 3]
        self.v2c = order % 3
        self.cnt = np.bincount(flat, minlength=len(self.V))
        self.off = np.zeros(len(self.V) + 1, np.int64)
        np.cumsum(self.cnt, out=self.off[1:])
        #: the KD-tree's points: vertices with at least one remaining face (all of them on a whole template)
        kd = self.ok & (self.cnt > 0)
        self.kd_map = None if kd.all() else np.flatnonzero(kd)
        #: the Taichi kernels of an accelerated transfer (``_Accel``), None on the numpy path
        self.acc = None

    @property
    def n_kd(self) -> int:
        return len(self.V) if self.kd_map is None else len(self.kd_map)

    @property
    def tree(self):
        if self._tree is None:
            self._tree = fit_kernels.kdtree(self.V if self.kd_map is None else
                                            np.ascontiguousarray(self.V[self.kd_map]))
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
        return d, (i if self.kd_map is None else self.kd_map[i])

    def closest(self, P: np.ndarray, chunk: int = 8192) -> Dict[str, np.ndarray]:
        """Closest point on the triangles incident to the ``CLOSEST_K`` nearest vertices: triangle, barycentrics,
        point, interpolated unit normal and signed distance (the sign is the side of that smooth normal)."""
        P = np.ascontiguousarray(P, np.float64)
        n = len(P)
        tri = np.zeros(n, np.int64)
        bu, bv, bw = np.zeros(n), np.zeros(n), np.zeros(n)
        k = min(CLOSEST_K, self.n_kd)
        if self.acc is not None and n:
            _, nb = self.knn(P, k)
            if np.any(self.cnt[nb].sum(1) == 0):
                raise ValueError("a point has no triangle candidate (its nearest body vertices belong to no face)")
            tri, bu, bv, bw = self.acc.closest(P, nb, self)
            return self.at(tri, bu, bv, bw, P)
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
    fidx = np.flatnonzero(src.fok)                               # the faces both bodies have (one mask, ``transfer``)
    flat = src.F[fidx].ravel()
    order = np.argsort(flat, kind="stable")
    v = flat[order]
    t, c = fidx[order // 3], order % 3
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
    BV = _body_rows("body_V", body_V)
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
        "body_V_src": np.where(body.ok[:, None], body.V, np.nan),    # NaN: a vertex the source body lacks
        "garment_V": G,
        "garment_F": GF,
        "weld_inv": inv,
        "tri": c["tri"], "u": c["u"], "v": c["v"], "w": c["w"],
        "h": h, "tan": off - h[:, None] * c["n"],
        "wall_inner": inner, "wall_t": thick,
        "wall_reversed_src": np.array(_reversed_share(G, inner, c["n"])),
    }
    if mode == "kernel_smooth":
        a.update(_kernel_weights(G, body, c["Q"], c["n"], int(min(k, body.n_kd)), float(sigma_m)))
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

def _smooth_displacement(D: np.ndarray, GF: np.ndarray, iters: int, acc: Optional["_Accel"] = None) -> np.ndarray:
    """``iters`` Laplace passes (lambda 0.5), then ``iters // 2`` Taubin pairs (0.35 / -0.37) on the displacement field.
    Each step adds ``lambda * sum_j (D_j - D_i) / deg_i``: a constant field gives exactly zero. ``acc``: the same steps as
    f32 Taichi kernels."""
    E = np.concatenate([GF[:, [0, 1]], GF[:, [1, 2]], GF[:, [2, 0]]])
    E = np.unique(np.sort(E, axis=1), axis=0)
    src = np.concatenate([E[:, 0], E[:, 1]])
    dst = np.concatenate([E[:, 1], E[:, 0]])
    if acc is not None:
        return acc.smooth(D, src, dst, int(iters))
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


def _push_out(V, body: _Body, inner, target_col, passes: int, samples=None):
    """Columns below their clearance target moved as one, with a relaxation factor per column (module docstring).
    ``samples`` = (corner rows (m, 3), weights (m, 3), clearance targets (m,)): points on the cloth's faces
    (``_face_samples``), each probed like a row against its own target; its need moves all its corners' columns (a corner's column takes the largest need among its rows and the
    samples on it). Returns (V, pushed, pinched, passes, converged, sd, need, sample_min_clearance_m)."""
    V = V.copy()
    n = len(V)
    idx = np.arange(n)
    col = np.where(inner >= 0, inner, idx)
    heads = np.flatnonzero(col == idx)
    target = target_col[col]
    if samples is not None and len(samples[0]):
        s_idx, s_w = np.asarray(samples[0], np.int64), np.asarray(samples[1], np.float64)
        s_tgt = np.asarray(samples[2], np.float64)
    else:
        s_idx, s_w, s_tgt = np.zeros((0, 3), np.int64), np.zeros((0, 3)), np.zeros(0)
    m = len(s_idx)
    s_col = col[s_idx].ravel()                                   # every sample once per corner, corner order

    def s_pos(sel):
        return (s_w[sel][:, :, None] * V[s_idx[sel]]).sum(1)

    c = body.closest(V)
    sd, nrm = c["sd"], c["n"]
    if m:
        c = body.closest(s_pos(slice(None)))
        ssd, snrm = c["sd"], c["n"]
    else:
        ssd, snrm = np.zeros(0), np.zeros((0, 3))
    p_col = np.concatenate([col, s_col])
    pid = np.arange(len(p_col))
    pushed = np.zeros(n, bool)
    pinched = np.zeros(n, bool)                                  # per column head
    omega = np.ones(n)
    prev = np.zeros((n, 3))
    used = 0
    while True:
        p_need = np.concatenate([target - sd, np.repeat(s_tgt - ssd, 3)])
        open_ = (p_need > PUSH_TOL_M) & ~pinched[p_col]
        if not np.any(open_) or used >= int(passes):
            break
        used += 1
        p_nrm = np.concatenate([nrm, np.repeat(snrm, 3, axis=0)])
        need_p = np.where(p_need > PUSH_TOL_M, p_need, 0.0)
        order = np.lexsort((pid, -need_p, p_col))                # per column: largest need first, then probe index
        cs = p_col[order]
        first = np.ones(len(order), bool)
        first[1:] = cs[1:] != cs[:-1]
        lead = np.full(n, -1, np.int64)
        lead[cs[first]] = order[first]
        lh = lead[heads]
        step = need_p[lh][:, None] * p_nrm[lh]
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
        mv = np.flatnonzero(moving)                              # only they changed: requery them alone
        cm = body.closest(V[mv])
        sd[mv], nrm[mv] = cm["sd"], cm["n"]
        if m:
            ms = np.flatnonzero(moving[s_idx].any(1))
            if len(ms):
                cm = body.closest(s_pos(ms))
                ssd[ms], snrm[ms] = cm["sd"], cm["n"]
    need = target - sd
    pin_v = pinched[col]
    s_need = np.where(pinched[s_idx].any(1), 0.0, s_tgt - ssd) if m else np.zeros(0)
    conv = bool(max(np.where(pin_v, 0.0, need).max(initial=0.0), s_need.max(initial=0.0)) <= PUSH_TOL_M)
    return V, pushed, pin_v, used, conv, sd, need, (float(ssd.min()) if m else None)


def _face_samples(GF: np.ndarray, head: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The push-out's points on the cloth between its rows: the centroid of every face whose corners are all column
    heads (the inner layer) and the midpoint of each of its edges (once per edge) -> (corner rows (m, 3), weights
    (m, 3)). A coarse cloth spans a body bulge as a chord: its rows clear the skin while the face between them cuts
    through it (95 % of the skin poking through a transferred top lay inside a cloth triangle, Fable review
    2026-12-22)."""
    Fh = GF[head[GF].all(1)]
    if not len(Fh):
        return np.zeros((0, 3), np.int64), np.zeros((0, 3))
    E = np.unique(np.sort(np.concatenate([Fh[:, [0, 1]], Fh[:, [1, 2]], Fh[:, [2, 0]]]), axis=1), axis=0)
    idx = np.concatenate([Fh, np.c_[E, E[:, 0]]])
    w = np.concatenate([np.full((len(Fh), 3), 1.0 / 3.0), np.tile([0.5, 0.5, 0.0], (len(E), 1))])
    return idx.astype(np.int64), w


def _vertex_J(src: _Body, dst: _Body) -> np.ndarray:
    """Per body vertex the 3x3 deformation gradient source -> target: the least-squares map of its one-ring edges
    (every directed edge of every remaining face at the vertex), plus its smooth normal to the target's normal with the
    weight of a mean ring edge, so the map is full rank and takes the normal along. A vertex without a face gets zero.
    Sums by ``np.bincount`` and an explicit 3x3 inverse (no BLAS): bit for bit the same for any thread count."""
    n = len(src.V)
    Fk = src.F[np.flatnonzero(src.fok & dst.fok)]
    A = np.zeros((9, n))
    Bm = np.zeros((9, n))
    wsum = np.zeros(n)
    cnt = np.zeros(n)
    for a, b in ((0, 1), (1, 2), (2, 0), (1, 0), (2, 1), (0, 2)):
        at = Fk[:, a]
        es = src.V[Fk[:, b]] - src.V[at]
        ed = dst.V[Fk[:, b]] - dst.V[at]
        for i in range(3):
            for j in range(3):
                A[3 * i + j] += np.bincount(at, weights=es[:, i] * es[:, j], minlength=n)
                Bm[3 * i + j] += np.bincount(at, weights=ed[:, i] * es[:, j], minlength=n)
        wsum += np.bincount(at, weights=(es * es).sum(1), minlength=n)
        cnt += np.bincount(at, minlength=n)
    w = wsum / np.maximum(cnt, 1.0)
    Ns, Nd = src.N, dst.N
    for i in range(3):
        for j in range(3):
            A[3 * i + j] += w * Ns[:, i] * Ns[:, j] + (1e-12 if i == j else 0.0)
            Bm[3 * i + j] += w * Nd[:, i] * Ns[:, j]
    A = A.T.reshape(n, 3, 3)
    Bm = Bm.T.reshape(n, 3, 3)
    # explicit inverse: adjugate / determinant
    c0 = np.cross(A[:, 1], A[:, 2])
    c1 = np.cross(A[:, 2], A[:, 0])
    c2 = np.cross(A[:, 0], A[:, 1])
    det = (A[:, 0] * c0).sum(1)
    ok = np.abs(det) > 0.0
    Ainv = np.stack([c0, c1, c2], axis=2) / np.where(ok, det, 1.0)[:, None, None]
    J = np.zeros((n, 3, 3))
    for i in range(3):
        for k in range(3):
            J[:, i, k] = Bm[:, i, 0] * Ainv[:, 0, k] + Bm[:, i, 1] * Ainv[:, 1, k] + Bm[:, i, 2] * Ainv[:, 2, k]
    J[~ok | (cnt == 0)] = 0.0
    return J


def _predicted_lengths(anchor, J: np.ndarray, F: np.ndarray, E: np.ndarray) -> np.ndarray:
    """The length each garment edge ``E`` should have on the target if it deformed with the body under it: the source
    edge mapped by the body's deformation gradient at either end (``_vertex_J``, interpolated at the row's anchor
    point), the two lengths averaged. A tube that grows around but not along predicts exactly that for each edge
    direction, where the old isotropic ring-length scale gave every direction the mean."""
    G = anchor["garment_V"]
    Ft = F[anchor["tri"]]
    u, v, w = anchor["u"], anchor["v"], anchor["w"]
    Jg = u[:, None, None] * J[Ft[:, 0]] + v[:, None, None] * J[Ft[:, 1]] + w[:, None, None] * J[Ft[:, 2]]
    e = G[E[:, 1]] - G[E[:, 0]]

    def mapped(M):
        return np.sqrt(sum((M[:, i, 0] * e[:, 0] + M[:, i, 1] * e[:, 1] + M[:, i, 2] * e[:, 2]) ** 2
                           for i in range(3)))

    return 0.5 * (mapped(Jg[E[:, 0]]) + mapped(Jg[E[:, 1]]))


def _strain_limit(V, body: _Body, inner, target_col, Es, lo, hi, rounds: int, steps: int, acc=None):
    """Strain limiting interleaved with the push-out (module docstring, step 5): ``rounds`` x ``steps`` Jacobi passes over
    the edges ``Es`` between two columns (either layer: where a fold swaps which layer is inner, an edge joins a head and
    another column's member), each edge clipped to [``lo``, ``hi``] — its two COLUMNS moved half the excess along the
    edge, a column by the mean of its violated edges — every pass followed by a push of each head onto its clearance
    target against the tangent plane of its closest point (requeried at the start of each round). Returns V."""
    V = np.array(V, np.float64)
    n = len(V)
    idx = np.arange(n)
    col = np.where(inner >= 0, inner, idx)
    heads = np.flatnonzero(col == idx)
    T = target_col[heads]
    a = np.concatenate([Es[:, 0], Es[:, 1]])
    b = np.concatenate([Es[:, 1], Es[:, 0]])
    lo2 = np.concatenate([lo, lo])
    hi2 = np.concatenate([hi, hi])
    ca = col[a]
    order = np.lexsort((b, a, ca))                               # CSR by column, then row, then neighbour: one order
    a, b, ca, lo2, hi2 = a[order], b[order], ca[order], lo2[order], hi2[order]
    off = np.zeros(n + 1, np.int64)
    np.cumsum(np.bincount(ca, minlength=n), out=off[1:])
    for _r in range(int(rounds)):
        c = body.closest(V[heads])
        if acc is not None:
            V = acc.strain(V, off, a, b, lo2, hi2, heads, col, c["sd"], c["n"], T, int(steps))
            continue
        Wq, sd0, n0 = V[heads].copy(), c["sd"], c["n"]
        for _s in range(int(steps)):
            d = V[b] - V[a]
            ln = np.maximum(_norm(d), _EPS)
            tgt = np.clip(ln, lo2, hi2)
            viol = np.abs(ln - tgt) > STRAIN_TOL_M
            k = np.where(viol, 0.5 * (ln - tgt) / ln, 0.0)
            cnt = np.maximum(np.bincount(ca, weights=viol.astype(np.float64), minlength=n), 1.0)
            step = np.stack([np.bincount(ca, weights=k * d[:, j], minlength=n) for j in range(3)], axis=1) / cnt[:, None]
            sh = step[heads]
            need = T - (sd0 + _dot(V[heads] + sh - Wq, n0))
            sh = sh + np.where(need > 0.0, need, 0.0)[:, None] * n0
            S = np.zeros((n, 3))
            S[heads] = sh
            V = V + S[col]
    return V



def _edge_face_pairs(F: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The two faces of every edge that has exactly two (a manifold interior edge), in edge-key order."""
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    fid = np.tile(np.arange(len(F)), 3)
    key = E[:, 0] * (int(F.max(initial=0)) + 1) + E[:, 1]
    o = np.argsort(key, kind="stable")
    k = key[o]
    first = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    cnt = np.diff(np.r_[first, len(k)])
    s = first[cnt == 2]
    return fid[o][s], fid[o][s + 1]


def _dihedral_deg(fn: np.ndarray, e1: np.ndarray, e2: np.ndarray) -> np.ndarray:
    """The bend of each edge (degrees between its two faces' normals, 0 = flat) from the faces' raw normals ``fn``."""
    u = _unit(fn)
    return np.degrees(np.arccos(np.clip(_dot(u[e1], u[e2]), -1.0, 1.0)))


def _metrics(a, V, fs_q, ft_q, sd, need, pushed, pinched, used, converged, E, lp) -> Dict[str, Any]:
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
    # waviness: (1) each face's normal against the source normal carried by its anchor frame (the body's own turn taken
    # out), (2) the share of edges bent sharper than BEND_DEG, on the target against the source
    dev = np.degrees(np.arccos(np.clip(_dot(_unit(ftn), expect), -1.0, 1.0)))
    dev_ok = valid & ~flip
    e1, e2 = _edge_face_pairs(GF)
    bend0 = _dihedral_deg(fsn, e1, e2)
    bend1 = _dihedral_deg(ftn, e1, e2)
    # each row's share of the cloth: a third of the source area of every face at it
    row_area = sum(np.bincount(GF[:, k], weights=area, minlength=n) for k in range(3)) / 3.0
    r_all = float(row_area.sum())
    free = inside & ~pinched
    # stretch against the length the body's own deformation predicts for each edge (``_predicted_lengths``)
    l1 = _norm(V[E[:, 1]] - V[E[:, 0]])
    gate, every = _stretch_gate().stretch(lp, l1)
    worst = int(np.argmax(gate)) if len(gate) else -1
    inner, t0 = a["wall_inner"], a["wall_t"]
    mem = (inner >= 0) & (inner != np.arange(n))
    if np.any(mem):
        dv = V[mem] - V[inner[mem]]
        terr = float(np.abs(_norm(dv) - t0[mem]).max() * 1000.0)
    else:
        terr = 0.0
    return {
        "mode": str(a["mode"]),
        "n_garment": int(len(a["weld_inv"])),
        "n_welded": int(n),
        "n_wall_members": int(mem.sum()),
        "inside_share": float(row_area[free].sum() / r_all) if r_all > 0 else 0.0,
        "inside_rows": int(inside.sum()),
        "pinched_max_penetration_mm": float(max(-sd[pinched].min(initial=0.0), 0.0) * 1000.0),
        "max_penetration_mm": float(-sd[inside].min() * 1000.0) if np.any(inside) else 0.0,
        "min_clearance_mm": float(sd.min() * 1000.0) if n else 0.0,
        "pushed_share": float(pushed.mean()) if n else 0.0,
        "push_passes": int(used),
        "push_converged": bool(converged),
        "pinched_share": float(pinched.mean()) if n else 0.0,
        "push_need_max_mm": float(max(np.where(pinched, 0.0, need).max(initial=0.0), 0.0) * 1000.0),
        "flip_area_share": float(area[flip].sum() / a_all) if a_all > 0 else 0.0,
        "normal_dev_p99_deg": float(np.percentile(dev[dev_ok], 99)) if np.any(dev_ok) else 0.0,
        "normal_dev_share": float(area[dev_ok & (dev > NORMAL_DEV_DEG)].sum() / a_all) if a_all > 0 else 0.0,
        "bend_share_src": float((bend0 > BEND_DEG).mean()) if len(bend0) else 0.0,
        "bend_share": float((bend1 > BEND_DEG).mean()) if len(bend1) else 0.0,
        "bend_gain": float((bend1 > BEND_DEG).mean() - (bend0 > BEND_DEG).mean()) if len(bend0) else 0.0,
        "bend_new_share": float((bend1 - bend0 > BEND_DEG).mean()) if len(bend0) else 0.0,
        "stretch_max": float(gate.max()) if len(gate) else 1.0,
        # where the worst gated edge lies (its midpoint on the target, the caller's space): a pointer, not a gate
        "stretch_max_at": [round(float(x), 4) for x in 0.5 * (V[E[worst, 0]] + V[E[worst, 1]])] if worst >= 0 else None,
        "stretch_p99": float(np.percentile(every, 99)) if len(every) else 1.0,
        "stretch_p01": float(np.percentile(every, 1)) if len(every) else 1.0,
        "thickness_err_mm": terr,
    }


def transfer(anchor: Dict[str, np.ndarray], body_V_dst: np.ndarray, body_F: np.ndarray, *,
             min_clearance_m: float = 0.002, push_passes: int = PUSH_PASSES, smooth_iters: int = 0,
             accelerate: bool = False, keep_offset: bool = False, strain_limit: Optional[float] = None,
             face_samples: bool = True) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Rebuild the anchored garment on ``body_V_dst`` (same template faces ``body_F``). Returns ``(V_dst, metrics)``,
    V_dst in the caller's original vertex order (welded duplicates scattered back).

    ``body_V_dst`` may hold NaN rows (template vertices the target lacks, ``template_vertices``): those the source has
    get a stand-in (``fill_missing``; ``dst_filled_verts``, and ``anchor_filled_share`` = the garment share whose anchor
    uses one); an anchor that needs a vertex neither body can give raises ``AnchorMissing``.

    Metrics: ``inside_share`` (area share, pinched rows left out), ``inside_rows``, ``max_penetration_mm``,
    ``pinched_max_penetration_mm``, ``flip_area_share``, ``stretch_max`` / ``stretch_p99`` / ``stretch_p01`` (against the
    body-predicted length, through ``stretch_gate.stretch``), ``thickness_err_mm``, ``min_clearance_mm``,
    ``sample_min_clearance_mm``, ``pushed_share``, ``pinched_share``, ``offset_capped_share``, ``push_passes`` (summed over
    the rounds), ``push_converged``, ``push_need_max_mm``, ``dst_filled_verts``, ``anchor_filled_share``, ``face_samples``,
    ``strain_limit``, the waviness numbers ``bend_share_src`` / ``bend_share`` / ``bend_gain`` / ``bend_new_share`` /
    ``normal_dev_p99_deg`` / ``normal_dev_share``, ``compute`` ("numpy" / "taichi") and ``device`` ("numpy", or the
    Taichi session's arch). ``keep_offset``: the source offset as the clearance target (module docstring; off by
    default, it adds creases), False = the stage-0 target everywhere. ``strain_limit``: None = ``STRAIN_LIMIT``, 0 =
    off. ``face_samples``: False probes the rows only (for measuring).
    ``push_passes=0`` returns the raw rebuild
    (smoothing and walls applied, no push-out), for measuring only. Positions only: the skin weights are
    ``transfer_weights``' job.

    ``accelerate``: the data-parallel parts — the kernel blend, the displacement smoothing and the closest-triangle
    search of the push-out and the metrics — run as f32 Taichi kernels through ``gpu_compute.session`` (the GPU when
    this process has one, else Taichi's CPU arch; ``compute`` "taichi", ``device`` the session's arch and
    ``device_name``), the strain limit's passes as well. Their results differ from the numpy path by float32 rounding,
    which the strain limit's 90 passes carry on (measured on 8 real transfers: at most 0.03 mm);
    each kernel computes every vertex on its own, so a device repeats itself bit for bit. When no session can start
    (no Taichi) the numpy path runs, logged once."""
    kw = {"keep_offset": bool(keep_offset), "strain_limit": STRAIN_LIMIT if strain_limit is None else strain_limit,
          "face_samples": bool(face_samples)}
    if not accelerate:
        return _transfer(anchor, body_V_dst, body_F, min_clearance_m, push_passes, smooth_iters, None, **kw)
    import contextlib
    with contextlib.ExitStack() as stack:
        return _transfer(anchor, body_V_dst, body_F, min_clearance_m, push_passes, smooth_iters, _Accel.open(stack),
                         **kw)


def _transfer(anchor, body_V_dst, body_F, min_clearance_m, push_passes, smooth_iters, acc, keep_offset=False,
              strain_limit=None, face_samples=True):
    """``transfer`` itself (``acc``: the open Taichi kernels, or None)."""
    if int(anchor["anchor_version"]) != ANCHOR_VERSION:
        raise ValueError(f"anchor version {int(anchor['anchor_version'])} != {ANCHOR_VERSION}: recompute it")
    BV = _body_rows("body_V_dst", body_V_dst)
    F = np.asarray(body_F, np.int64)
    if len(BV) != int(anchor["n_body"]):
        raise TopologyMismatch(f"target body has {len(BV)} vertices, the anchor {int(anchor['n_body'])}")
    if faces_sha256(F) != str(anchor["body_F_sha256"]):
        raise TopologyMismatch("target body faces differ from the anchor's (body_F_sha256)")
    SV = np.asarray(anchor["body_V_src"], np.float64)
    BV, filled = fill_missing(SV, BV, F)
    # ONE vertex set for both bodies (a vertex either of them lacks is left out of both), so every face list, normal
    # and frame is built from the same template vertices on source and target
    both = np.isfinite(SV).all(1) & np.isfinite(BV).all(1)
    src = _Body(np.where(both[:, None], SV, np.nan), F)
    dst = _Body(np.where(both[:, None], BV, np.nan), F)
    dst.acc = acc
    G = anchor["garment_V"]
    mode = str(anchor["mode"])
    tri, u, v, w = anchor["tri"], anchor["u"], anchor["v"], anchor["w"]
    used_v = F[tri] if mode != "kernel_smooth" else np.concatenate([F[tri], anchor["nbr"].astype(np.int64)], 1)
    missing = ~both[used_v].all(1)
    if np.any(missing):
        raise AnchorMissing(f"{int(missing.sum())} of {len(G)} garment vertices are anchored to template vertices the "
                            f"target body lacks ({int((~both).sum())} missing, none of them fillable)")
    uses_filled = filled[used_v].any(1)
    s_at = src.at(tri, u, v, w)
    t_at = dst.at(tri, u, v, w)
    fs_q, ft_q = _tri_frames(s_at, t_at, src, dst, tri)
    if mode == "bary_push":
        V = t_at["Q"] + _carry(fs_q, ft_q, G - s_at["Q"])
    elif mode == "kernel_smooth":
        nbr, phi = anchor["nbr"].astype(np.int64), anchor["phi"]
        fs_v, ft_v = _vertex_frames(src, dst)
        if acc is not None:
            V = acc.blend(G, nbr, phi, src.V, dst.V, fs_v, ft_v)
        else:
            V = np.zeros_like(G)
            for j in range(nbr.shape[1]):
                kj = nbr[:, j]
                rel = G - src.V[kj]
                V += phi[:, j:j + 1] * (dst.V[kj] + _carry(tuple(x[kj] for x in fs_v), tuple(x[kj] for x in ft_v),
                                                           rel))
    else:
        raise ValueError(f"unknown transfer mode {mode!r}")
    if smooth_iters > 0:
        V = G + _smooth_displacement(V - G, anchor["garment_F"], smooth_iters, acc)
    # walls: the outer member at its source offset from the inner one, turned with the inner anchor's frame
    inner = anchor["wall_inner"]
    mem = (inner >= 0) & (inner != np.arange(len(V)))
    if np.any(mem):
        ii = inner[mem]
        V[mem] = V[ii] + _carry(tuple(x[ii] for x in fs_q), tuple(x[ii] for x in ft_q), G[mem] - G[ii])
    n = len(V)
    col_inner = np.where(inner >= 0, inner, np.arange(n))
    head = col_inner == np.arange(n)
    GF = anchor["garment_F"]
    E = np.unique(np.sort(np.concatenate([GF[:, [0, 1]], GF[:, [1, 2]], GF[:, [2, 0]]]), axis=1), axis=0)
    lp = _predicted_lengths(anchor, _vertex_J(src, dst), F, E)
    # the clearance targets, read per column at its inner vertex: the source offset (step 6) and the stage-0 target
    # a column falls back to where the target body cannot hold its source offset
    t_src = np.maximum(anchor["h"], CLEAR_FLOOR_M)
    t_min = np.minimum(float(min_clearance_m), t_src)
    target_col = t_src if keep_offset else t_min
    capped = np.zeros(n, bool)
    s_idx, s_w = _face_samples(GF, head if face_samples else np.zeros(n, bool))
    # a face sample's own source clearance (a chord over a bulge lies closer than its corners): its target, as the
    # rows' is theirs
    src.acc = acc
    s_src = np.maximum(src.closest((s_w[:, :, None] * G[s_idx]).sum(1))["sd"], CLEAR_FLOOR_M) if len(s_idx) else \
        np.zeros(0)
    s_min_t = np.minimum(float(min_clearance_m), s_src)

    def samples_for(cap):
        return s_idx, s_w, np.where(cap[s_idx].any(1), s_min_t, s_src) if keep_offset else s_min_t

    samples = samples_for(capped)
    if push_passes > 0:
        if keep_offset:
            # the probe: where the push to the source offset turns back (two body sides closer than twice the offset)
            # the column falls back to the stage-0 target
            probe = _push_out(V, dst, inner, t_src, push_passes, samples)
            capped = probe[2] & head
            target_col = np.where(capped, t_min, t_src)
            samples = samples_for(capped)
        rounds = STRAIN_ROUNDS if strain_limit and strain_limit > 1.0 else 0
        two = col_inner[E[:, 0]] != col_inner[E[:, 1]]           # an edge inside one column (a wall's rim) never strains
        pushed_any = np.zeros(n, bool)
        used_all = 0
        for _r in range(max(rounds, 1)):
            if rounds:
                V = _strain_limit(V, dst, inner, target_col, E[two], lp[two] / float(strain_limit),
                                  lp[two] * float(strain_limit), 1, STRAIN_STEPS, acc)
            # the exact push (face samples included) closes every round: the last one is the result
            V, pushed, pinched, used, conv, sd, need, s_min = _push_out(V, dst, inner, target_col, push_passes, samples)
            pushed_any |= pushed
            used_all += used
        pushed, used = pushed_any, used_all
    else:
        sd = dst.closest(V)["sd"]
        need = target_col[col_inner] - sd
        pushed, pinched, used, s_min = np.zeros(n, bool), np.zeros(n, bool), 0, None
        conv = bool(need.max(initial=0.0) <= PUSH_TOL_M)
    m = _metrics(anchor, V, fs_q, ft_q, sd, need, pushed, pinched, used, conv, E, lp)
    m["dst_filled_verts"] = int(filled.sum())
    m["anchor_filled_share"] = float(uses_filled.mean()) if len(G) else 0.0
    m["offset_capped_share"] = float(capped[col_inner].mean()) if n else 0.0
    m["face_samples"] = int(len(samples[0]))
    m["sample_min_clearance_mm"] = None if s_min is None else float(s_min * 1000.0)
    m["strain_limit"] = float(strain_limit) if strain_limit else None
    if acc is not None:
        m.update(compute="taichi", device=str(acc.device.get("arch")), device_name=str(acc.device.get("name")))
    else:
        # the numpy path names no device: ``device`` is Taichi's arch ("cpu" there means Taichi's CPU backend)
        m.update(compute="numpy", device="numpy", device_name="numpy")
    return V[anchor["weld_inv"]], m


def carry_deltas(anchor: Mapping[str, Any], body_V_dst: np.ndarray, body_F: np.ndarray, deltas: np.ndarray) -> np.ndarray:
    """Pose-shape deltas of the source drape on the target body: ``deltas`` (t, n, 3) per anchored row (bind pose) ->
    the same shape on the target.

    A delta is a vector fixed to the body under the cloth. Each anchor vertex k carries it by the body's deformation
    gradient there (``_vertex_J``: rotation AND stretch, so a sleeve that slides 40 mm along an upper arm slides the
    same share of a longer one); the images are blended with the anchor's own weights (``phi``, or u, v, w). Measured
    2026-12-22 on 24 transfers against the frame's rotation alone: the same poke within 0.003 in most poses, but the
    worst ones lower (skirt sit 0.112 against 0.173, top arms down 0.0055 against 0.0094), so there is one way.
    Both members of a wall take the delta and the anchor of their inner row (the builder gives both layers one delta), so
    a wall keeps its thickness in every pose. A rigid move of the body
    (R, t) gives exactly ``R d``; a body scaled by s gives ``s d`` along the skin and ``d`` along its normal (cloth and its
    distance do not grow with the body, as in ``transfer``)."""
    F = np.asarray(body_F, np.int64)
    SV = np.asarray(anchor["body_V_src"], np.float64)
    BV, _filled = fill_missing(SV, _body_rows("body_V_dst", body_V_dst), F)
    both = np.isfinite(SV).all(1) & np.isfinite(BV).all(1)
    src = _Body(np.where(both[:, None], SV, np.nan), F)
    dst = _Body(np.where(both[:, None], BV, np.nan), F)
    M = _vertex_J(src, dst)
    inner = np.asarray(anchor["wall_inner"], np.int64)
    head = np.where(inner >= 0, inner, np.arange(len(inner)))
    if str(anchor["mode"]) == "kernel_smooth":
        at, wt = np.asarray(anchor["nbr"], np.int64)[head], np.asarray(anchor["phi"], np.float64)[head]
    else:
        at = F[np.asarray(anchor["tri"], np.int64)[head]]
        wt = np.stack([np.asarray(anchor[k], np.float64)[head] for k in ("u", "v", "w")], 1)
    Mg = np.zeros((len(head), 3, 3))
    for j in range(at.shape[1]):
        Mg += wt[:, j, None, None] * M[at[:, j]]
    D = np.asarray(deltas, np.float64)[:, head]
    return np.stack([sum(Mg[:, i, j] * D[:, :, j] for j in range(3)) for i in range(3)], 2)


#: Body zones of the squash measure by the normalised joint name (without its side): the zone of the joint that weighs
#: most under a face.
_ZONE_OF = {"hips": "hips", "spine": "belly", "spine1": "belly", "spine2": "chest", "shoulder": "chest", "neck": "neck",
            "head": "neck", "arm": "upper_arm", "forearm": "fore_arm", "hand": "fore_arm", "upleg": "thigh",
            "leg": "shin", "foot": "shin", "toebase": "shin"}


def body_zone(joint: str) -> str:
    """The squash zone of a joint name ("" for one that belongs to none, a finger say)."""
    from app.core.rig_contract import norm_bone_name
    n = norm_bone_name(str(joint))
    for side in ("left", "right"):
        n = n[len(side):] if n.startswith(side) else n
    if n in _ZONE_OF:
        return _ZONE_OF[n]
    return "chest" if "breast" in n else "fore_arm" if n.startswith("hand") else ""


def squash_by_zone(V: np.ndarray, F: np.ndarray, uv: np.ndarray, zone: np.ndarray) -> Dict[str, float]:
    """Surplus cloth per body zone: ``{zone: share}``, the share of the zone's pattern area whose cloth is pressed
    together below ``SQUASH_RATIO`` of the zone's own scale.

    The pattern is the flat cut, i.e. the garment's UVs (one px / cm for every panel). Each triangle's map pattern ->
    cloth has two principal stretches; the smaller one, over its pattern-area median in the zone, is how much the
    cloth is gathered there. Real cloth does not shrink: a gathered patch stands up in folds, and a rebuild that
    presses a bust's cloth onto a flat chest shows exactly this, where the share of bent edges (``bend_gain``) averages
    it away over the whole piece. The zone's own median takes a piece that is smaller as a whole (a smaller body) out.
    ``V`` / ``uv`` per vertex, ``F`` the single layer's triangles, ``zone`` (m,) a name per triangle. A zone of under
    ``SQUASH_MIN_SHARE`` of the pattern is not judged."""
    V, F, uv = np.asarray(V, np.float64), np.asarray(F, np.int64), np.asarray(uv, np.float64)

    def flat(P):
        a, b, c = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
        e = _unit(b - a)
        x = _dot(c - a, e)
        return _norm(b - a), x, _norm(c - a - x[:, None] * e)

    l0, x0, y0 = flat(np.c_[uv, np.zeros(len(uv))])
    l1, x1, y1 = flat(V)
    area = 0.5 * l0 * y0
    ok = area > 1e-6 * float(area.max(initial=0.0))
    total = float(area[ok].sum())
    # the 2x2 map [[p, q], [0, r]] in the two edge frames; its smaller singular value
    p = l1[ok] / l0[ok]
    q = (x1[ok] - p * x0[ok]) / y0[ok]
    r = y1[ok] / y0[ok]
    s, det = p * p + q * q + r * r, p * r
    small = np.sqrt(np.maximum(0.5 * (s - np.sqrt(np.maximum(s * s - 4.0 * det * det, 0.0))), 0.0))
    area, zone = area[ok], np.asarray(zone)[ok]
    out: Dict[str, float] = {}
    for z in sorted({str(x) for x in zone} - {""}):
        m = zone == z
        a = float(area[m].sum())
        if a < SQUASH_MIN_SHARE * total:
            continue
        o = np.argsort(small[m], kind="stable")
        med = small[m][o][min(int(np.searchsorted(np.cumsum(area[m][o]), 0.5 * a)), len(o) - 1)]
        out[z] = float(area[m][small[m] < SQUASH_RATIO * med].sum() / a)
    return out


# --- judge -----------------------------------------------------------------------------------------------------------

#: ``squash_by_zone``: cloth pressed below this share of its zone's scale is surplus, and the smallest zone judged.
SQUASH_RATIO = 0.75
SQUASH_MIN_SHARE = 0.03
#: The largest squashed share of each zone (``squash_by_zone``). Measured 2026-12-22 on the native drapes of one top and
#: one skirt on four bodies (Kai, Kira, Gelina, Jost): the pattern of body A laid panel by panel onto body B's NATIVE
#: drape (12 ordered pairs a piece) is what A's cut looks like in a correct drape on B, so its squashed share is the
#: natural spread of the zone. The largest value of each zone, rounded up to the next 0.05: belly 0.01, chest 0.04,
#: fore arm 0.00, thigh 0.01 -> 0.05; upper arm 0.09 -> 0.10; hips 0.13 -> 0.15 (a hem that ends elsewhere). A drape on
#: its own pattern has at most 0.03 (upper arm). A zone not measured takes the strictest.
SQUASH_LIMITS: Dict[str, float] = {"belly": 0.05, "chest": 0.05, "fore_arm": 0.05, "thigh": 0.05, "upper_arm": 0.10,
                                   "hips": 0.15}
SQUASH_LIMIT_DEFAULT = 0.05

#: Pass marks of a transferred piece (``judge_transfer``); each limit with its derivation.
TRANSFER_LIMITS: Dict[str, Any] = {
    # Share of the cloth's AREA (each row a third of its faces' source area) whose rows lie inside the target body,
    # pinched rows left out (their depth is gated by ``max_penetration_mm``, below). A converged push-out leaves every
    # column on its clearance target, so a row still inside is one at an ambiguous fold. 0.1 % is 4.5 cm^2 on the
    # smallest source piece (the skirt: 2 x 2 200 cm^2 over both wall layers, 1 920 rows of 2.3 cm^2 each — two rows) and
    # 23 cm^2 on trousers (11 400 cm^2 a layer): one small spot, a fifth of the drape's own allowance for skin showing
    # through (``garment_template.THRESHOLDS["poke_share"]`` 0.5 % of the covered skin), since a row inside is only one way
    # skin shows and the ``measure_only`` poke gates the rest.
    "inside_share": 0.001,
    # A row deeper in the body than the cloth's own thickness (the builder's Solidify, 1.5 mm) shows the skin through
    # the outer layer as well. Pinched rows included: a crease clamped between two body sides may touch both, never
    # lie deeper in them than its own wall.
    "max_penetration_mm": 1.5,
    # A flipped triangle renders as a dark crease; 0.1 % of the piece's area, the same small-spot share as above.
    "flip_area_share": 0.001,
    # ``stretch_max`` is read through the drape's own gate rule (``stretch_gate.stretch``: edges built >= 3 mm that grew
    # >= 1 mm) against the length the body's own deformation predicts for each edge (``_predicted_lengths``: the source
    # edge mapped by the body's deformation gradient), so an edge that only grows with the body under it is no stretch,
    # in any direction, and the drape's limit applies unchanged (``garment_template.THRESHOLDS["stretch_max"]`` 1.3).
    "stretch_max": 1.3,
    # p99 / p01 of every edge (no gate floors) against the same prediction. STRETCH_BAND below.
    "stretch_p99": None,
    "stretch_p01": None,
    # The two layers of a wall move as one column (``transfer``); an error of a third of the 1.5 mm wall still leaves
    # 1 mm between them and is under the 1 mm a stretch counts as visible (``stretch_gate.GATE_MIN_GROW_M``).
    "thickness_err_mm": 0.5,
    # Waviness: the share of edges bent sharper than BEND_DEG (8 deg) on the target minus that share on the source, per
    # kind (``BEND_GAIN_BY_KIND``); this default is the strictest measured kind's, for a kind without its own.
    "bend_gain": 0.01,
    # ``push_converged`` False = a column (or a face sample) still needed more than PUSH_TOL_M after the last pass.
    "push_converged": True,
    # measured on the body with ``measure_only`` (``gd.measure_pose``): the drape's own limit, in every measured pose
    "poke_share": 0.005,
}
#: The p99 / p01 band of the edge ratio (``stretch_p99`` <= 1 + STRETCH_BAND, ``stretch_p01`` >= 1 / (1 + STRETCH_BAND)):
#: the drape's own bound on a gated edge (1.3), for the bulk of the edges, mirrored for compression (1 / 1.3 = 0.769).
#: Measured 2026-12-22 as a check of the band: Kai's and Kira's NATIVE drapes of the same skirt (one builder topology,
#: 1 920 rows) differ edge by edge with p99 1.19 / p01 0.81 — two correct drapes of one piece lie inside it.
STRETCH_BAND = 0.3
#: ``bend_gain`` per kind: a transfer may gain no more strongly bent edges than two correct NATIVE drapes of the same
#: piece on two different bodies differ. Measured 2026-12-22 on the four rigged template bodies at hand (Kai, Kira,
#: Gelina, Jost: 6 pairs; the other eight test bodies of the template fit exist only as fits, without a rig to drape
#: on), the largest |difference| of the native ``bend_share``: skirt 0.0418 (Jost's drape against Gelina's), trousers
#: 0.0054, top 0.0526 (Kai against Kira); each rounded up to the next 0.005. A dress (not measured) takes the smaller of
#: skirt and top; any other kind the strictest measured value (the default above).
BEND_GAIN_BY_KIND: Dict[str, float] = {"skirt": 0.045, "trousers": 0.01, "top": 0.055, "dress": 0.045}


def bend_gain_limit(kind: Optional[str]) -> float:
    """The ``bend_gain`` limit of a piece kind (``BEND_GAIN_BY_KIND``, else the strictest, ``TRANSFER_LIMITS``)."""
    return float(BEND_GAIN_BY_KIND.get(str(kind or ""), TRANSFER_LIMITS["bend_gain"]))


TRANSFER_LIMITS["stretch_p99"] = 1.0 + STRETCH_BAND
TRANSFER_LIMITS["stretch_p01"] = 1.0 / (1.0 + STRETCH_BAND)
#: The rows a judgement cannot pass without (a missing one is a refused row, never a silent pass); the poke of every
#: measured pose (``poke_share[<pose>]``, the gate pose's always) and the squashed share of every zone (``squash[<zone>]``)
#: are gated too. ``pinched_share`` is reported only: a pinched column sits between two
#: body sides on half the gap, which says nothing bad by itself; how deep it lies is ``max_penetration_mm``.
TRANSFER_GATED = ("inside_share", "max_penetration_mm", "flip_area_share", "stretch_max", "stretch_p99", "stretch_p01",
                  "thickness_err_mm", "bend_gain", "push_converged")
#: Reported beside the gated rows (``gate`` False), when present.
TRANSFER_REPORTED = ("pinched_share", "pinched_max_penetration_mm", "offset_capped_share", "anchor_filled_share",
                     "bend_share", "bend_new_share", "normal_dev_p99_deg", "normal_dev_share")



# --- skin weights ----------------------------------------------------------------------------------------------------

def _skin_dense(joints: np.ndarray, weights: np.ndarray, names: List[str], cols: Mapping[str, int]) -> np.ndarray:
    """(n, len(cols)) dense weights of a (joints, weights) skin whose joint names are already normalised."""
    J = np.asarray(joints, np.int64)
    Wt = np.asarray(weights, np.float64)
    out = np.zeros((len(J), len(cols)))
    if not len(J):
        return out
    idx = np.array([cols[n] for n in names] or [0], np.int64)
    rows = np.arange(len(J))
    for c in range(J.shape[1]):
        np.add.at(out, (rows, idx[np.clip(J[:, c], 0, len(idx) - 1)]), np.where(Wt[:, c] > 0, Wt[:, c], 0.0))
    return out


def transfer_weights(anchor: Mapping[str, Any], body_F: np.ndarray, garment_joints: np.ndarray,
                     garment_weights: np.ndarray, garment_names: List[str], src_skin: Mapping[str, Any],
                     dst_skin: Mapping[str, Any], *, rows: Optional[np.ndarray] = None,
                     parents: Optional[Mapping[str, str]] = None, top_k: int = 4
                     ) -> Tuple[np.ndarray, np.ndarray, List[str], Dict[str, Any]]:
    """The garment's skin weights on the target body: the source garment's own weights plus the change of the BODY's
    weights from source to target under the garment, then folded onto the target skeleton.

    ``src_skin`` / ``dst_skin``: the two bodies' skins in TEMPLATE order (``garment_transfer_bundle.body_skin``):
    ``joints`` (N_tpl, k) indices into ``names``, ``weights`` (N_tpl, k), ``names`` (joint names), ``parents`` (each
    joint's parent name, "" for a root). A template vertex the body lacks has an all-zero row. ``rows`` (n,): the
    anchor row of every garment vertex (the bundle's ``inv``), None = the anchor's own rows. ``parents``: further
    joint -> parent names (the garment's ``joint_parents``).

    Every joint name is compared normalised (``rig_contract.norm_bone_name``) over the union U of the three skins.
    Per template vertex D = W_dst - W_src (dense over U). Where the target's skin lacks a vertex the source has, W_dst
    is filled like a position (``fill_missing``, harmonic over the template's edges; ``dst_filled_verts``); where
    the source lacks it, D = 0. Per garment vertex
    N = G + d, G its own dense weights and d = D interpolated with the anchor's own weights — ``kernel_smooth``:
    sum_j phi_j D[nbr_j], ``bary_push``: u D[a] + v D[b] + w D[c] over its source triangle — evaluated at its COLUMN's
    head (``wall_inner``), so both members of a wall get one change and keep moving together. On a source body whose
    weights equal the target's, d = 0 and N = G. Each body's rows sum to 1, so d sums to 0 (phi sums to 1 as well)
    and N sums to sum G. Then a joint the target lacks hands its weight to its nearest ancestor the target has (the
    parents of all three skins, the target's own first; with none, the target's Hips, else its first root),
    negatives are clipped to 0, the
    ``top_k`` largest are kept (ties to the lower target index) and renormalised to sum 1 (a row with no weight at all
    stays 0). A target joint the source lacks (a breast bone, say) comes in through D alone.

    Returns (joints (n, top_k) int64 into ``dst_skin['names']``, weights (n, top_k), those names, info): ``info`` has
    ``folded`` (the joint names folded), ``changed_max`` (largest |N - G| entry), ``clipped_max`` (largest weight
    clipped away below 0, after folding), ``cut_max`` (largest weight share the top-k cut dropped) and
    ``dst_filled_verts`` (template vertices whose target weights were filled)."""
    from app.core.rig_contract import norm_bone_name
    dst_names = [str(n) for n in dst_skin["names"]]
    nd, ns, ng = ([norm_bone_name(str(n)) for n in x] for x in (dst_names, src_skin["names"], garment_names))
    union: Dict[str, int] = {}
    for n in nd + ns + ng:
        union.setdefault(n, len(union))
    par: Dict[str, str] = {}
    for names_, parents_ in ((src_skin["names"], src_skin.get("parents")), (dst_skin["names"], dst_skin.get("parents"))):
        for n, p in zip(names_, parents_ if parents_ is not None else []):
            if str(p):
                par[norm_bone_name(str(n))] = norm_bone_name(str(p))
    for n, p in (parents or {}).items():
        par.setdefault(norm_bone_name(str(n)), norm_bone_name(str(p)))
    dst_at: Dict[str, int] = {}
    for i, n in enumerate(nd):
        dst_at.setdefault(n, i)
    dst_par = list(dst_skin.get("parents") if dst_skin.get("parents") is not None else [""] * len(nd))
    roots = [i for i, p in enumerate(dst_par) if not str(p)] or [0]
    fallback = dst_at.get("hips", roots[0])

    def fold_to(name: str) -> int:
        seen = {name}
        while name not in dst_at:
            name = par.get(name, "")
            if not name or name in seen:
                return fallback
            seen.add(name)
        return dst_at[name]
    fold = np.array([fold_to(n) for n in union], np.int64)
    folded = sorted(n for n in union if n not in dst_at)

    Ws = _skin_dense(src_skin["joints"], src_skin["weights"], ns, union)
    Wd = _skin_dense(dst_skin["joints"], dst_skin["weights"], nd, union)
    # a template vertex the target's skin lacks gets its change filled like a position (``fill_missing``: harmonic
    # over the template's edges from the vertices both skins have); one the source lacks keeps no change
    s_has, d_has = Ws.sum(1) > 0, Wd.sum(1) > 0
    Wd_f, d_filled = fill_missing(np.where(s_has[:, None], Ws, np.nan), np.where(d_has[:, None], Wd, np.nan),
                                  np.asarray(body_F, np.int64))
    both = s_has & (d_has | d_filled)
    D = np.where(both[:, None], np.nan_to_num(Wd_f) - Ws, 0.0)
    inner = np.asarray(anchor["wall_inner"], np.int64)
    head = np.where(inner >= 0, inner, np.arange(len(inner)))
    if str(anchor["mode"]) == "kernel_smooth":
        nbr, phi = np.asarray(anchor["nbr"], np.int64)[head], np.asarray(anchor["phi"], np.float64)[head]
        d = np.zeros((len(head), len(union)))
        for j in range(nbr.shape[1]):
            d += phi[:, j:j + 1] * D[nbr[:, j]]
    else:
        tri = np.asarray(body_F, np.int64)[np.asarray(anchor["tri"], np.int64)[head]]
        bc = np.stack([np.asarray(anchor[k], np.float64)[head] for k in ("u", "v", "w")], 1)
        d = bc[:, 0:1] * D[tri[:, 0]] + bc[:, 1:2] * D[tri[:, 1]] + bc[:, 2:3] * D[tri[:, 2]]
    r = np.arange(len(head)) if rows is None else np.asarray(rows, np.int64)
    G = _skin_dense(garment_joints, garment_weights, ng, union)
    N = G + d[r]
    changed = float(np.abs(N - G).max()) if N.size else 0.0
    M = np.zeros((len(N), len(nd)))
    for c in range(len(union)):
        M[:, fold[c]] += N[:, c]
    clipped = float(max(0.0, -M.min())) if M.size else 0.0
    M = np.maximum(M, 0.0)
    total = M.sum(1)
    order = np.argsort(-M, axis=1, kind="stable")[:, :top_k]
    Wk = np.take_along_axis(M, order, 1)
    kept = Wk.sum(1)
    cut = float(np.max(np.where(total > 0, 1.0 - kept / np.where(total > 0, total, 1.0), 0.0))) if len(M) else 0.0
    Wk = np.where(kept[:, None] > 0, Wk / np.where(kept > 0, kept, 1.0)[:, None], 0.0)
    order = np.where(Wk > 0, order, 0)
    return order.astype(np.int64), Wk, dst_names, {"folded": folded, "changed_max": changed,
                                                   "clipped_max": clipped, "cut_max": cut,
                                                   "dst_filled_verts": int(d_filled.sum())}


def judge_transfer(metrics: Mapping[str, Any], kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """Pass rows of one transferred piece, shaped like ``garment_template.judge_build``'s:
    ``{check, value, limit, ok, gate}``. ``metrics`` = ``transfer``'s metrics, optionally with ``draped`` (``{pose:
    {poke_share, ...}}`` of a ``measure_only`` run on the target) and ``gate_pose`` (default "rest"): a poke row per pose,
    EVERY one gated. A drape gates its gate pose only — it has no better alternative; a transfer has one, the drape
    itself, so a transfer that shows skin in any pose is refused. ``squash`` (``squash_by_zone``) gives a gated row per
    zone (``SQUASH_LIMITS``). Every ``TRANSFER_GATED`` measurement must be present: a missing (or non-finite) one is a
    refused row (``ok`` False, ``value`` None, ``missing`` True) — the gate pose's poke as well, so a judgement without a
    ``measure_only`` run never passes. Reported, never gated: ``TRANSFER_REPORTED``. ``kind`` (else ``metrics["kind"]``):
    the piece's kind, for the ``bend_gain`` limit (``bend_gain_limit``; no kind = the strictest)."""
    rows: List[Dict[str, Any]] = []
    L = {**TRANSFER_LIMITS, "bend_gain": bend_gain_limit(kind or metrics.get("kind"))}

    def row(name, value, limit, ok, gate=True, **extra):
        rows.append({"check": name, "value": value, "limit": limit, "ok": bool(ok), "gate": gate, **extra})

    def num(key):
        v = metrics.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float, np.integer, np.floating)):
            return None
        v = float(v)
        return v if math.isfinite(v) else None

    upper = ("inside_share", "max_penetration_mm", "flip_area_share", "stretch_max", "stretch_p99", "thickness_err_mm",
             "bend_gain")
    for key in TRANSFER_GATED:
        if key == "push_converged":
            v = metrics.get(key)
            if not isinstance(v, (bool, np.bool_)):
                row(key, None, True, False, missing=True)
            else:
                row(key, bool(v), True, bool(v))
            continue
        v = num(key)
        if v is None:
            row(key, None, L[key], False, missing=True)
        elif key in upper:
            # stretch_max as the drape's gate: strictly below; the shares and millimetres up to the limit
            row(key, v, L[key], v < L[key] if key == "stretch_max" else v <= L[key])
        else:
            row(key, v, L[key], v >= L[key])
    squash = metrics.get("squash")
    if not isinstance(squash, Mapping) or not squash:
        row("squash", None, SQUASH_LIMIT_DEFAULT, False, missing=True)
    else:
        for zone, v in sorted(squash.items()):
            limit = SQUASH_LIMITS.get(zone, SQUASH_LIMIT_DEFAULT)
            good = isinstance(v, (int, float)) and math.isfinite(float(v))
            row(f"squash[{zone}]", float(v) if good else None, limit, good and float(v) <= limit,
                **({} if good else {"missing": True}))
    gate_pose = str(metrics.get("gate_pose") or "rest")
    draped = dict(metrics.get("draped") or {})
    if gate_pose not in draped:
        draped[gate_pose] = None                                 # no measure of the gate pose: a refused row
    for pose, m in draped.items():
        p = (m or {}).get("poke_share")
        ok_num = isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(float(p))
        row(f"poke_share[{pose}]", float(p) if ok_num else None, L["poke_share"],
            ok_num and float(p) < L["poke_share"], **({} if ok_num else {"missing": True}))
    for key in TRANSFER_REPORTED:
        v = num(key)
        if v is not None:
            row(key, v, None, True, gate=False)
    return rows


def transfer_passed(rows: List[Dict[str, Any]]) -> bool:
    """Every gated row of ``judge_transfer`` passed."""
    return all(r["ok"] for r in rows if r.get("gate", True))


# --- the accelerated parts (Taichi, f32, gpu_compute) ----------------------------------------------------------------

class _Accel:
    """The open Taichi kernels of one accelerated transfer (``transfer(accelerate=True)``); arrays go in and out as
    numpy (float64 outside, float32 inside)."""

    def __init__(self, session):
        self.s = session
        self.k = session.kernels
        self.device = dict(session.device)
        self._body = {}

    @staticmethod
    def open(stack) -> Optional["_Accel"]:
        """A ``gpu_compute.session`` entered on ``stack``, or None (logged) when none can start."""
        try:
            from app.core import gpu_compute
            from app.core.garment_transfer_kernels import build_kernels
            return _Accel(stack.enter_context(gpu_compute.session("garment_transfer", build_kernels,
                                                                  label="Garment transfer")))
        except (ImportError, OSError) as exc:  # no Taichi installed / no runtime files: the numpy path is the same transfer
            if not _SG.get("accel_warned"):
                from app.core.log import get_logger
                get_logger(__name__).warning("Garment transfer: no Taichi session (%s: %s) — numpy path",
                                             type(exc).__name__, exc)
                _SG["accel_warned"] = True
            return None

    @staticmethod
    def _v3(a) -> np.ndarray:
        return np.ascontiguousarray(a, np.float32)

    def blend(self, G, nbr, phi, sV, dV, fs, ft) -> np.ndarray:
        out = np.zeros((len(G), 3), np.float32)
        self.k["blend"](self._v3(G), np.ascontiguousarray(nbr, np.int32), np.ascontiguousarray(phi, np.float32),
                        self._v3(sV), self._v3(dV), np.ascontiguousarray(np.stack(fs, 1), np.float32),
                        np.ascontiguousarray(np.stack(ft, 1), np.float32), out)
        self.s.ti.sync()
        return out.astype(np.float64)

    def smooth(self, D, src, dst, iters: int) -> np.ndarray:
        order = np.lexsort((dst, src))
        adj = np.ascontiguousarray(dst[order], np.int32)
        off = np.zeros(len(D) + 1, np.int32)
        np.cumsum(np.bincount(src, minlength=len(D)), out=off[1:])
        a, b = self._v3(D).copy(), np.zeros((len(D), 3), np.float32)
        for lam in [0.5] * iters + [0.35, -0.37] * (iters // 2):
            self.k["laplace"](a, off, adj, float(lam), b)
            a, b = b, a
        self.s.ti.sync()
        return a.astype(np.float64)

    def strain(self, V, off, arow, adj, lo, hi, heads, col, sd0, n0, T, steps: int) -> np.ndarray:
        """``steps`` passes of ``_strain_limit``'s inner loop on the device (V stays there between the passes)."""
        ti = self.s.ti
        n = len(V)
        Vd = ti.ndarray(ti.math.vec3, n)
        Vd.from_numpy(self._v3(V))
        step = ti.ndarray(ti.math.vec3, n)
        step.from_numpy(np.zeros((n, 3), np.float32))
        args = (np.ascontiguousarray(off, np.int32), np.ascontiguousarray(arow, np.int32),
                np.ascontiguousarray(adj, np.int32),
                np.ascontiguousarray(lo, np.float32), np.ascontiguousarray(hi, np.float32),
                np.ascontiguousarray(heads, np.int32), self._v3(V[heads]), np.ascontiguousarray(sd0, np.float32),
                self._v3(n0), np.ascontiguousarray(T, np.float32))
        dev = []
        for a in args:
            d = ti.ndarray(ti.math.vec3 if a.ndim == 2 else (ti.i32 if a.dtype == np.int32 else ti.f32), len(a))
            d.from_numpy(a)
            dev.append(d)
        cd = ti.ndarray(ti.i32, n)
        cd.from_numpy(np.ascontiguousarray(col, np.int32))
        for _s in range(int(steps)):
            self.k["strain_push"](Vd, *dev, float(STRAIN_TOL_M), step)
            self.k["apply_col"](Vd, step, cd)
        self.s.ti.sync()
        return Vd.to_numpy().astype(np.float64)

    def closest(self, P, nb, body: "_Body"):
        key = id(body)
        if key not in self._body:            # the body's arrays once per transfer (its CSR and faces never change)
            self._body[key] = (np.ascontiguousarray(body.off, np.int32), np.ascontiguousarray(body.v2t, np.int32),
                               np.ascontiguousarray(body.F, np.int32), self._v3(body.V), body)
        off, v2t, F, V, _keep = self._body[key]
        n = len(P)
        t = np.zeros(n, np.int32)
        bc = np.zeros((n, 3), np.float32)
        self.k["closest"](self._v3(P), np.ascontiguousarray(nb, np.int32), off, v2t, F, V, t, bc)
        self.s.ti.sync()
        bc = bc.astype(np.float64)
        return t.astype(np.int64), bc[:, 0], bc[:, 1], bc[:, 2]
