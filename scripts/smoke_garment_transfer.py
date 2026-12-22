#!/usr/bin/env python3
"""The garment transfer kernel (``app/core/garment_transfer.py``, plan 2026-12-20-garment-transfer.md stages 0 and 1).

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
    Stretch metric (against the body-predicted length, ``_vertex_J`` / ``_predicted_lengths``). At body vertex (i, j), in
    its (around t, along z, radial n) basis, the one-ring edges are the chords r (+-sin delta, 0, -gamma) (gamma =
    1 - cos delta = 0.0048153), the axial edges (0, +-b, 0) and the diagonals r (+-sin delta, 0, -gamma) +- (0, b, 0),
    each counted twice (two faces at the vertex hold it); on the target R for r and a b for b. Every cross sum of the
    n component with t or z cancels between an edge and its opposite, so J splits: on (t, z) the edges map exactly by
    diag(R / r, a); on n, J_nn = kappa = (8 R r gamma^2 + w) / (8 r^2 gamma^2 + w), w = the mean squared ring edge =
    (2 c^2 + 2 b^2) / 3 = 1.59120e-4 (c = 2 r sin(delta / 2), a diagonal squared is c^2 + b^2): kappa = 1.0020637
    (the normal term, which maps the radial normal to itself, outweighs the chords' tiny radial parts). A row lies
    straight out from its anchor vertex, so its J is that vertex's. Predicted lengths: axial a b (ratio 1 exactly, 2 x
    1920 edges); a chord at radius x (x = r + h inner, r + h + t outer) x S, S = sqrt((R/r)^2 sin^2 delta + kappa^2
    gamma^2), against its length X q, q = sqrt(sin^2 delta + gamma^2) = 2 sin(delta / 2), X = x + R - r: inner chord
    0.9949565, outer 0.9924949 (1984 each); a diagonal sqrt(X^2 q^2 + a^2 b^2) / sqrt(x^2 S^2 + a^2 b^2): inner
    0.9969005, outer 0.9953067 (1920 each). numpy's p01 (rank 116.5 of 11648) lies in the lowest class -> outer chord
    0.9924949; p99 (rank 11530.5) in the top 3840 -> axial 1.0. Every edge is within 1 mm of its prediction -> stretch_max
    = 1.0. Tolerance 2e-8: A carries a 1e-12 m^2 regularisation, relative 6e-9 against its smallest diagonal entry
    (1.59e-4). Inside [1 / 1.15, 1.15] everywhere: the strain limit moves nothing; every row and face sample sits at its
    source clearance (a cloth face spans the same angles as its body facet, both at the facet's normal distance
    h cos(pi/64) on source and target), so nothing is pushed under the source-offset target (``keep_offset=True``) either.
[2] kernel_smooth on C (K = 48, sigma = 0.055), with the stage-0 push (``keep_offset=False, strain_limit=0``: the
    blend alone is checked here). Every frame rotation is the identity: the normals stay radial, and the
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
    b) ``keep_offset=True`` (source-offset target): the blend's radius lies E below R + h, so the rows sit up to 2.2 mm closer
       than their source offset h = 6 mm; the push restores it: push_converged, every row >= h - 1e-6 m off the target,
       offset_capped_share 0 (a single smooth tube: no column pinched by the probe), the wall kept (thickness_err_mm
       <= 1e-6).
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
[10] Polar correction of the triangle frame (bary_push; stage-0 push, ``keep_offset=False, strain_limit=0``). Garment: a single sheet (n_single=0) at r + h, turned by a
    quarter column AND lifted by a quarter ring (angles theta_j + delta / 4, heights z_i + b / 4), so Q lies inside a
    facet triangle (all barycentrics > 0; precondition) and P - Q is no pure normal offset (tan != 0). Target C. The
    projected triangle edges map by diag(R / r, a) in the orthogonal (horizontal, vertical) directions of the tangent
    plane, a symmetric map: polar angle 0, the frame rotation is the identity (the edge basis alone would turn: a
    diagonal edge grows by a different factor around than along). So P' = Q' + (P - Q), Q' the same barycentric point
    on the target triangle = the same chord parameter on the larger facet with z scaled by a (1e-9).
[11] Pinched push-out. Body: two parallel 11 x 11 plates (spacing 1 cm) — lower at z = 0 (normals +z), upper at
    z = 20 mm on the source and z = g = 3 mm on the target (normals -z); garment: a 3 x 3 sheet at z = 2.5 mm over the
    plates' centre (n_single=0), ``keep_offset=True``. Anchor: nearest is the lower plate, h = 2.5 mm. The probe push to the source offset
    2.5 mm: pass 1 the upper plate is 0.5 mm away, need 2.0, down to z = 0.5 mm; pass 2 the lower plate is 0.5 mm away,
    need 2.0 upwards, against the previous step -> pinched: every column is capped (offset_capped_share 1) and falls
    back to the stage-0 target min(2, 2.5) = 2 mm (c). The strain limit has nothing to do (all rows move alike) and its
    linearised push stops on the tangent plane; each round's exact push then lands as follows. From the rebuild: the lower plate did not move, identity frames -> z = 2.5 mm. Pass 1: the upper plate is 0.5 mm away,
    need 1.5 -> z = 1.0 mm (= g - c). Pass 2: the lower plate is 1.0 mm away, need 2c - g = 1.0, upwards against the
    previous step -> omega 1/2, pinched -> z = g - c + (2c - g)/2 = g/2 = 1.5 mm. No non-pinched column is left ->
    stop: every vertex at z = 1.5 mm (1e-12), min_clearance 1.5 mm, pinched_share 1, push_converged True.
[12] Missing body vertices (NaN rows, ``template_vertices`` of a body with a cut-out). Block X = rings 29..31 x columns
    9..11 (9 vertices, under the wall: rings 15..45).
    a) X NaN on source AND target, target = M body + t0 ([6]'s rigid motion; X NaN there too). A face with a NaN corner
       is no bary candidate and a NaN vertex no kernel neighbour, so no anchor touches X (every ``tri`` corner and every
       ``nbr`` finite). Normals are summed over the valid faces only and move with M, so every frame rotation is still M
       and [6]'s argument holds for any anchor: P' = M P + t0 (1e-9), both modes. Nothing was filled
       (``dst_filled_verts`` 0, ``anchor_filled_share`` 0).
    b) X NaN on the target only, target = the body with every z scaled by a (radius r kept). The displacement
       D = (0, 0, (a - 1) z) is discrete-harmonic on this mesh: the six neighbours of (i, j) lie on rings i, i, i+1, i-1,
       i+1, i-1, so the uniform Laplacian of z is 2 z_i + 2 z_i + 2 z_i - 6 z_i = 0. ``fill_missing`` solves exactly that
       Laplace system with the known rows fixed, so it returns the 9 missing rows as body + D (1e-12) and marks exactly
       them. The transfer on the filled target then equals the transfer on the complete target (1e-9), both modes;
       ``dst_filled_verts`` 9, and ``anchor_filled_share`` >= 18 / 3968 (bary: each of the 9 X vertices is the closest
       point of its own column's two layers; kernel: those 18 rows have it among their 48 neighbours, see [2]).
    c) Unfillable: source rings 28 and 32 NaN (complete rings: the source graph is cut there), target rings 29..31 NaN.
       Rings 29..31 then form a component of the source's edges without a known vertex: ``fill_missing`` leaves them NaN;
       the wall's rows over rings 29..31 anchor there (bary: the closest point is the own vertex), so ``transfer``
       raises ``AnchorMissing`` (both modes); ``compute_anchor`` itself succeeds (rings 28 / 32 are just no candidates).
[13] ``judge_transfer``: [1]'s metrics (bary_push on C: inside 0, flips 0, stretch_max 1.0, p99 1.0, p01 0.9924949,
     thickness ~0, converged) with a rest-pose poke of 0 and a squashed share of 0 on the chest pass every gated row (p01 0.992 >= 1 / 1.3 = 0.769, p99 1.0 <=
     1 + STRETCH_BAND = 1.3); without any ``draped`` the gate pose's poke row is refused (``missing``), so the transfer is
     not passed; ``pinched_share`` 0.5 is reported only (gate False) and passes nothing by itself;
     the same with ``stretch_p99`` removed -> that row refused (value None, missing), the others unchanged; with
     ``push_converged`` False -> refused; ``draped = {rest: poke 0.004, sit: poke 0.02}`` -> the rest row (gate pose)
     passes (0.004 < 0.005), the sit row fails and is gated too (every measured pose is) -> False; sit 0.004 -> True.
     ``squash``: chest 0.05 passes and 0.051 does not, upper arm 0.09 passes (limit 0.10), an unlisted zone (neck) 0.06
     is refused (0.05), no ``squash`` at all -> a refused row "squash".
[14] Accelerated path (optional; SKIP when no Taichi session starts): ``transfer(accelerate=True)`` on [1] and [2]
     (smooth_iters 4) runs the blend, the smoothing and the closest-triangle search as f32 kernels. Bound against the
     float64 path: f32 unit roundoff u = 2^-24 = 6.0e-8; every coordinate is below 0.5 m; a kernel blend sums K = 48
     terms of ~10 operations each with sum |phi| <= 2 ([2]): <= 48 * 10 * u * 0.5 m * 2 = 2.9e-5 m; the smoothing (6
     steps of convex-ish averages) and the f32 closest point add rounding of the same order on far fewer terms, so
     5e-5 m is the derived worst case. Two accelerated runs are bit-equal (each vertex is computed on its own, in a
     fixed order); ``compute`` "taichi", ``device`` named.
     b) The same on a disturbed fixture, so the strain limit's kernels (``strain_push`` / ``apply_col``) really act:
     [15]'s plate as source, the target plate's centre vertex lifted 12 mm (a cone 1-1.4 cm wide), a 7 x 7 sheet
     (1 cm spacing) 3 mm above it, bary_push, defaults (strain limit on). The push-out lifts the rows over the tip, so
     without the limit edges stretch (precondition: the default run moves some row > 1 mm against
     ``strain_limit=0``, and its stretch_max is lower). The strain limit adds 90 passes of at most 6 edge terms of ~10
     f32 operations per column on coordinates below 0.07 m: <= 90 * 6 * 10 * u * 0.07 m = 2.3e-7 m on top of the
     bound above, so accelerated against numpy stays within 5e-5 m; two accelerated runs bit-equal.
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
    as a precondition), nothing is pushed. Both with the stage-0 push (``keep_offset=False, strain_limit=0``): the offset
    derivation above is of the blend. The stretch metric's prediction is s on the tangent plane and between 1 and s
    along the normal ([1]'s kappa), so it stays within (s - 1) x an edge's normal component of s l0 — a hull edge of
    1 cm bends a fraction of a millimetre off its tangent plane -> every growth stays under 1 mm: stretch_max 1.0.
[15] Face samples. Body: an 11 x 11 plate (spacing 1 cm, normals +z); the target is the same plate with its centre vertex
    lifted 5 mm (a cone over the triangles at that vertex, reaching 1-1.4 cm out). Garment: a 3 x 3 sheet (2 cm spacing,
    8 triangles) at z = 3 mm, n_single=0, ``keep_offset=True`` (a sample keeps its own source clearance), shifted by (2/3, 4/3) cm so the tip lies under the centroid of the face of
    rows (0, 3, 4); its nearest row is then 0.94 cm from the tip, where the cone is at most 0.3 mm high, so every row
    stays >= 1 mm clear (precondition, raw rebuild) while that centroid lies 2 mm under the tip (precondition: a face
    sample with negative clearance). Without samples nothing would move. With them the push restores each sample's own
    source clearance (3 mm, the flat source): push_converged, sample_min_clearance_mm >= 3 - 1e-3, and only the rows
    around the tip moved (0 < pushed_share < 1).
[16] Strain limit (``_strain_limit`` alone, no push: target -1). A 5 x 5 single sheet, 1 cm spacing, lies flat far above a
    plate; its centre row is moved 6 mm sideways, so its four axial neighbours' edges reach 1.6 / 0.4 of their 1 cm
    rest. Band [1 / 1.15, 1.15] around 1 cm: a fixed point of the Jacobi step leaves no edge out of the band beyond
    STRAIN_TOL_M. After 3 x 30 passes every edge lies within [0.869565 cm, 1.15 cm] +- STRAIN_TOL_M, rows away from the
    disturbance stay put within 1e-3 m, and a second run is bit-equal. Tolerance: the Jacobi step moves a column
    only by its edges outside the band by more than STRAIN_TOL_M (1e-7 m); a state where no edge is is a FIXED point
    (one more pass returns it bit for bit). Conversely, at a fixed point every edge is within STRAIN_TOL_M, because a
    violated edge moves its two ends unless their other edges cancel it exactly, which this disturbance (one
    displaced vertex, every violated edge pulling it back the same way) cannot do. So: the result of 3 x 30 passes is
    checked to be such a fixed point (one more pass, bit-equal), and every edge within the band +- STRAIN_TOL_M
    (+1e-12 m float slack). Measured: the excess falls from 1.2e-3 m after one pass to 6e-8 m after 20.
[17] Waviness metrics. Three triangles (0,1,2), (1,3,2), (2,3,4) on the flat points 0 (0,0), 1 (1,0), 2 (0,1), 3 (1,1),
    4 (0,2) share exactly the interior edges 1-2 and 2-3, so ``_edge_face_pairs`` gives the face pairs {0, 1} and {1, 2} (in either order);
    flat, every face normal is (0,0,1) and every bend 0. Lifting vertex 4 to (0.5, 1, 1) turns face 2 about its edge 2-3:
    (3-2) x (4-2) = (1,0,0) x (0.5,0,1) = (0,-1,0), at right angles to (0,0,1), so edge 2-3 bends 90 deg (1e-9) and
    edge 1-2 stays 0. ``judge_transfer`` gates ``bend_gain`` per kind (``BEND_GAIN_BY_KIND``): a top at 0.055 -> 0.054
    passes, 0.056 and a missing value are refused; a kind without its own limit (jacket, through ``metrics["kind"]``)
    gets the strictest 0.01 -> 0.011 refused; trousers 0.01 -> 0.011 refused, 0.009 passes.
[18] ``transfer_weights`` on one template triangle (0, 1, 2). Source skin Hips / Spine / Extra (parents "", Hips, Spine;
    mixamorig names): v0 Hips 1, v1 Spine 1, v2 Spine .5 + Extra .5. Target skin Hips / Spine / Breast (parents "",
    Hips, Spine): v0 Hips 1, v1 Hips .5 + Spine .5, v2 Spine .25 + Breast .75. Over U = (hips, spine, extra, breast,
    tail): D0 = 0, D1 = (+.5, -.5, 0, 0), D2 = (0, -.25, -.5, +.75). bary_push rows (u, v, w):
    row 0 (1,0,0), Hips 1 -> Hips 1.
    row 1 (0,1,0), Spine 1 -> + D1 = Hips .5, Spine .5 (tie: the lower target index first).
    row 2 (0,.5,.5), Spine .5 + Extra .5 -> + (D1 + D2) / 2 = (.25, -.375, -.25, .375) -> Hips .25, Spine .125,
       Extra .25, Breast .375; Extra folds onto its parent Spine -> Hips .25, Spine .375, Breast .375 (sum 1; joints
       in the order Spine, Breast, Hips).
    row 3: a wall member of row 2 (wall_inner 2) anchored at v0: it takes row 2's change -> the same as row 2.
    row 4 (0,0,1), Hips 1 -> + D2 = Hips 1, Spine -.25, Extra -.5, Breast .75 -> folded Spine -.75 -> clipped to 0
       (clipped_max .75) -> Hips 1, Breast .75 renormalised to 4/7, 3/7.
    row 5 (1,0,0), Tail 1 (no parent anywhere) -> folded onto the target's Hips -> Hips 1.
    folded = [extra, tail]; at most 3 influences per row, so nothing is cut (cut_max 0); names = the target's own.
    top_k 2: row 2 keeps Spine and Breast (.375 each; Hips .25 is dropped) -> .5 / .5, cut_max .25. The same skin on both bodies: D = 0, the garment's own weights back exactly
    (changed_max 0). kernel_smooth, nbr (0, 1, 2), phi (.5, .75, -.25) (sums to 1), Spine 1: d = .75 D1 - .25 D2 =
    (.375, -.3125, .125, -.1875) -> Hips .375, Spine .6875 + .125 (Extra folded) = .8125, Breast -.1875 clipped ->
    renormalised over 1.1875; rows (0, 0) hands it to two garment vertices.
    Missing target vertex (W4): a fourth template vertex v3 on the triangle (1, 3, 2); the source skin has it (Hips 1),
    the target's is all zero. Its D is filled like a position (``fill_missing``: v3's only template neighbours are
    v1 and v2, so D3 = (D1 + D2) / 2 = (.25, -.375, -.25, .375)); a row anchored at v3 with Hips 1 -> Hips 1.25, Spine
    -.375 - .25 (Extra folded) = -.625 -> clipped -> Hips 1.25, Breast .375 over 1.625 = 10/13, 3/13;
    dst_filled_verts 1. (Unfilled, D3 = 0 would keep Hips 1.)
[19] ``carry_deltas``, two random shapes on [1]'s garment, both modes: on the source body itself the deformation gradient
    is the identity -> the deltas back; a rigid move (R, t) -> R d (1e-9: the weights sum to 1 and every vertex has the
    same gradient). A wall's outer row carries its inner row's delta. [15]'s flat plate scaled by 1.2 under its sheet:
    every ring edge lies in the plate, so the gradient is 1.2 along x and y and 1 along the normal z.
[20] ``squash_by_zone``: a strip of 10 unit cells (pattern), laid flat at 1 cm a unit with the first two cells at half
    width: their smaller stretch is half the median -> 0.5 < 0.75 -> share 2 / 10 = 0.2; the whole strip at 0.6 of its size
    -> the zone's median moves with it -> still 0.2; the first five cells one zone, the rest another -> 2 / 5 = 0.4 (its
    median is the full width: 3 of 5) and 0; undistorted -> 0. ``body_zone``: Spine2 chest, LeftForeArm fore_arm,
    RightUpLeg thigh, Tail none.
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
GAM = 1 - math.cos(DELTA)
W_RING = (2 * (2 * r * SIN) ** 2 + 2 * b * b) / 3
KAPPA = (8 * R * r * GAM ** 2 + W_RING) / (8 * r * r * GAM ** 2 + W_RING)
S_J = math.sqrt((R / r) ** 2 * math.sin(DELTA) ** 2 + KAPPA ** 2 * GAM ** 2)
Q_C = math.sqrt(math.sin(DELTA) ** 2 + GAM ** 2)
RAW = {"keep_offset": False, "strain_limit": 0}             # the stage-0 push: the blend alone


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
    check(f"{tag} device numpy, {m['n_wall_members']} wall members", m["device"] == "numpy" and m["n_wall_members"] == N_SINGLE, m)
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
    x_o = r + h + t
    co_pred = (x_o + R - r) * Q_C / (x_o * S_J)
    check(f"[1] bary stretch against J: kappa {KAPPA:.7f} = 1.0020637, p99 = 1.0 (axial), p01 = outer chord "
          f"{co_pred:.7f} = 0.9924949, max = 1.0 (got {mb['stretch_p99']:.9f} / {mb['stretch_p01']:.9f} / "
          f"{mb['stretch_max']})",
          abs(KAPPA - 1.0020637) < 5e-8 and abs(co_pred - 0.9924949) < 5e-8 and abs(mb["stretch_p99"] - 1.0) <= 2e-8
          and abs(mb["stretch_p01"] - co_pred) <= 2e-8 and mb["stretch_max"] == 1.0, mb)
    anc_g = gtr.compute_anchor(G, GF, body_V, body_F, mode="bary_push", n_single=None)
    same_cols = np.array_equal(anc_g["wall_inner"][anc_g["weld_inv"]], anc_g["weld_inv"][anc_b["wall_inner"]])
    check("[1] geometric wall pairs == n_single columns", same_cols and len(anc_g["garment_V"]) == len(G), None)
    check("[1] inner member = layer 0 (smaller h), t = 3 mm",
          np.array_equal(anc_b["wall_inner"], np.tile(np.arange(N_SINGLE), 2))
          and np.abs(anc_b["wall_t"][N_SINGLE:] - t).max() <= 1e-12, None)

    # [2] kernel_smooth
    anc_k = gtr.compute_anchor(G, GF, body_V, body_F, mode="kernel_smooth", n_single=N_SINGLE, k=48, sigma_m=0.055)
    Vk, mk = gtr.transfer(anc_k, tgt_V, body_F, min_clearance_m=0.002, **RAW)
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
    _v2b, m2b = gtr.transfer(anc_k, tgt_V, body_F, min_clearance_m=0.002, keep_offset=True)
    check(f"[2b] default target: the source offset h = 6 mm restored (min {m2b['min_clearance_mm']:.6f} mm), converged, "
          f"none capped, wall kept", m2b["push_converged"] and m2b["min_clearance_mm"] >= h * 1e3 - 1e-3
          and m2b["offset_capped_share"] == 0.0 and m2b["thickness_err_mm"] <= 1e-6, m2b)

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
    Vq, mq = gtr.transfer(anq, tgt_V, body_F, **RAW)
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
    Vp_, mp_ = gtr.transfer(anp, PT, PF, min_clearance_m=0.002, keep_offset=True)
    check(f"[11] plates g = 3 mm < 2 c: every vertex at g/2 = 1.5 mm (err {np.abs(Vp_[:, 2] - 0.0015).max():.1e}), "
          f"pinched_share {mp_['pinched_share']}, converged {mp_['push_converged']}, {mp_['push_passes']} passes, "
          f"min_clearance {mp_['min_clearance_mm']:.6f} mm",
          np.abs(Vp_[:, 2] - 0.0015).max() <= 1e-12 and mp_["pinched_share"] == 1.0 and mp_["push_converged"]
          and mp_["offset_capped_share"] == 1.0 and abs(mp_["min_clearance_mm"] - 1.5) <= 1e-9
          and anp["h"].min() >= 0.002, mp_)

    # [12] missing body vertices
    X = np.array([ring * NU + col for ring in (29, 30, 31) for col in (9, 10, 11)])
    rig_V = body_V @ M.T + t0
    srcX, rigX = body_V.copy(), rig_V.copy()
    srcX[X] = np.nan
    rigX[X] = np.nan
    for mode in gtr.MODES:
        an = gtr.compute_anchor(G, GF, srcX, body_F, mode=mode, n_single=N_SINGLE)
        okv = np.isfinite(srcX).all(1)
        clean = bool(okv[body_F[an["tri"]]].all()) and (mode != "kernel_smooth" or bool(okv[an["nbr"].astype(np.int64)].all()))
        V12, m12 = gtr.transfer(an, rigX, body_F)
        err = np.abs(V12 - (G @ M.T + t0)).max()
        check(f"[12a] {mode}: no anchor touches the NaN block; rigid P' = M P + t0 (err {err:.1e}); nothing filled",
              clean and err <= 1e-9 and m12["dst_filled_verts"] == 0 and m12["anchor_filled_share"] == 0.0,
              (clean, err, m12["dst_filled_verts"], m12["anchor_filled_share"]))
    zt = body_V * np.array([1.0, 1.0, a])
    ztX = zt.copy()
    ztX[X] = np.nan
    filled_V, filled = gtr.fill_missing(body_V, ztX, body_F)
    ferr = np.abs(filled_V[X] - zt[X]).max()
    check(f"[12b] fill_missing: exactly the 9 rows filled, = body + (0, 0, (a - 1) z) (err {ferr:.1e})",
          int(filled.sum()) == 9 and bool(filled[X].all()) and ferr <= 1e-12, (int(filled.sum()), ferr))
    for mode in gtr.MODES:
        an = gtr.compute_anchor(G, GF, body_V, body_F, mode=mode, n_single=N_SINGLE)
        Vf, mf = gtr.transfer(an, ztX, body_F)
        Vc, _mc = gtr.transfer(an, zt, body_F)
        d = np.abs(Vf - Vc).max()
        check(f"[12b] {mode}: transfer on the filled target = on the complete one (err {d:.1e}); filled 9, "
              f"anchor_filled_share {mf['anchor_filled_share']:.4f} >= 18/3968",
              d <= 1e-9 and mf["dst_filled_verts"] == 9 and mf["anchor_filled_share"] >= 18 / 3968 - 1e-12,
              (d, mf["dst_filled_verts"], mf["anchor_filled_share"]))
    srcC = body_V.copy()
    srcC[np.r_[28 * NU:29 * NU, 32 * NU:33 * NU]] = np.nan
    tgtC = tgt_V.copy()
    tgtC[29 * NU:32 * NU] = np.nan
    _fv, fm = gtr.fill_missing(srcC, tgtC, body_F)
    check("[12c] fill_missing leaves the cut-off rings 29..31 unfilled", not bool(fm.any()) and
          bool(np.isnan(_fv[29 * NU:32 * NU]).all()), int(fm.sum()))
    for mode in gtr.MODES:
        an = gtr.compute_anchor(G, GF, srcC, body_F, mode=mode, n_single=N_SINGLE)
        try:
            gtr.transfer(an, tgtC, body_F)
            check(f"[12c] {mode}: AnchorMissing raised", False, "no error")
        except gtr.AnchorMissing as exc:
            check(f"[12c] {mode}: AnchorMissing raised ({str(exc)[:70]}...)", True)

    # [13] judge_transfer on [1]'s metrics
    an = gtr.compute_anchor(G, GF, body_V, body_F, mode="bary_push", n_single=N_SINGLE)
    _v13, m13 = gtr.transfer(an, tgt_V, body_F)
    rows0 = {r["check"]: r for r in gtr.judge_transfer(m13)}
    check("[13] no draped -> the gate pose's poke row refused (missing), not passed",
          rows0["poke_share[rest]"].get("missing") and rows0["poke_share[rest]"]["gate"]
          and not gtr.transfer_passed(list(rows0.values())), rows0.get("poke_share[rest]"))
    m13 = {**m13, "draped": {"rest": {"poke_share": 0.0}}, "gate_pose": "rest", "squash": {"chest": 0.0}}
    rows = gtr.judge_transfer(m13)
    gated = [r["check"] for r in rows if r["gate"]]
    check(f"[13] [1]'s metrics + rest poke 0 pass every gated row ({len(gated)} gated)",
          gtr.transfer_passed(rows) and set(gtr.TRANSFER_GATED) <= set(gated), [r for r in rows if not r["ok"]])
    rp = {r["check"]: r for r in gtr.judge_transfer({**m13, "pinched_share": 0.5})}
    check("[13] pinched_share 0.5 is reported, not gated", rp["pinched_share"]["gate"] is False
          and gtr.transfer_passed(list(rp.values())), rp.get("pinched_share"))
    miss = {k: v for k, v in m13.items() if k != "stretch_p99"}
    rr = {r["check"]: r for r in gtr.judge_transfer(miss)}
    check("[13] stretch_p99 missing -> refused row (value None), the others pass",
          rr["stretch_p99"]["ok"] is False and rr["stretch_p99"]["value"] is None and rr["stretch_p99"].get("missing")
          and all(r["ok"] for k, r in rr.items() if k != "stretch_p99"), rr["stretch_p99"])
    rr = gtr.judge_transfer({**m13, "push_converged": False})
    check("[13] push_converged False -> refused", not gtr.transfer_passed(rr))
    rr = gtr.judge_transfer({**m13, "draped": {"rest": {"poke_share": 0.004}, "sit": {"poke_share": 0.02}}})
    by = {r["check"]: r for r in rr}
    rr2 = gtr.judge_transfer({**m13, "draped": {"rest": {"poke_share": 0.004}, "sit": {"poke_share": 0.004}}})
    check("[13] poke rows: rest 0.004 passes, sit 0.02 fails and is gated -> refused; sit 0.004 -> passed",
          by["poke_share[rest]"]["ok"] and by["poke_share[rest]"]["gate"] and not by["poke_share[sit]"]["ok"]
          and by["poke_share[sit]"]["gate"] and not gtr.transfer_passed(rr) and gtr.transfer_passed(rr2), by)
    rr = gtr.judge_transfer({**m13, "draped": {"rest": {"poke_share": 0.006}}})
    check("[13] rest poke 0.006 -> refused", not gtr.transfer_passed(rr))

    def sq13(squash):
        return gtr.transfer_passed(gtr.judge_transfer({**m13, "squash": squash}))
    none13 = {r["check"]: r for r in gtr.judge_transfer({k: v for k, v in m13.items() if k != "squash"})}
    got13 = [sq13({"chest": 0.05}), sq13({"chest": 0.051}), sq13({"upper_arm": 0.09}), sq13({"neck": 0.06})]
    check(f"[13] squash rows {got13} == [True, False, True, False]; none -> refused row",
          got13 == [True, False, True, False] and none13["squash"].get("missing") and not none13["squash"]["ok"], got13)

    # [20] squash_by_zone and body_zone
    n20 = 10
    uv20 = np.array([[i, j] for i in range(n20 + 1) for j in range(2)], float)
    F20 = np.array([f for i in range(n20) for f in ((2 * i, 2 * i + 2, 2 * i + 3), (2 * i, 2 * i + 3, 2 * i + 1))], np.int64)
    x20 = np.r_[0.0, np.cumsum([0.5, 0.5] + [1.0] * 8)]
    V20 = np.array([[x20[i], j, 0] for i in range(n20 + 1) for j in range(2)], float) * 0.01
    z20 = np.array(["chest"] * 20)
    two20 = np.array(["chest"] * 10 + ["belly"] * 10)
    a20 = gtr.squash_by_zone(V20, F20, uv20, z20)
    b20 = gtr.squash_by_zone(V20 * 0.6, F20, uv20, z20)
    c20 = gtr.squash_by_zone(V20, F20, uv20, two20)
    V20b = V20.copy()
    V20b[:, 0] = uv20[:, 0] * 0.01
    d20 = gtr.squash_by_zone(V20b, F20, uv20, z20)
    check(f"[20] 2 of 10 cells at half width: {a20}; the whole at 0.6: {b20}; two zones: {c20}; flat: {d20}",
          abs(a20["chest"] - 0.2) <= 1e-12 and abs(b20["chest"] - 0.2) <= 1e-12 and abs(c20["chest"] - 0.4) <= 1e-12
          and c20["belly"] == 0.0 and d20 == {"chest": 0.0}, (a20, b20, c20, d20))
    n20b = [gtr.body_zone(j) for j in ("mixamorig:Spine2", "LeftForeArm", "mixamorig:RightUpLeg", "Tail")]
    check(f"[20] zones {n20b}", n20b == ["chest", "fore_arm", "thigh", ""], n20b)

    # [14] accelerated path (optional)
    import importlib.util
    have_ti = importlib.util.find_spec("taichi") is not None
    if not have_ti:
        print("SKIP [14] no taichi")
    else:
        for mode in gtr.MODES:
            an = gtr.compute_anchor(G, GF, body_V, body_F, mode=mode, n_single=N_SINGLE)
            Vn_, _mn = gtr.transfer(an, tgt_V, body_F, smooth_iters=4)
            Va_, ma_ = gtr.transfer(an, tgt_V, body_F, smooth_iters=4, accelerate=True)
            Vb_, _mb = gtr.transfer(an, tgt_V, body_F, smooth_iters=4, accelerate=True)
            if ma_.get("compute") != "taichi":
                print(f"SKIP [14] {mode}: no Taichi session ({ma_.get('compute')})")
                continue
            d = float(np.abs(Va_ - Vn_).max())
            check(f"[14] {mode}: accelerated ({ma_['device']}) within 5e-5 m of numpy (max {d:.1e}), two runs bit-equal",
                  d <= 5e-5 and np.array_equal(Va_, Vb_), d)
        xs14 = (np.arange(11) - 5) * 0.01
        X14, Y14 = np.meshgrid(xs14, xs14, indexing="ij")
        P14 = np.stack([X14.ravel(), Y14.ravel(), np.zeros(X14.size)], 1)
        F14 = np.asarray([f for i in range(10) for j in range(10) for f in
                          ((i * 11 + j, i * 11 + j + 11, i * 11 + j + 12), (i * 11 + j, i * 11 + j + 12, i * 11 + j + 1))],
                         np.int64)
        P14t = P14.copy()
        P14t[60, 2] = 0.012
        g14 = (np.arange(7) - 3) * 0.01
        GX14, GY14 = np.meshgrid(g14, g14, indexing="ij")
        G14 = np.stack([GX14.ravel() + 0.001, GY14.ravel() + 0.002, np.full(49, 0.003)], 1)
        GF14 = np.array([(i * 7 + j, i * 7 + j + 7, i * 7 + j + 8) for i in range(6) for j in range(6)]
                        + [(i * 7 + j, i * 7 + j + 8, i * 7 + j + 1) for i in range(6) for j in range(6)], np.int64)
        an14 = gtr.compute_anchor(G14, GF14, P14, F14, mode="bary_push", n_single=0)
        V14o, m14o = gtr.transfer(an14, P14t, F14, strain_limit=0)
        V14n, m14n = gtr.transfer(an14, P14t, F14)
        V14a, m14a = gtr.transfer(an14, P14t, F14, accelerate=True)
        V14b, _m = gtr.transfer(an14, P14t, F14, accelerate=True)
        if m14a.get("compute") == "taichi":
            moved = float(np.abs(V14n - V14o).max())
            d14 = float(np.abs(V14a - V14n).max())
            check(f"[14b] disturbed: the limit acts (moves {moved * 1e3:.2f} mm, stretch_max {m14o['stretch_max']:.3f} -> "
                  f"{m14n['stretch_max']:.3f}); accelerated within 5e-5 m of numpy (max {d14:.1e}), bit-equal reruns",
                  moved > 1e-3 and m14n["stretch_max"] < m14o["stretch_max"] and d14 <= 5e-5
                  and np.array_equal(V14a, V14b), (moved, d14))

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
            Vt, mt = gtr.transfer(an, S * V0, F0, **RAW)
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
    # [15] face samples: a cone under a cloth face
    xs15 = (np.arange(11) - 5) * 0.01
    X15, Y15 = np.meshgrid(xs15, xs15, indexing="ij")
    P15 = np.stack([X15.ravel(), Y15.ravel(), np.zeros(X15.size)], 1)
    F15 = np.asarray([f for i in range(10) for j in range(10) for f in
                      ((i * 11 + j, i * 11 + j + 11, i * 11 + j + 12), (i * 11 + j, i * 11 + j + 12, i * 11 + j + 1))],
                     np.int64)
    P15t = P15.copy()
    P15t[60, 2] = 0.005                                          # the centre vertex (5, 5) at (0, 0)
    g15 = np.array([-0.02, 0.0, 0.02])
    GX15, GY15 = np.meshgrid(g15, g15, indexing="ij")
    # the sheet shifted so the cone's tip (0, 0) is the centroid of face (0, 3, 4): rows (-0.02,-0.02), (0,-0.02), (0,0)
    off15 = -np.array([(-0.02 + 0.0 + 0.0) / 3, (-0.02 - 0.02 + 0.0) / 3, 0.0])
    G15 = np.stack([GX15.ravel(), GY15.ravel(), np.full(9, 0.003)], 1) + off15
    GF15 = np.array([(i * 3 + j, i * 3 + j + 3, i * 3 + j + 4) for i in range(2) for j in range(2)]
                    + [(i * 3 + j, i * 3 + j + 4, i * 3 + j + 1) for i in range(2) for j in range(2)], np.int64)
    an15 = gtr.compute_anchor(G15, GF15, P15, F15, mode="bary_push", n_single=0)
    _r15, raw15 = gtr.transfer(an15, P15t, F15, push_passes=0)
    samp = gtr._face_samples(GF15, np.ones(9, bool))
    cen = (samp[1][:, :, None] * _r15[samp[0]]).sum(1)
    under = gtr._Body(P15t, F15).closest(cen)["sd"].min()
    check(f"[15] precondition: rows clear the cone (raw min {raw15['min_clearance_mm']:.2f} mm >= 1), a face sample is "
          f"below its tip ({under * 1e3:.2f} mm < 0)", raw15["min_clearance_mm"] >= 1.0 and under < 0.0,
          (raw15["min_clearance_mm"], under))
    _v15, m15 = gtr.transfer(an15, P15t, F15, min_clearance_m=0.002, keep_offset=True)
    check(f"[15] face samples pushed out: converged, sample min {m15['sample_min_clearance_mm']:.4f} mm >= 3 - 1e-3, "
          f"pushed {m15['pushed_share']:.3f} in (0, 1)", m15["push_converged"]
          and m15["sample_min_clearance_mm"] >= 3.0 - 1e-3 and 0.0 < m15["pushed_share"] < 1.0, m15)

    # [16] strain limit alone
    g16 = np.arange(5) * 0.01
    GX16, GY16 = np.meshgrid(g16, g16, indexing="ij")
    V16 = np.stack([GX16.ravel(), GY16.ravel(), np.full(25, 0.5)], 1)
    E16 = np.array([(i * 5 + j, i * 5 + j + 1) for i in range(5) for j in range(4)]
                   + [(i * 5 + j, i * 5 + j + 5) for i in range(4) for j in range(5)], np.int64)
    V16d = V16.copy()
    V16d[12, 0] += 0.006
    l16 = np.full(len(E16), 0.01)
    body16 = gtr._Body(P15, F15)

    def sl16():
        return gtr._strain_limit(V16d, body16, np.full(25, -1), np.full(25, -1.0), E16, l16 / 1.15, l16 * 1.15,
                                 gtr.STRAIN_ROUNDS, gtr.STRAIN_STEPS)

    W16 = sl16()
    ln16 = np.linalg.norm(W16[E16[:, 1]] - W16[E16[:, 0]], axis=1)
    far = np.array([0, 4, 20, 24])
    W16b = gtr._strain_limit(W16, body16, np.full(25, -1), np.full(25, -1.0), E16, l16 / 1.15, l16 * 1.15, 1, 1)
    tol16 = gtr.STRAIN_TOL_M + 1e-12
    check(f"[16] strain limit: a fixed point (one more pass bit-equal), every edge in [{ln16.min() * 100:.6f}, "
          f"{ln16.max() * 100:.6f}] cm within [0.869565, 1.15] cm +- STRAIN_TOL_M, corners moved <= 1e-3 m, rerun "
          f"bit-equal", np.array_equal(W16b, W16) and ln16.min() >= 0.01 / 1.15 - tol16 and ln16.max() <= 0.0115 + tol16
          and np.abs(W16[far] - V16d[far]).max() <= 1e-3 and np.array_equal(W16, sl16()), (ln16.min(), ln16.max()))

    # [19] carry_deltas
    rng19 = np.random.default_rng(19)
    d19 = rng19.normal(size=(2, len(G), 3)) * 0.02
    c19, s19 = math.cos(0.7), math.sin(0.7)
    R19 = np.array([[c19, 0, s19], [0, 1, 0], [-s19, 0, c19]]) @ np.array([[1, 0, 0], [0, c19, -s19], [0, s19, c19]])
    for mode in gtr.MODES:
        an19 = gtr.compute_anchor(G, GF, body_V, body_F, mode=mode, n_single=N_SINGLE)
        inner19 = np.asarray(an19["wall_inner"], np.int64)
        w19 = d19[:, np.where(inner19 >= 0, inner19, np.arange(len(G)))]
        same = gtr.carry_deltas(an19, body_V, body_F, d19)
        turned = gtr.carry_deltas(an19, body_V @ R19.T + [0.3, -0.2, 0.1], body_F, d19)
        err = [float(np.abs(x - y).max()) for x, y in ((same, w19), (turned, w19 @ R19.T))]
        check(f"[19] {mode}: same body d, rigid R d (max errors {err})", max(err) <= 1e-9, err)
    p19 = rng19.normal(size=(1, 9, 3)) * 0.02
    g19 = gtr.carry_deltas(gtr.compute_anchor(G15, GF15, P15, F15, mode="bary_push", n_single=0), P15 * 1.2, F15, p19)
    check("[19] plate scaled by 1.2: (1.2, 1.2, 1) d", np.abs(g19 - p19 * [1.2, 1.2, 1.0]).max() <= 1e-9,
          np.abs(g19 - p19 * [1.2, 1.2, 1.0]).max())

    # [17] waviness metrics
    F17 = np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4]], np.int64)
    e1_17, e2_17 = gtr._edge_face_pairs(F17)
    V17 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 2, 0]], float)
    V17f = V17.copy()
    V17f[4] = [0.5, 1.0, 1.0]
    def fn17(V):
        return np.cross(V[F17[:, 1]] - V[F17[:, 0]], V[F17[:, 2]] - V[F17[:, 0]])
    d17 = gtr._dihedral_deg(fn17(V17f), e1_17, e2_17)
    pairs17 = sorted(tuple(sorted(p)) for p in zip(e1_17.tolist(), e2_17.tolist()))
    check(f"[17] edge pairs {pairs17} == [(0, 1), (1, 2)]; bends {np.round(d17, 9).tolist()} (flat: all 0)",
          pairs17 == [(0, 1), (1, 2)] and np.abs(gtr._dihedral_deg(fn17(V17), e1_17, e2_17)).max() <= 1e-6
          and abs(sorted(d17)[0]) <= 1e-6 and abs(sorted(d17)[1] - 90.0) <= 1e-9, d17)
    _ok17 = {"inside_share": 0.0, "max_penetration_mm": 0.0, "flip_area_share": 0.0, "stretch_max": 1.0,
             "stretch_p99": 1.0, "stretch_p01": 1.0, "thickness_err_mm": 0.0, "push_converged": True,
             "draped": {"rest": {"poke_share": 0.0}}, "gate_pose": "rest", "squash": {"chest": 0.0}}
    j17a = gtr.judge_transfer({**_ok17, "bend_gain": 0.054}, kind="top")
    j17b = gtr.judge_transfer({**_ok17, "bend_gain": 0.056}, kind="top")
    j17c = gtr.judge_transfer(dict(_ok17), kind="top")
    j17d = gtr.judge_transfer({**_ok17, "bend_gain": 0.011, "kind": "jacket"})
    j17e = gtr.judge_transfer({**_ok17, "bend_gain": 0.011}, kind="trousers")
    j17f = gtr.judge_transfer({**_ok17, "bend_gain": 0.009}, kind="trousers")
    check("[17] bend_gain per kind: top 0.054 passes, 0.056 refused, missing refused; an unlisted kind (jacket) and "
          "trousers 0.011 refused, trousers 0.009 passes",
          gtr.transfer_passed(j17a) and not gtr.transfer_passed(j17b) and not gtr.transfer_passed(j17c)
          and not gtr.transfer_passed(j17d) and not gtr.transfer_passed(j17e) and gtr.transfer_passed(j17f),
          (j17a, j17b, j17c, j17d, j17e, j17f))
    # [18] transfer_weights
    F18 = np.array([[0, 1, 2]], np.int64)
    src18 = {"joints": np.array([[0, 0, 0, 0], [1, 0, 0, 0], [1, 2, 0, 0]]),
             "weights": np.array([[1.0, 0, 0, 0], [1.0, 0, 0, 0], [0.5, 0.5, 0, 0]]),
             "names": ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:Extra"],
             "parents": ["", "mixamorig:Hips", "mixamorig:Spine"]}
    dst18 = {"joints": np.array([[0, 0, 0, 0], [0, 1, 0, 0], [1, 2, 0, 0]]),
             "weights": np.array([[1.0, 0, 0, 0], [0.5, 0.5, 0, 0], [0.25, 0.75, 0, 0]]),
             "names": ["Hips", "Spine", "Breast"], "parents": ["", "Hips", "Spine"]}
    gn18 = ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:Extra", "Tail"]
    gj18 = np.array([[0, 0, 0, 0], [1, 0, 0, 0], [1, 2, 0, 0], [1, 2, 0, 0], [0, 0, 0, 0], [3, 0, 0, 0]])
    gw18 = np.array([[1.0, 0, 0, 0], [1.0, 0, 0, 0], [0.5, 0.5, 0, 0], [0.5, 0.5, 0, 0], [1.0, 0, 0, 0],
                     [1.0, 0, 0, 0]])
    an18 = {"mode": np.array("bary_push"), "tri": np.zeros(6, np.int64),
            "u": np.array([1, 0, 0, 1, 0, 1.0]), "v": np.array([0, 1, 0.5, 0, 0, 0.0]),
            "w": np.array([0, 0, 0.5, 0, 1, 0.0]), "wall_inner": np.array([-1, -1, 2, 2, -1, -1])}

    def dense18(J, Wt):
        out = np.zeros((len(J), 3))
        for c in range(J.shape[1]):
            np.add.at(out, (np.arange(len(J)), J[:, c]), Wt[:, c])
        return np.round(out, 12)
    J18, W18, n18, i18 = gtr.transfer_weights(an18, F18, gj18, gw18, gn18, src18, dst18)
    want18 = np.array([[1, 0, 0], [0.5, 0.5, 0], [0.25, 0.375, 0.375], [0.25, 0.375, 0.375], [4 / 7, 0, 3 / 7],
                       [1, 0, 0]])
    check(f"[18] bary: weights as derived, names {n18}, folded {i18['folded']}, clipped {i18['clipped_max']:.4f}, "
          f"cut {i18['cut_max']:.4f}", np.abs(dense18(J18, W18) - want18).max() <= 1e-12 and n18 == dst18["names"]
          and i18["folded"] == ["extra", "tail"] and abs(i18["clipped_max"] - 0.75) <= 1e-12 and i18["cut_max"] == 0.0
          and list(J18[2, :3]) == [1, 2, 0] and np.allclose(W18.sum(1), 1.0), dense18(J18, W18))
    J18b, W18b, _n, i18b = gtr.transfer_weights(an18, F18, gj18, gw18, gn18, src18, dst18, top_k=2)
    check(f"[18] top_k 2: row 2 keeps Spine / Breast 0.5 / 0.5 (cut {i18b['cut_max']:.4f} = 0.25)",
          list(J18b[2]) == [1, 2] and np.abs(W18b[2] - 0.5).max() <= 1e-12 and abs(i18b["cut_max"] - 0.25) <= 1e-12,
          (J18b[2], W18b[2]))
    J18c, W18c, _n, i18c = gtr.transfer_weights(an18, F18, gj18[:2], gw18[:2], gn18, dst18, dst18,
                                                rows=np.array([0, 1]))
    check(f"[18] same skin on both bodies: the garment's own weights (changed {i18c['changed_max']})",
          i18c["changed_max"] == 0.0 and np.abs(dense18(J18c, W18c) - np.array([[1, 0, 0], [0, 1, 0]])).max() <= 1e-12,
          dense18(J18c, W18c))
    an18k = {"mode": np.array("kernel_smooth"), "tri": np.zeros(1, np.int64), "nbr": np.array([[0, 1, 2]]),
             "phi": np.array([[0.5, 0.75, -0.25]]), "wall_inner": np.array([-1])}
    J18k, W18k, _n, _i = gtr.transfer_weights(an18k, F18, gj18[1:2], gw18[1:2], gn18, src18, dst18,
                                              rows=np.array([0, 0]))
    F18m = np.array([[0, 1, 2], [1, 3, 2]], np.int64)
    src18m = {**src18, "joints": np.vstack([src18["joints"], [[0, 0, 0, 0]]]),
              "weights": np.vstack([src18["weights"], [[1.0, 0, 0, 0]]])}
    dst18m = {**dst18, "joints": np.vstack([dst18["joints"], [[0, 0, 0, 0]]]),
              "weights": np.vstack([dst18["weights"], [[0.0, 0, 0, 0]]])}
    an18m = {"mode": np.array("bary_push"), "tri": np.array([1]), "u": np.array([0.0]), "v": np.array([1.0]),
             "w": np.array([0.0]), "wall_inner": np.array([-1])}
    J18m, W18m, _n, i18m = gtr.transfer_weights(an18m, F18m, gj18[:1], gw18[:1], gn18, src18m, dst18m)
    check(f"[18] missing target vertex filled: {np.round(dense18(J18m, W18m)[0], 6).tolist()} = 10/13, 0, 3/13, "
          f"filled {i18m['dst_filled_verts']}", np.abs(dense18(J18m, W18m)[0] - np.array([10 / 13, 0, 3 / 13])).max()
          <= 1e-12 and i18m["dst_filled_verts"] == 1, (dense18(J18m, W18m), i18m))
    check(f"[18] kernel: Hips / Spine {np.round(dense18(J18k, W18k)[0, :2], 6).tolist()} = 0.375 / 0.8125 over 1.1875, "
          f"twice through rows", np.abs(dense18(J18k, W18k) - np.array([[0.375, 0.8125, 0]]) / 1.1875).max() <= 1e-12
          and len(J18k) == 2, dense18(J18k, W18k))
    print(f"\n     runtime {time.perf_counter() - T0:.1f} s")
finally:
    shutil.rmtree(_SCRATCH, ignore_errors=True)

print(f"\n{'ALL PASS' if not FAILS else f'{len(FAILS)} FAILED'}")
sys.exit(1 if FAILS else 0)
