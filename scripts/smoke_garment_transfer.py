#!/usr/bin/env python3
"""The CPU garment transfer kernel (``app/core/garment_transfer.py``, plan 2026-12-20-garment-transfer.md stage 0).

Usage: ./.venv/bin/python scripts/smoke_garment_transfer.py
No server, no world DB, no GPU, no Blender. The optional template part [9] reads the shipped body template
hm08_anny_frozen through app.core.body_templates (throwaway paths.init / BODY_TEMPLATES_DIR) and SKIPs without it.

Expected values, derived by hand from the geometry:

Setup C (coaxial cylinders). Body: open tube, radius r = 0.12, z in [-0.30, 0.30] (L = 0.60), n_u = 64 columns at
theta_j = j * delta (delta = 2 pi / 64 = 0.0981748), 61 rings z_i = -0.30 + 0.01 i (b = 0.01); quad (i, j) split into
(i,j)(i,j+1)(i+1,j+1) and (i,j)(i+1,j+1)(i+1,j) (outward normals). Target: the same faces, R = 0.135, every z scaled
by a = L'/L = 1.1 (L' = 0.66). Garment: a Solidify-like wall over rings 15..45 (31 rings x 64 = n_single = 1984) on
the body's own angles and heights; layer 0 (inner, faces reversed like a Solidify's inner shell) at r + h, h = 0.006,
layer 1 (outer) at r + h + t, t = 0.003; ``n_single = 1984``.

  Normals. Every facet is a vertical plane whose normal is radial at the facet's mid angle. An interior vertex
  (rings 1..59) touches three triangles of the facet on its left and three of the one on its right (two in one quad,
  one in the other, per side), all of one area -> its area-weighted normal is exactly radial; the same on the target.
  Closest point. A garment vertex at radius rho > r straight out from body vertex (i, j): the plane of a
  neighbouring facet is closer (distance (rho - r) cos(pi/64)), but the foot of that perpendicular lies
  (rho - r) sin(pi/64) beyond the facet's edge; on that edge the nearest point is the vertex itself -> Q = body
  vertex (i, j), h_anchor = rho - r, tan = 0.

[1] bary_push on C: Q' = target vertex (R e(theta_j), a z_i); the frame rotation is the identity (normal radial; the
    anchor triangle's projected edges map by diag(R / r, a) as in [2], polar angle 0) -> inner radius exactly
    R + h = 0.141, outer R + h + t = 0.144, z' = a z. Radius tolerance: the facet sagitta R (1 - cos(pi/64)) =
    1.626e-4 m (a vertex-aligned garment hits it exactly). Circumferential edge ratio (R + h)/(r + h) = 1.1190476
    (outer 1.1162791), axial a = 1.1 (1e-9 relative); thickness t kept (wall_reversed_src 0 in the anchor: the outer
    layer lies h + t > h out); every vertex >= h = 6 mm
    off the target -> nothing pushed; inside_share == 0; radial + axial scaling keep every face's orientation ->
    flip_area_share == 0. Geometric wall pairs (n_single=None) = the same columns (partner at 3 mm is the nearest
    other garment vertex: ring step 10 mm, column step 12.4 mm; normals opposed).
    Stretch metric. Every body triangle has one circumferential chord c = 2 r sin(pi/64), one axial edge b and one
    diagonal d = sqrt(c^2 + b^2) (each triangle of the split has one of each), so the ring sum over ANY set of
    triangles is count * (c + b + d) -> the local scale is (c' + b' + d') / (c + b + d) with c = 0.0117762,
    c' = 0.0132483, b' = 0.011, d = 0.0154493, d' = 0.0172197: scale = 1.1139655.
    Edge ratios over the scale: axial 1.1 / 1.1139655 = 0.9874633 (2 x 1920 edges), outer diagonal 0.9964873
    (1920), inner diagonal 0.9978359 (1920), outer chord 1.1162791 / 1.1139655 = 1.0020769 (1984), inner chord
    1.1190476 / 1.1139655 = 1.0045622 (1984); 11648 edges. numpy's p01 sits at rank 0.01 * 11647 = 116.5 -> axial
    0.9874633; p99 at rank 11530.5, inside the top 1984 -> inner chord 1.0045622. The largest growth over the scaled
    rest is the inner chord's 2 (R + h) sin(pi/64) - 1.1139655 * 2 (r + h) sin(pi/64) = 0.063 mm < 1 mm, so every gated
    ratio is 1.0 -> stretch_max = 1.0.
[2] kernel_smooth on C (K = 48, sigma = 0.055). Every frame rotation is the identity: the normals stay radial, and the
    one-ring edges projected onto the tangent plane map exactly by diag(R / r, a) in (around, along) coordinates (the
    projection drops a chord's radial part: r sin(delta) -> R sin(delta), b -> a b), whose polar angle is 0. So
    P' = P + sum_k phi_k d_k, d_k = (R - r) e(theta_k) + (a - 1) z_k ez. In the tangent frame at Q = vertex (i, j) an
    anchor sits at x_k = (r sin dtheta_k, z_k - z_i); linear reproduction (sum phi = 1, sum phi x_k = 0) gives
    sum phi sin dtheta_k = 0 and sum phi z_k = z_i, so P' = (r + h + (R - r) sum phi cos dtheta_k) e(theta_j) + a z_i ez:
    radius R + h - E, E = (R - r) sum phi (1 - cos dtheta_k) (identity checked to 1e-9 with dtheta_k from the anchor's
    own nbr/phi), z' = a z exactly.
    Phi = sum |phi| <= 2: phi_k = w_k (1 - (x_k - m) g) with sum w = 1, so sum |phi| <= 1 + sum w |(x - m) g| <= 1 +
    sqrt(g^T C g) (Cauchy-Schwarz) and g^T C g = damp^2 * maha <= 1 (damp = 1 for maha <= 1, else 1 / maha).
    Bound on E: the 7 x 7 block of body vertices (columns j +- 3, rings i +- 3) holds 49 >= 48 points, so the 48
    nearest lie within the block corner's distance D, D^2 = h^2 + 2 r (r + h)(1 - cos 3 delta) + (3 b)^2; a vertex at
    angle offset dtheta has d^2 >= h^2 + 2 r (r + h)(1 - cos dtheta), so 1 - cos dtheta <= (1 - cos 3 delta) +
    9 b^2 / (2 r (r + h)) = 0.043060 + 0.029762 = 0.072822 and |E| <= |R - r| * 2 * 0.072822 = 2.1846e-3 m.
    The outer member: inner + t * (identity rotation of the radial source direction) -> radius inner + t.
    Circumferential ratio within 2 * 2.1846e-3 / (r + h); every vertex >= h - 2.1846e-3 = 3.8 mm > 2 mm off the
    target (nothing pushed); thickness, flips, inside_share as in [1].
[3] Push-out. Target B = target of C with rings 29..31 at R + 0.02 (a 2 cm ridge). The clearance target of a column is
    min(2 mm, max(h_inner, 1 mm)).
    a) kernel_smooth, C's wall (h = 6 mm -> target 2 mm), on a face list with ONE triangle under the garment reversed
       (quad ring 30, column 10, first triangle; on source and target alike). Each of its corners sums six equal-area
       triangle normals, three per adjacent facet; with one of them reversed the sum is 1 x n_A + 3 x n_B (n_A, n_B
       the two outward facet normals, delta apart), still outward, so no interpolated normal and no distance sign
       flips. Kernel_smooth blends the ridge over ~7 rings: precondition "the raw rebuild
       (push_passes=0) penetrates" (inside_share > 0). After transfer: push_converged, so by the loop's stop rule every
       vertex is >= 2 mm - 1e-6 m off the body; inside_share == 0; the wall moved as one column (thickness_err_mm
       <= 1e-6).
    b) bary_push, single sheet (n_single=0) at h = 1 mm -> target min(2, max(1, 1)) = 1 mm (not widened to 2 mm): on
       the cylinder part the rebuild is exactly 1 mm out (as [1]) and stays; at the ridge's concave creases the raw
       rebuild comes closer (precondition raw min < 1 mm). After: push_converged, min >= 1 mm - 1e-6 m, 0 <
       pushed_share < 1, inside_share == 0.
[4] Guards: topology_guard passes the same id + count and refuses another id, another count, an empty id; transfer
    refuses another vertex count and a row-permuted body_F (body_F_sha256); compute_anchor refuses n_single=2 on C's
    3968 vertices (!= 2 * 2) and a wall of t = 9 mm > PAIR_MAX_M 8 mm.
[5] Determinism: two runs bit-equal; fit_kernels.set_threads(1) vs (4) bit-equal (anchor arrays and V_dst), both modes.
[6] Rigid motion. Garment = C's wall turned by a quarter column (angles theta_j + delta / 4, so tan != 0 and Q lies
    on a facet, not on a vertex). Target = M body + t0 with M the rotation by 0.7 rad about (1, 2, 3)/sqrt(14) (not
    perpendicular to the horizontal body normals) and t0 = (0.3, -0.2, 0.5). Every target normal is M N and every
    projected edge M e, so the fitted tangent deformation is the identity and each frame rotation is M: bary P' = M Q + t0 + M (P - Q); kernel
    P' = sum phi (M X_k + t0 + M (P - X_k)) = M P + t0 (sum phi = 1). Expected in both modes: P' = M P + t0 to 1e-9;
    distances to the body are unchanged (> 2 mm: nothing pushed).
[7] Displacement smoothing. Target = body + c0 (c0 = (0.01, -0.02, 0.03)): every frame rotation is the identity and
    every displacement is c0 (to rounding); a smoothing step adds lambda * sum_j (D_j - D_i) / deg_i = 0 for a constant
    field -> smooth_iters = 6 equals smooth_iters = 0 and both equal G + c0 (1e-12), both modes.
    Single spike (``_smooth_displacement`` on the single sheet of [8], one Laplace pass, lambda 0.5, no Taubin pair since
    1 // 2 = 0): displacement 1 at interior vertex v (degree 6: (i, j+-1), (i+-1, j), (i+1, j+1), (i-1, j-1)) ->
    v: 1 + 0.5 (6 * (0 - 1)) / 6 = 0.5; each neighbour (degree 6, one non-zero neighbour v): 0 + 0.5 (1 - 0) / 6 =
    1/12; every other vertex 0 (1e-15).
[8] Welding. A single sheet (rings 15..45 at r + h) whose column 0 is duplicated as a UV seam would be (the faces of
    the last quad column use the copies), n_single=None: welded to 1984 vertices (1984 + 31 in), and after transfer
    (both modes, smooth_iters = 4) every copy is bit-equal to its original.
[10] Polar correction of the triangle frame (bary_push). Garment: a single sheet (n_single=0) at r + h, turned by a
    quarter column AND lifted by a quarter ring (angles theta_j + delta / 4, heights z_i + b / 4), so Q lies inside a
    facet triangle (all barycentrics > 0; precondition) and P - Q is no pure normal offset (tan != 0). Target C. The
    projected triangle edges map by diag(R / r, a) in the orthogonal (horizontal, vertical) directions of the tangent
    plane, a symmetric map: polar angle 0, the frame rotation is the identity (the edge basis alone would turn: a
    diagonal edge grows by a different factor around than along). So P' = Q' + (P - Q), Q' the same barycentric point
    on the target triangle = the same chord parameter on the larger facet with z scaled by a (1e-9).
[11] Pinched push-out. Body: two parallel 11 x 11 plates (spacing 1 cm) — lower at z = 0 (normals +z), upper at
    z = 20 mm on the source and z = g = 3 mm on the target (normals -z); garment: a 3 x 3 sheet at z = 2.5 mm over the
    plates' centre (n_single=0). Anchor: nearest is the lower plate, h = 2.5 mm -> clearance target min(2, 2.5) = 2 mm
    (c). Rebuild: the lower plate did not move, identity frames -> z = 2.5 mm. Pass 1: the upper plate is 0.5 mm away,
    need 1.5 -> z = 1.0 mm (= g - c). Pass 2: the lower plate is 1.0 mm away, need 2c - g = 1.0, upwards against the
    previous step -> omega 1/2, pinched -> z = g - c + (2c - g)/2 = g/2 = 1.5 mm. No non-pinched column is left ->
    stop: every vertex at z = 1.5 mm (1e-12), min_clearance 1.5 mm, pinched_share 1, push_converged True, 2 passes.
[9] Template (optional): hull = template vertices V0 + 0.008 n (n = area-weighted normal), kept where the nearest
    template vertex of the offset point is its own (scipy's cKDTree here: an independent check of the module's
    pykdtree queries), faces with all three corners kept, n_single=0. Precondition: anchor h >= 2 mm everywhere, so
    every column's target is 2 mm. Target = s * V0, s = 1.05: same unit normals and frame edges (identity rotations)
    and Q' = s Q, so bary_push gives P' = s Q + (P - Q):
        |P' - s P| = |s - 1| |P - Q| <= 0.05 * 0.008 = 4e-4 m (+1e-9)
    (|P - Q| <= distance to the own vertex = 8 mm). P' lies >= s|P - Q| - (s - 1)|P - Q| = |P - Q| >= h >= 2 mm off
    the scaled body -> nothing pushed. Every edge changes by at most 2 * 4e-4 = 0.8 mm against its scaled rest s l0
    (< stretch_gate.GATE_MIN_GROW_M 1 mm) -> stretch_max == 1.0.
    kernel_smooth: P' - s P = (s - 1)(sum phi_k X_k - P), so per vertex
        |P' - s P| <= |s - 1| (|P - Q| + sum_k |phi_k| (|X_k - P| + |P - Q|)) = lim
    (sum phi = 1 holds also where the correction is damped); where s |P - Q| - lim >= 2 mm for every vertex (checked
    as a precondition), nothing is pushed.
"""
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_SCRATCH = Path(tempfile.mkdtemp(prefix="smoke-garment-transfer-"))
os.environ["BODY_TEMPLATES_DIR"] = str(_SCRATCH / "body_templates")
from app.core import paths  # noqa: E402
paths.init(_SCRATCH / "world")
paths.init_instance(_SCRATCH / "instance")

import numpy as np  # noqa: E402
from app.core import fit_kernels  # noqa: E402
from app.core import garment_transfer as gtr  # noqa: E402

FAILS = []
T0 = time.perf_counter()


def check(label, ok, got=None):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok or got is None else f"  got: {got!r}"))
    if not ok:
        FAILS.append(label)


NU, NV = 64, 61
DELTA = 2 * math.pi / NU
r, R, h, t, b, a = 0.12, 0.135, 0.006, 0.003, 0.01, 1.1
RING0, RING1 = 15, 45
NR = RING1 - RING0 + 1
N_SINGLE = NR * NU
SAG = R * (1 - math.cos(math.pi / NU))
BOUND_B = (1 - math.cos(3 * DELTA)) + 9 * b * b / (2 * r * (r + h))
SIN = math.sin(math.pi / NU)
SCALE = (2 * R * SIN + a * b + math.hypot(2 * R * SIN, a * b)) / (2 * r * SIN + b + math.hypot(2 * r * SIN, b))


def tube(radius_of_ring, z_of_ring, rings, phase=0.0):
    """Vertices ring-major (index = ring * NU + col) at the given radius / height per ring."""
    th = np.arange(NU) * DELTA + phase
    return np.concatenate([np.stack([radius_of_ring(i) * np.cos(th), radius_of_ring(i) * np.sin(th),
                                     np.full(NU, z_of_ring(i))], 1) for i in rings])


def tube_faces(n_rings, base=0, flip=False):
    F = []
    for i in range(n_rings - 1):
        for j in range(NU):
            p, q = i * NU + j, i * NU + (j + 1) % NU
            F += [(p, q, q + NU), (p, q + NU, p + NU)]
    F = np.asarray(F, np.int64) + base
    return F[:, ::-1].copy() if flip else F


def wall(phase=0.0, thick=t):
    gi = tube(lambda i: r + h, z_src, range(RING0, RING1 + 1), phase)
    go = tube(lambda i: r + h + thick, z_src, range(RING0, RING1 + 1), phase)
    return np.concatenate([gi, go]), np.concatenate([tube_faces(NR, flip=True), tube_faces(NR, base=N_SINGLE)])


def raises(fn, exc):
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001 - the wrong exception is a failure too
        return False
    return False


z_src = lambda i: -0.30 + b * i  # noqa: E731
body_V = tube(lambda i: r, z_src, range(NV))
body_F = tube_faces(NV)
tgt_V = tube(lambda i: R, lambda i: a * z_src(i), range(NV))
bump_V = tube(lambda i: R + (0.02 if 29 <= i <= 31 else 0.0), lambda i: a * z_src(i), range(NV))
G, GF = wall()
rad = lambda V: np.hypot(V[:, 0], V[:, 1])  # noqa: E731
col_of = np.arange(N_SINGLE) % NU
ring_of = np.arange(N_SINGLE) // NU


def ratios(V):
    out = {}
    for name, sl in (("inner", slice(0, N_SINGLE)), ("outer", slice(N_SINGLE, 2 * N_SINGLE))):
        s0, s1 = G[sl], V[sl]
        nxt = ring_of * NU + (col_of + 1) % NU
        up = np.arange(N_SINGLE - NU) + NU
        circ = np.linalg.norm(s1[nxt] - s1, axis=1) / np.linalg.norm(s0[nxt] - s0, axis=1)
        ax = np.linalg.norm(s1[up] - s1[up - NU], axis=1) / np.linalg.norm(s0[up] - s0[up - NU], axis=1)
        out[name] = (circ, ax)
    return out


def common_checks(tag, V, m, radius_err, an):
    check(f"{tag} z' = a z (1e-9)", np.abs(V[:, 2] - a * G[:, 2]).max() <= 1e-9, np.abs(V[:, 2] - a * G[:, 2]).max())
    rt = ratios(V)
    ax_err = max(np.abs(rt[k][1] - a).max() for k in rt)
    check(f"{tag} axial edge ratio L'/L = 1.1 (1e-9)", ax_err <= 1e-9, ax_err)
    check(f"{tag} wall thickness kept (thickness_err_mm <= 1e-6), anchor wall_reversed_src == 0",
          m["thickness_err_mm"] <= 1e-6 and float(an["wall_reversed_src"]) == 0.0, m)
    check(f"{tag} inside_share == 0, flip_area_share == 0", m["inside_share"] == 0.0 and m["flip_area_share"] == 0.0, m)
    check(f"{tag} nothing pushed (all >= {(h - radius_err) * 1e3:.4f} mm), push_converged",
          m["pushed_share"] == 0.0 and m["push_converged"] and m["min_clearance_mm"] >= (h - radius_err) * 1e3 - 1e-6,
          (m["pushed_share"], m["min_clearance_mm"]))
    check(f"{tag} device cpu, {m['n_wall_members']} wall members", m["device"] == "cpu" and m["n_wall_members"] == N_SINGLE, m)
    return rt


try:
    # [1] bary_push
    anc_b = gtr.compute_anchor(G, GF, body_V, body_F, mode="bary_push", n_single=N_SINGLE)
    Vb, mb = gtr.transfer(anc_b, tgt_V, body_F, min_clearance_m=0.002)
    e_in = np.abs(rad(Vb[:N_SINGLE]) - (R + h)).max()
    e_out = np.abs(rad(Vb[N_SINGLE:]) - (R + h + t)).max()
    check(f"[1] bary inner radius 0.141 within sagitta {SAG:.4e} (max err {e_in:.2e})", e_in <= SAG + 1e-9, e_in)
    check(f"[1] bary outer radius 0.144 within sagitta (max err {e_out:.2e})", e_out <= SAG + 1e-9, e_out)
    rt = common_checks("[1] bary", Vb, mb, SAG, anc_b)
    ci = np.abs(rt["inner"][0] - (R + h) / (r + h)).max()
    co = np.abs(rt["outer"][0] - (R + h + t) / (r + h + t)).max()
    check("[1] bary circumferential ratio 1.1190476 / outer 1.1162791 (1e-9)", ci <= 1e-9 and co <= 1e-9, (ci, co))
    check(f"[1] bary stretch: local scale {SCALE:.7f} = 1.1139655, p99 = 1.0045622, p01 = 0.9874633, max = 1.0 "
          f"(got {mb['stretch_p99']:.7f} / {mb['stretch_p01']:.7f} / {mb['stretch_max']})",
          abs(SCALE - 1.1139655) < 5e-8 and abs(mb["stretch_p99"] - (R + h) / (r + h) / SCALE) <= 1e-9
          and abs(mb["stretch_p01"] - a / SCALE) <= 1e-9 and mb["stretch_max"] == 1.0, mb)
    anc_g = gtr.compute_anchor(G, GF, body_V, body_F, mode="bary_push", n_single=None)
    same_cols = np.array_equal(anc_g["wall_inner"][anc_g["weld_inv"]], anc_g["weld_inv"][anc_b["wall_inner"]])
    check("[1] geometric wall pairs == n_single columns", same_cols and len(anc_g["garment_V"]) == len(G), None)
    check("[1] inner member = layer 0 (smaller h), t = 3 mm",
          np.array_equal(anc_b["wall_inner"], np.tile(np.arange(N_SINGLE), 2))
          and np.abs(anc_b["wall_t"][N_SINGLE:] - t).max() <= 1e-12, None)

    # [2] kernel_smooth
    anc_k = gtr.compute_anchor(G, GF, body_V, body_F, mode="kernel_smooth", n_single=N_SINGLE, k=48, sigma_m=0.055)
    Vk, mk = gtr.transfer(anc_k, tgt_V, body_F, min_clearance_m=0.002)
    phi, nbr = anc_k["phi"][:N_SINGLE], anc_k["nbr"][:N_SINGLE].astype(np.int64)
    check("[2] kernel: sum phi = 1 (1e-12), nbr int32", np.abs(anc_k["phi"].sum(1) - 1).max() <= 1e-12
          and anc_k["nbr"].dtype == np.int32, None)
    PHI = float(np.abs(anc_k["phi"]).sum(1).max())
    check(f"[2] kernel: Phi = max sum |phi| = {PHI:.6f} <= 2", PHI <= 2 + 1e-9, PHI)
    dth = ((nbr % NU) - col_of[:, None]) * DELTA
    E = (R - r) * (phi * (1 - np.cos(dth))).sum(1)
    ident = np.abs(rad(Vk[:N_SINGLE]) - (R + h - E)).max()
    check(f"[2] kernel radius identity R + h - (R-r) sum phi (1 - cos dtheta) (1e-9; err {ident:.2e})", ident <= 1e-9, ident)
    bound = abs(R - r) * 2 * BOUND_B
    e_in = np.abs(rad(Vk[:N_SINGLE]) - (R + h)).max()
    e_out = np.abs(rad(Vk[N_SINGLE:]) - (R + h + t)).max()
    check(f"[2] kernel inner radius 0.141 within |R-r| 2 0.072822 = {bound:.4e} (max err {e_in:.2e})", e_in <= bound, e_in)
    check(f"[2] kernel outer radius 0.144 within the same bound (max err {e_out:.2e})", e_out <= bound, e_out)
    rt = common_checks("[2] kernel", Vk, mk, bound, anc_k)
    tol_c = 2 * bound / (r + h)
    ci = np.abs(rt["inner"][0] - (R + h) / (r + h)).max()
    check(f"[2] kernel circumferential ratio 1.1190476 within {tol_c:.2e} (err {ci:.2e})", ci <= tol_c, ci)

    # [3] push-out
    F_flip = body_F.copy()
    tf = 2 * (30 * NU + 10)
    F_flip[tf] = F_flip[tf][::-1]
    anc_kf = gtr.compute_anchor(G, GF, body_V, F_flip, mode="kernel_smooth", n_single=N_SINGLE)
    _, raw_m = gtr.transfer(anc_kf, bump_V, F_flip, push_passes=0)
    check(f"[3a] precondition: raw kernel rebuild penetrates the ridge (inside_share {raw_m['inside_share']:.4f}, "
          f"{raw_m['max_penetration_mm']:.2f} mm)", raw_m["inside_share"] > 0.0, raw_m["inside_share"])
    _, mp = gtr.transfer(anc_kf, bump_V, F_flip, min_clearance_m=0.002)
    check(f"[3a] kernel push-out converged, min {mp['min_clearance_mm']:.6f} mm >= 2 - 1e-3 ({mp['push_passes']} passes)",
          mp["push_converged"] and mp["min_clearance_mm"] >= 2.0 - 1e-3, mp)
    check("[3a] one reversed body triangle under the garment: inside_share == 0", mp["inside_share"] == 0.0, mp["inside_share"])
    check("[3a] push-out keeps the wall (thickness_err_mm <= 1e-6, none reversed)",
          mp["thickness_err_mm"] <= 1e-6 and float(anc_kf["wall_reversed_src"]) == 0.0, mp)
    G1 = tube(lambda i: r + 0.001, z_src, range(RING0, RING1 + 1))
    F1 = tube_faces(NR)
    anc_1 = gtr.compute_anchor(G1, F1, body_V, body_F, mode="bary_push", n_single=0)
    _, raw1 = gtr.transfer(anc_1, bump_V, body_F, push_passes=0)
    _, m1 = gtr.transfer(anc_1, bump_V, body_F, min_clearance_m=0.002)
    check(f"[3b] bary h = 1 mm: raw min {raw1['min_clearance_mm']:.4f} mm < 1 -> converged, min "
          f"{m1['min_clearance_mm']:.6f} mm >= 1 - 1e-3 (not widened to 2), pushed {m1['pushed_share']:.3f}",
          raw1["min_clearance_mm"] < 1.0 and m1["push_converged"] and m1["min_clearance_mm"] >= 1.0 - 1e-3
          and 0.0 < m1["pushed_share"] < 1.0 and m1["inside_share"] == 0.0, m1)

    # [4] guards
    ID = "ab" * 32
    check("[4] guard: same topology_id + count passes", not raises(lambda: gtr.topology_guard(ID, ID, 50122, 50122), Exception))
    check("[4] guard: another topology_id", raises(lambda: gtr.topology_guard(ID, "cd" * 32, 50122, 50122), gtr.TopologyMismatch))
    check("[4] guard: another vertex count", raises(lambda: gtr.topology_guard(ID, ID, 50122, 50001), gtr.TopologyMismatch))
    check("[4] guard: empty topology_id", raises(lambda: gtr.topology_guard("", ID, 1, 1), gtr.TopologyMismatch))
    check("[4] transfer onto another vertex count", raises(lambda: gtr.transfer(anc_b, tgt_V[:-NU], body_F), gtr.TopologyMismatch))
    perm = np.random.default_rng(7).permutation(len(body_F))
    check("[4] transfer with a row-permuted body_F (sha256)", raises(lambda: gtr.transfer(anc_b, tgt_V, body_F[perm]), gtr.TopologyMismatch))
    check("[4] n_single=2 on 3968 vertices -> ValueError",
          raises(lambda: gtr.compute_anchor(G, GF, body_V, body_F, mode="bary_push", n_single=2), ValueError))
    G9, GF9 = wall(thick=0.009)
    check("[4] a 9 mm wall with n_single -> ValueError",
          raises(lambda: gtr.compute_anchor(G9, GF9, body_V, body_F, mode="bary_push", n_single=N_SINGLE), ValueError))

    # [5] determinism
    def run(mode, threads):
        fit_kernels.set_threads(threads)
        an = gtr.compute_anchor(G, GF, body_V, body_F, mode=mode, n_single=N_SINGLE)
        V, m = gtr.transfer(an, bump_V, body_F, smooth_iters=4)
        return an, V, m

    same = lambda x, y: x.keys() == y.keys() and all(np.array_equal(x[k], y[k]) for k in x)  # noqa: E731
    for mode in gtr.MODES:
        a1, v1, r1 = run(mode, 4)
        a2, v2, r2 = run(mode, 4)
        a3, v3, r3 = run(mode, 1)
        check(f"[5] {mode}: two runs bit-equal", same(a1, a2) and np.array_equal(v1, v2) and r1 == r2)
        check(f"[5] {mode}: 1 vs 4 threads bit-equal", same(a1, a3) and np.array_equal(v1, v3) and r1 == r3)
    fit_kernels.set_threads(4)

    # [6] rigid motion
    ax = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    M = np.eye(3) + math.sin(0.7) * K + (1 - math.cos(0.7)) * (K @ K)
    t0 = np.array([0.3, -0.2, 0.5])
    rig_V = body_V @ M.T + t0
    GT, GTF = wall(phase=DELTA / 4)
    for mode in gtr.MODES:
        an = gtr.compute_anchor(GT, GTF, body_V, body_F, mode=mode, n_single=N_SINGLE)
        V6, m6 = gtr.transfer(an, rig_V, body_F)
        err = np.abs(V6 - (GT @ M.T + t0)).max()
        tanmax = float(np.linalg.norm(an["tan"], axis=1).max())
        check(f"[6] {mode}: rigid motion P' = M P + t0 (1e-9; err {err:.2e}; |tan| max {tanmax * 1e3:.3f} mm > 0)",
              err <= 1e-9 and tanmax > 1e-5 and m6["pushed_share"] == 0.0, (err, m6["pushed_share"]))

    # [7] displacement smoothing of a constant displacement
    c0 = np.array([0.01, -0.02, 0.03])
    for mode in gtr.MODES:
        an = gtr.compute_anchor(G, GF, body_V, body_F, mode=mode, n_single=N_SINGLE)
        V0_, _ = gtr.transfer(an, body_V + c0, body_F)
        V6_, m7 = gtr.transfer(an, body_V + c0, body_F, smooth_iters=6)
        check(f"[7] {mode}: smoothing a constant displacement changes nothing (1e-12)",
              np.abs(V6_ - V0_).max() <= 1e-12 and np.abs(V6_ - (G + c0)).max() <= 1e-12,
              (np.abs(V6_ - V0_).max(), np.abs(V6_ - (G + c0)).max()))

    # [8] welding of a duplicated seam column
    GS = tube(lambda i: r + h, z_src, range(RING0, RING1 + 1))
    FS = tube_faces(NR)
    dup = np.arange(NR) * NU                                     # column 0 of every ring
    GSd = np.concatenate([GS, GS[dup]])
    copy_of = np.full(len(GS), -1)
    copy_of[dup] = len(GS) + np.arange(NR)
    FSd = FS.copy()
    last = np.isin(np.arange(len(FS)) // 2 % NU, [NU - 1])       # the faces of quad column 63 (-> column 0)
    sub = FSd[last]
    FSd[last] = np.where(np.isin(sub, dup), copy_of[sub], sub)
    for mode in gtr.MODES:
        an = gtr.compute_anchor(GSd, FSd, body_V, body_F, mode=mode, n_single=None)
        V8, m8 = gtr.transfer(an, bump_V, body_F, smooth_iters=4)
        check(f"[8] {mode}: welded {m8['n_garment']} -> {m8['n_welded']}, seam copies bit-equal to their originals",
              m8["n_welded"] == len(GS) and np.array_equal(V8[len(GS):], V8[dup]), m8["n_welded"])

    # [7] single spike (on [8]'s single sheet)
    v0 = 15 * NU + 10
    D = np.zeros((len(GS), 3))
    D[v0, 0] = 1.0
    Ds = gtr._smooth_displacement(D, FS, 1)
    nb = [v0 - 1, v0 + 1, v0 - NU, v0 + NU, v0 + NU + 1, v0 - NU - 1]
    rest = np.ones(len(GS), bool)
    rest[[v0] + nb] = False
    check("[7] single spike, smooth_iters=1: centre 0.5, its 6 neighbours 1/12, all else 0 (1e-15)",
          abs(Ds[v0, 0] - 0.5) <= 1e-15 and np.abs(Ds[nb, 0] - 1 / 12).max() <= 1e-15
          and np.abs(Ds[rest]).max() <= 1e-15 and np.abs(Ds[:, 1:]).max() == 0.0, (Ds[v0], Ds[nb, 0]))

    # [10] polar correction of the triangle frame
    GQ = tube(lambda i: r + h, lambda i: z_src(i) + b / 4, range(RING0, RING1 + 1), DELTA / 4)
    anq = gtr.compute_anchor(GQ, tube_faces(NR), body_V, body_F, mode="bary_push", n_single=0)
    inner_bary = float(np.minimum(np.minimum(anq["u"], anq["v"]), anq["w"]).min())
    Ftq = body_F[anq["tri"]]
    bq = np.stack([anq["u"], anq["v"], anq["w"]], 1)[:, :, None]
    Qs = (bq * body_V[Ftq]).sum(1)
    Qt = (bq * tgt_V[Ftq]).sum(1)
    Vq, mq = gtr.transfer(anq, tgt_V, body_F)
    expq = (Qt + (anq["garment_V"] - Qs))[anq["weld_inv"]]
    errq = np.abs(Vq - expq).max()
    tanq = float(np.linalg.norm(anq["tan"], axis=1).max())
    check(f"[10] bary, Q inside its triangle (min barycentric {inner_bary:.3f}) and tan != 0 ({tanq * 1e3:.3f} mm): "
          f"P' = Q' + (P - Q) (1e-9; err {errq:.1e})", inner_bary > 1e-6 and tanq > 1e-6 and errq <= 1e-9, errq)

    # [11] pinched push-out between two plates
    xs = (np.arange(11) - 5) * 0.01

    def plate(z, up):
        X, Y = np.meshgrid(xs, xs, indexing="ij")
        Vp = np.stack([X.ravel(), Y.ravel(), np.full(X.size, z)], 1)
        Fp = []
        for i in range(10):
            for j in range(10):
                p = i * 11 + j
                Fp += [(p, p + 11, p + 12), (p, p + 12, p + 1)]
        Fp = np.asarray(Fp, np.int64)
        return Vp, (Fp if up else Fp[:, ::-1].copy())

    lo_V, lo_F = plate(0.0, True)
    hs_V, hi_F = plate(0.020, False)
    ht_V, _ = plate(0.003, False)
    PF = np.concatenate([lo_F, hi_F + len(lo_V)])
    PS = np.concatenate([lo_V, hs_V])
    PT = np.concatenate([lo_V, ht_V])
    gx = np.array([-0.01, 0.0, 0.01])
    GX, GY = np.meshgrid(gx, gx, indexing="ij")
    GP = np.stack([GX.ravel(), GY.ravel(), np.full(9, 0.0025)], 1)
    GPF = np.array([(i * 3 + j, i * 3 + j + 3, i * 3 + j + 4) for i in range(2) for j in range(2)]
                   + [(i * 3 + j, i * 3 + j + 4, i * 3 + j + 1) for i in range(2) for j in range(2)], np.int64)
    anp = gtr.compute_anchor(GP, GPF, PS, PF, mode="bary_push", n_single=0)
    Vp_, mp_ = gtr.transfer(anp, PT, PF, min_clearance_m=0.002)
    check(f"[11] plates g = 3 mm < 2 c: every vertex at g/2 = 1.5 mm (err {np.abs(Vp_[:, 2] - 0.0015).max():.1e}), "
          f"pinched_share {mp_['pinched_share']}, converged {mp_['push_converged']}, {mp_['push_passes']} passes, "
          f"min_clearance {mp_['min_clearance_mm']:.6f} mm",
          np.abs(Vp_[:, 2] - 0.0015).max() <= 1e-12 and mp_["pinched_share"] == 1.0 and mp_["push_converged"]
          and mp_["push_passes"] == 2 and abs(mp_["min_clearance_mm"] - 1.5) <= 1e-9 and anp["h"].min() >= 0.002, mp_)

    # [9] template (optional)
    tpl, arr = None, None
    try:
        from app.core import body_templates  # noqa: E402
        tpl = body_templates.get_template("hm08_anny_frozen")
        arr = body_templates.load_arrays(tpl) if tpl is not None else None
    except Exception as exc:  # noqa: BLE001 - optional part
        print(f"SKIP [9] template not loadable: {exc}")
    if arr is None:
        if tpl is None:
            print("SKIP [9] template hm08_anny_frozen not present")
    else:
        # scipy's cKDTree on purpose: the selection is independent of the module's pykdtree path
        from scipy.spatial import cKDTree
        V0 = np.asarray(arr["V0"], np.float64)
        F0 = np.asarray(arr["F"], np.int64)
        HT, S = 0.008, 1.05
        off = V0 + HT * gtr.vertex_normals(V0, F0)
        _, near = cKDTree(V0).query(off, k=1)
        keep = near == np.arange(len(V0))
        fk = keep[F0].all(1)
        remap = np.full(len(V0), -1, np.int64)
        remap[keep] = np.arange(int(keep.sum()))
        GH, FH = off[keep], remap[F0[fk]]
        print(f"     [9] hull: {len(GH)} of {len(V0)} vertices, {len(FH)} faces")
        for mode in gtr.MODES:
            t1 = time.perf_counter()
            an = gtr.compute_anchor(GH, FH, V0, F0, mode=mode, n_single=0)
            Vt, mt = gtr.transfer(an, S * V0, F0)
            dt = time.perf_counter() - t1
            GHw = an["garment_V"]
            pq = np.sqrt(an["h"] ** 2 + (an["tan"] ** 2).sum(1))
            check(f"[9] {mode}: precondition anchor h >= 2 mm (min {an['h'].min() * 1e3:.3f} mm)", an["h"].min() >= 0.002)
            dev = np.linalg.norm(Vt - S * GH, axis=1)
            if mode == "bary_push":
                lim = np.full(len(GH), abs(S - 1) * HT + 1e-9)
                pre = True
            else:
                dk = np.linalg.norm(V0[an["nbr"].astype(np.int64)] - GHw[:, None, :], axis=2)
                limw = abs(S - 1) * (pq + (np.abs(an["phi"]) * (dk + pq[:, None])).sum(1)) + 1e-9
                pre = float((S * pq - limw).min()) >= 0.002
                check(f"[9] kernel_smooth: precondition s|P-Q| - lim >= 2 mm (min {(S * pq - limw).min() * 1e3:.3f} mm)", pre)
                lim = limw[an["weld_inv"]]
            check(f"[9] {mode}: |P' - s P| within the derived bound (max {dev.max() * 1e3:.4f} mm, bound max "
                  f"{lim.max() * 1e3:.4f} mm; {dt:.2f} s)", bool((dev <= lim).all()), float((dev - lim).max()))
            if pre:
                check(f"[9] {mode}: nothing pushed, inside_share == 0", mt["pushed_share"] == 0.0 and mt["inside_share"] == 0.0,
                      (mt["pushed_share"], mt["inside_share"]))
            if mode == "bary_push":
                check("[9] bary_push: stretch_max == 1.0 (every change < 1 mm against s l0)", mt["stretch_max"] == 1.0, mt["stretch_max"])
            print(f"     [9] {mode} metrics: " + ", ".join(f"{k}={v}" for k, v in mt.items()))
    print(f"\n     runtime {time.perf_counter() - T0:.1f} s")
finally:
    shutil.rmtree(_SCRATCH, ignore_errors=True)

print(f"\n{'ALL PASS' if not FAILS else f'{len(FAILS)} FAILED'}")
sys.exit(1 if FAILS else 0)
