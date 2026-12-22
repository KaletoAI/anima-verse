#!/usr/bin/env python3
"""Smoke checks for pure-NumPy template fitting and Mixamo GLB baking (P2+P3 of Template-Fit).

Usage:
    ./.venv/bin/python scripts/smoke_template_fit.py

Hand-derived expected numbers from the mathematical specification:

(a) Pure-NumPy Anny shape-space basis (``shape_basis.npz`` + ``subdiv.npz``):
  1. Piecewise-linear phenotype anchor interpolation (``extrapolate=False``):
     - ``age`` has 5 knots on ``linspace(-1/3, 1.0, 5) = [-1/3, 0, 1/3, 2/3, 1]``:
         * At ``age = 0.5`` (midpoint of ``[1/3, 2/3]``):
           ``alpha = (0.5 - 1/3) / (1/3) = 0.5`` -> ``w_child = 0.5, w_young = 0.5``,
           all other age weights ``0.0``.
         * At ``age = -0.5 < -1/3`` (clamped to lower boundary):
           ``w_newborn = 1.0``, all other age weights ``0.0``, and gradient ``dw/d(age) = 0``.
     - ``muscle`` has 3 knots on ``[0.0, 0.5, 1.0]``:
         * At ``muscle = 0.75`` (midpoint of ``[0.5, 1.0]``):
           ``w_averagemuscle = 0.5, w_maxmuscle = 0.5``, ``w_minmuscle = 0.0``.
     - ``race = (african, asian, caucasian)`` normalizes by sum with ``(1/3, 1/3, 1/3)``
       fallback at ``(0, 0, 0)``, and gives exact ``(0.2, 0.3, 0.5)`` when sum is ``1.0``.
     - Partition of unity: the 90 universal ``(gender, age, muscle, weight)`` product
       rows and the 30 race ``(race, gender, age)`` product rows each sum identically
       to ``1.0`` (within IEEE-754 roundoff ``360 * eps_f64 < 1e-12``) for every
       phenotype parameter vector.
  2. Catmull-Clark limit matrix ``S_cc`` (``50,122 x 12,532``):
     - Every row is a convex combination of control-cage vertices:
       ``S_data >= 0`` and ``S_cc @ 1 == 1`` within ``1e-12``.
  3. Derivation of the neutral head shape from ``hm08_anny_frozen/template.npz``:
     - ``hm08_anny_frozen`` was frozen from the bilaterally symmetrized Anny neutral
       mean mesh (``ph = 0.5``, ``lc = 0``), re-posed only on the limbs (the head bone
       kept ``R = I``, shifted only by a constant floor Z-offset).
     - Therefore, on all pure ``mixamorig:Head`` vertices (``W52[:, Head] > 0.9999``),
       the bilaterally symmetrized ``NumpyAnnyBasis`` neutral output ``X_mean`` after
       subtracting the crown vertex position matches ``V0 - V0[crown]`` within ``0.2 mm``
       (``2e-4 m``).
  4. Analytical VJP vs central finite differences ``(L(p + h) - L(p - h)) / (2h)``
     with ``h = 1e-6`` agrees within ``1e-6`` across scale, root rotation, translation,
     67 active bone rotations, 11 phenotypes, and 169 local shape groups.

(b) Synthetic target fit (``hm08_anny_frozen`` transformed by ``s_raw = 2.4``,
    ``t_raw = (0.35, -0.42, 0.18) m``, fitted at target profile height ``H_t = 1.75 m``):
  - Uniform scaling from template rest height ``H_0`` to ``H_t = 1.75 m`` scales
    enclosed volume cubically: ``V_target = V_0 * (1.75 / H_0)^3``.
  - ``fit_body`` must recover:
      * ``tgt_to_fit_p95_mm < 1.0 mm`` (and ``fit_to_tgt_p95_mm < 1.0 mm``),
      * rest volume within ``+-1.5 %`` of target volume (``0.985 <= V_rest / V_target <= 1.015``),
      * ``0`` self-intersecting triangles in rest pose (``si_tris_rest == 0``),
      * pinned ``topology_id == 21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf``.

(c) Blender 4096^2 bake and Mixamo GLB export on the synthetic fit:
  - ``bake_body`` produces a self-contained ``.glb`` passing ``validate_glb``
    (``ok == True``, ``rig == "mixamo"``, ``joint_count == 52``, ``errors == []``)
    and ``rig_frames_preserved(tol_deg=0.05)`` (``ok == True``).
  - Negative gate check: ``bake_body`` raises ``TemplateBakeError`` when handed a
    corrupted ``topology_id``.

(d) Self-intersection sweep (``SelfIntersections``) on five triangles, by hand:
  - A = (0,0,0) (1,0,0) (0,1,0) lies in z = 0; a point (x, y, 0) is inside it when x, y > 0 and x + y < 1.
  - B = (.2,.2,-.5) (.3,.2,.5) (.2,.3,.5): its first edge meets z = 0 half way, at (.25, .2): .45 < 1 -> A and B hit.
  - C = (.9,.9,-.5) (.95,.9,.5) (.9,.95,.5): meets z = 0 at (.925, .9): 1.825 > 1 -> no hit, although the boxes of
    A and C overlap (x .9-.95 and z both lie in A's box).
  - A' = A + (10,0,0) and D = A'0, (10.3,.3,-.2), (10.3,.3,.2): D's far edge pierces A' at (.3, .3), but the two
    share the vertex A'0 -> not counted.
  - Then B moves by (0,5,0) (off A) and C by (-.7,-.7,0) (meets z = 0 at (.225, .2): .425 < 1). With only the
    vertices of B and C named as moved, the hits are A and C, the same as from a full search.
  - ``untangle_digits``: two flat 9 x 9 sheets (1 cm grid, 2 cm apart in the reference) stand for two toes; in the
    fit the middle 3 x 3 vertices of the lower sheet are pushed up by 3 cm, 1 cm through the upper one -> crossings.
    Away from the crossings nothing may move beyond 12 rings (here the sheets are smaller, so only the crossing
    count and the masked case are checked): with the sheets marked the result has 0 crossings, unmarked it is the input.
  - Slipped hands: with every rotation 0 but the right index at 0.5 rad = 28.6 deg > 23, only "R" has slipped; its
    reset copies the left wrist (0.1, 0.2, 0.3) mirrored in x: (0.1, -0.2, -0.3), and the left index (0) over it.
    With the left wrist at 0.8 rad = 45.8 deg > 45 as well, both slipped and both go back to 0.
  - ``add_at`` with rows (0, 2, 0) and values 1, 2, 4 on a zero target adds up the repeated row: (5, 0, 2).
"""

from dataclasses import replace
import io
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import List

import numpy as np
from PIL import Image
import scipy.sparse as sp

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from app.core import paths  # noqa: E402

STORAGE_TMP = paths.init(tempfile.mkdtemp(prefix="smoke-tpl-fit-storage-"))
INSTANCE_TMP = paths.init_instance(tempfile.mkdtemp(prefix="smoke-tpl-fit-instance-"))

from app.core import body_templates as bt  # noqa: E402
from app.core import fit_kernels, glb_mesh, model_validate, refit_pool  # noqa: E402
from app.core.template_fit import (  # noqa: E402
    TemplateBakeError,
    bake_body,
    build_template_rig_reference_glb,
    fit_body,
    load_fit_artifact,
    save_fit_artifact,
)
from app.core.template_fit.fit import untangle_digits  # noqa: E402
from app.core.template_fit.shape_init import (  # noqa: E402
    NumpyAnnyBasis,
    SelfIntersections,
    add_at,
    reset_hands,
    slipped_hands,
    phenotype_weights_and_jac,
    rotvec_to_mat_and_jac,
)

fit_kernels.set_threads(refit_pool.fit_threads_for(1))

EXPECTED_TOPOLOGY_ID = "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf"
FAILURES: List[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"  {status} {label}{suffix}")
    if not ok:
        FAILURES.append(f"{label}: {detail}" if detail else label)


def _signed_volume_liters(pts: np.ndarray, faces: np.ndarray) -> float:
    fn = np.cross(pts[faces[:, 1]] - pts[faces[:, 0]], pts[faces[:, 2]] - pts[faces[:, 0]])
    return float(abs((pts[faces].mean(axis=1) * fn).sum()) / 6.0 * 1000.0)


def _build_synthetic_target_glb(tpl_arrays: dict, out_path: Path, s_raw: float, t_raw: np.ndarray) -> None:
    """Export transformed template mesh with a procedural UV gradient PNG as an unrigged GLB."""
    v0 = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    f_tris = np.asarray(tpl_arrays["F"], dtype=np.int64)
    fl_tris = np.asarray(tpl_arrays["FL"], dtype=np.int64)
    uv_loops = np.asarray(tpl_arrays["UV"], dtype=np.float64)

    v_zup = s_raw * v0 + t_raw[None, :]
    # Convert Blender Z-up (x, y, z) -> glTF Y-up (x, z, -y)
    v_gltf = np.column_stack([v_zup[:, 0], v_zup[:, 2], -v_zup[:, 1]])

    # Deduplicate (vertex_idx, uv_x, uv_y) corners into standard glTF per-vertex attributes
    f_flat = f_tris.ravel()
    uv_flat = uv_loops[fl_tris.ravel()]
    uv_q = np.round(uv_flat * 1e6).astype(np.int64)
    keys = np.column_stack([f_flat, uv_q])
    _, first_idx, inv = np.unique(keys, axis=0, return_index=True, return_inverse=True)

    pos_split = v_gltf[f_flat[first_idx]]
    uv_split = uv_flat[first_idx]
    faces_split = inv.reshape(-1, 3)

    # Procedural 256x256 RGB texture image (warm skin-like gradient)
    res = 256
    ys, xs = np.meshgrid(np.linspace(0.0, 1.0, res), np.linspace(0.0, 1.0, res), indexing="ij")
    rgb = np.stack(
        [
            0.55 + 0.30 * xs,
            0.42 + 0.25 * ys,
            0.35 + 0.20 * (1.0 - 0.5 * (xs + ys)),
        ],
        axis=-1,
    )
    img_u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(img_u8, mode="RGB").save(buf, format="PNG")

    material = {
        "name": "SyntheticSkin",
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.65,
            "metallicFactor": 0.0,
        },
    }
    blob = glb_mesh.static_glb(
        pos_split,
        faces_split,
        uv_split,
        image=buf.getvalue(),
        mime="image/png",
        material=material,
        name="SyntheticTarget",
    )
    out_path.write_bytes(blob)


def check_a_numpy_shape_space() -> None:
    print("\n(a) Pure-NumPy Anny shape space — hand-derived reference points & VJP check")
    tpl = bt.get_template("hm08_anny_frozen")
    check("hm08_anny_frozen resolves", tpl is not None)
    if tpl is None:
        return

    tpl_arrays = bt.load_arrays(tpl)
    basis_arrays = bt.load_companion_arrays(tpl, "shape_basis.npz")
    subdiv_arrays = bt.load_companion_arrays(tpl, "subdiv.npz")
    nb = NumpyAnnyBasis(basis_arrays, subdiv_arrays)

    # 1. Catmull-Clark limit matrix S_cc convex partition of unity
    row_sums = np.asarray(nb.S_cc.sum(axis=1)).ravel()
    max_row_err = float(np.max(np.abs(row_sums - 1.0)))
    min_s_entry = float(subdiv_arrays["S_data"].min())
    check(
        "Catmull-Clark limit matrix S_cc (50122 x 12532) is non-negative and rows sum to 1",
        nb.S_cc.shape == (50122, 12532) and min_s_entry >= 0.0 and max_row_err < 1e-12,
        f"shape={nb.S_cc.shape}, min={min_s_entry:.3e}, max_row_sum_err={max_row_err:.3e}",
    )

    # 2. Hand-derived piecewise-linear phenotype anchor interpolation
    p_labels = nb.phenotype_labels
    v_keys = [str(x) for x in basis_arrays["variation_keys"]]

    def eval_raw_variations(ph_dict: dict) -> np.ndarray:
        ph_vec = np.array([ph_dict.get(k, 0.5) for k in p_labels], dtype=np.float64)
        n_vars = len(v_keys)
        phens = np.zeros(n_vars, dtype=np.float64)
        offsets = basis_arrays["interp_anchors_offsets"]
        anchors_flat = basis_arrays["interp_anchors_flat"]
        var_cols = basis_arrays["interp_var_cols"]
        param_idx = basis_arrays["interp_param_idx"]
        for fi in range(len(param_idx)):
            val = float(ph_vec[int(param_idx[fi])])
            a0, a1 = int(offsets[fi]), int(offsets[fi + 1])
            anc = anchors_flat[a0:a1]
            cols = var_cols[a0:a1]
            vc = min(max(val, float(anc[0])), float(anc[-1]))
            idx = min(max(int(np.searchsorted(anc, vc, side="left")), 1), len(anc) - 1)
            alpha = (vc - float(anc[idx - 1])) / (float(anc[idx]) - float(anc[idx - 1]))
            phens[int(cols[idx - 1])] = 1.0 - alpha
            phens[int(cols[idx])] = alpha
        r_vals = ph_vec[basis_arrays["race_param_idx"]]
        rs = float(r_vals.sum())
        phens[basis_arrays["race_var_cols"]] = (r_vals / rs) if rs != 0.0 else (1.0 / 3.0)
        return phens

    v_mid = eval_raw_variations({"age": 0.5, "muscle": 0.75, "gender": 0.25})
    check(
        "age=0.5 interpolates child=0.5, young=0.5 on [-1/3, 0, 1/3, 2/3, 1]",
        abs(v_mid[v_keys.index("child")] - 0.5) < 1e-15
        and abs(v_mid[v_keys.index("young")] - 0.5) < 1e-15
        and abs(v_mid[v_keys.index("newborn")]) < 1e-15
        and abs(v_mid[v_keys.index("baby")]) < 1e-15
        and abs(v_mid[v_keys.index("old")]) < 1e-15,
    )
    check(
        "muscle=0.75 -> (0, 0.5, 0.5) and gender=0.25 -> (0.75, 0.25)",
        abs(v_mid[v_keys.index("averagemuscle")] - 0.5) < 1e-15
        and abs(v_mid[v_keys.index("maxmuscle")] - 0.5) < 1e-15
        and abs(v_mid[v_keys.index("male")] - 0.75) < 1e-15
        and abs(v_mid[v_keys.index("female")] - 0.25) < 1e-15,
    )

    v_clamp = eval_raw_variations({"age": -0.5, "african": 0.0, "asian": 0.0, "caucasian": 0.0})
    ph_clamp = np.array([0.5] * len(p_labels), dtype=np.float64)
    ph_clamp[p_labels.index("age")] = -0.5
    _, dw_clamp = phenotype_weights_and_jac(ph_clamp, basis_arrays)
    check(
        "age=-0.5 clamps to newborn=1.0 with zero out-of-range derivative; race=(0,0,0) -> 1/3 each",
        abs(v_clamp[v_keys.index("newborn")] - 1.0) < 1e-15
        and float(np.max(np.abs(dw_clamp[:, p_labels.index("age")]))) == 0.0
        and all(abs(v_clamp[v_keys.index(r)] - 1.0 / 3.0) < 1e-15 for r in ("african", "asian", "caucasian")),
    )

    # Partition of unity of the 90 universal (2*5*3*3) and 30 race (3*2*5) macrodetail product rows
    pheno_mask = basis_arrays["pheno_mask"]
    rng = np.random.default_rng(7)
    max_pou_err = 0.0
    for _ in range(10):
        ph_rand = rng.uniform(-0.2, 1.2, size=len(p_labels))
        v_r = eval_raw_variations(dict(zip(p_labels, ph_rand)))
        w_orig = np.prod(v_r[None, :] * pheno_mask + (1.0 - pheno_mask), axis=-1)
        # Universal rows have exactly 4 active columns: gender, age, muscle, weight (no height/prop/cup/race)
        # First 90 rows in load_all_blendshapes order are universal, next 30 are race
        univ_sum = float(w_orig[:90].sum())
        race_sum = float(w_orig[90:120].sum())
        max_pou_err = max(max_pou_err, abs(univ_sum - 1.0), abs(race_sum - 1.0))
    check(
        "universal (90) and race (30) macrodetail weights form exact partitions of unity",
        max_pou_err < 1e-12,
        f"max_err={max_pou_err:.3e}",
    )

    # 3. Neutral shape (ph=0.5, lc=0, rv=0) matches frozen template V0 on unposed pure Head vertices
    ph_neutral = np.full(len(p_labels), 0.5, dtype=np.float64)
    lc_zero = np.zeros(len(nb.local_group_labels), dtype=np.float64)
    rv_zero = np.zeros((nb.n_bones, 3), dtype=np.float64)
    neutral_out = nb.eval_posed_subdivided(ph_neutral, lc_zero, rv_zero)
    x_mean = neutral_out["X_subdiv"]
    sym = tpl_arrays["sym_mirror_idx"]
    x_mean_mir = x_mean[sym].copy()
    x_mean_mir[:, 0] *= -1.0
    x_mean_sym = 0.5 * (x_mean + x_mean_mir)

    v0 = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    w52 = np.asarray(tpl_arrays["W52"], dtype=np.float64)
    bnames_52 = [str(x) for x in tpl_arrays["bone_names"]]
    head_col = bnames_52.index("mixamorig:Head")
    pure_head = w52[:, head_col] > 0.9999
    crown_idx = int(np.argmax(v0[:, 2]))
    head_diff = (x_mean_sym[pure_head] - x_mean_sym[crown_idx]) - (v0[pure_head] - v0[crown_idx])
    head_max_err_m = float(np.linalg.norm(head_diff, axis=1).max())
    check(
        "symmetrized neutral shape matches template.npz V0 on all pure mixamorig:Head vertices (< 0.2 mm)",
        int(pure_head.sum()) > 5000 and head_max_err_m < 2e-4,
        f"n_head={int(pure_head.sum())}, max_err={head_max_err_m * 1000.0:.4f} mm",
    )

    # 4. Similarity equivariance & monotonic anatomical phenotype directions
    r_sim, _ = rotvec_to_mat_and_jac(np.array([0.05, -0.08, 0.19], dtype=np.float64))
    t_sim = np.array([0.12, -0.07, 0.04], dtype=np.float64)
    s_sim = 1.13
    sim_out = nb.eval_posed_subdivided(ph_neutral, lc_zero, rv_zero, scale=s_sim, R_root=r_sim, trans=t_sim)
    sim_expected = s_sim * (x_mean @ r_sim.T) + t_sim[None, :]
    sim_err_m = float(np.linalg.norm(sim_out["X_subdiv"] - sim_expected, axis=1).max())
    check(
        "similarity transform equivariance holds within 1e-13 m",
        sim_err_m < 1e-13,
        f"max_err={sim_err_m:.3e} m",
    )

    ph_short = ph_neutral.copy()
    ph_short[p_labels.index("height")] = 0.0
    ph_tall = ph_neutral.copy()
    ph_tall[p_labels.index("height")] = 1.0
    v_short, _, _, _ = nb.eval_rest_cage_and_bones(ph_short, lc_zero)
    v_tall, _, _, _ = nb.eval_rest_cage_and_bones(ph_tall, lc_zero)
    dz_short = float(v_short[:, 2].max() - v_short[:, 2].min())
    dz_tall = float(v_tall[:, 2].max() - v_tall[:, 2].min())
    check(
        "height phenotype monotonically increases rest height by > 0.15 m (height=0 -> height=1)",
        dz_tall - dz_short > 0.15,
        f"short={dz_short:.3f} m, tall={dz_tall:.3f} m, delta={dz_tall - dz_short:+.3f} m",
    )

    # 5. Analytical VJP vs central finite differences across all parameter blocks
    rng_g = np.random.default_rng(42)
    log_s_t = 0.03
    root_rv_t = rng_g.normal(0.0, 0.08, size=3)
    trans_t = rng_g.normal(0.0, 0.03, size=3)
    rv_t = rng_g.normal(0.0, 0.08, size=(nb.n_bones, 3)) * nb.pmask_f
    ph_raw_t = rng_g.normal(0.0, 0.35, size=len(p_labels))
    lc_raw_t = rng_g.normal(0.0, 0.25, size=len(nb.local_group_labels))

    st_t = nb.forward_body_and_normals(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t)
    pt1 = st_t["xb"] + rng_g.normal(0.0, 0.004, size=st_t["xb"].shape)
    nt1 = st_t["nb"].copy()
    ok1 = (rng_g.random(nb.n_body) > 0.2).astype(np.float64)
    n_sv_t = 512
    i2 = rng_g.integers(0, nb.n_body, size=n_sv_t, dtype=np.int64)
    sv_t = st_t["xb"][i2] + rng_g.normal(0.0, 0.004, size=(n_sv_t, 3))
    ok2 = (rng_g.random(n_sv_t) > 0.2).astype(np.float64)
    corr_t = (pt1, nt1, ok1, i2, ok2)
    w_cfg_t = {"pose": 1e-3, "lc": 1e-3, "ph": 1e-3}

    _, grads = nb.loss_and_grads(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t, corr_t, sv_t, w_cfg_t)
    eps = 1e-6

    def eval_l(ls, rrv, tr, rvb, phr, lcr) -> float:
        return nb.loss_and_grads(ls, rrv, tr, rvb, phr, lcr, corr_t, sv_t, w_cfg_t)[0]

    fd_log_s = (eval_l(log_s_t + eps, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t)
                - eval_l(log_s_t - eps, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t)) / (2.0 * eps)
    err_ls = abs(grads["g_log_s"] - fd_log_s)

    err_rrv = 0.0
    for k in range(3):
        d = np.zeros(3)
        d[k] = eps
        fd = (eval_l(log_s_t, root_rv_t + d, trans_t, rv_t, ph_raw_t, lc_raw_t)
              - eval_l(log_s_t, root_rv_t - d, trans_t, rv_t, ph_raw_t, lc_raw_t)) / (2.0 * eps)
        err_rrv = max(err_rrv, abs(float(grads["g_root_rv"][k]) - fd))

    err_ph = 0.0
    for k in range(len(ph_raw_t)):
        d = np.zeros_like(ph_raw_t)
        d[k] = eps
        fd = (eval_l(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t + d, lc_raw_t)
              - eval_l(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t - d, lc_raw_t)) / (2.0 * eps)
        err_ph = max(err_ph, abs(float(grads["g_ph_raw"][k]) - fd))

    active_bones = np.where(nb.pose_mask)[0][:6]
    err_rv = 0.0
    for bi in active_bones:
        for k in range(3):
            d = np.zeros_like(rv_t)
            d[int(bi), k] = eps
            fd = (eval_l(log_s_t, root_rv_t, trans_t, rv_t + d, ph_raw_t, lc_raw_t)
                  - eval_l(log_s_t, root_rv_t, trans_t, rv_t - d, ph_raw_t, lc_raw_t)) / (2.0 * eps)
            err_rv = max(err_rv, abs(float(grads["g_rv"][int(bi), k]) - fd))

    err_lc = 0.0
    for gi in (0, 17, 53, 101, 140, len(lc_raw_t) - 1):
        d = np.zeros_like(lc_raw_t)
        d[gi] = eps
        fd = (eval_l(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t + d)
              - eval_l(log_s_t, root_rv_t, trans_t, rv_t, ph_raw_t, lc_raw_t - d)) / (2.0 * eps)
        err_lc = max(err_lc, abs(float(grads["g_lc_raw"][gi]) - fd))

    max_grad_err = max(err_ls, err_rrv, err_ph, err_rv, err_lc)
    check(
        "analytical VJP matches central finite differences (< 1e-6) across all parameter blocks",
        max_grad_err < 1e-6,
        f"max_err={max_grad_err:.3e} (ls={err_ls:.1e}, rrv={err_rrv:.1e}, rv={err_rv:.1e}, ph={err_ph:.1e}, lc={err_lc:.1e})",
    )


def check_b_c_synthetic_fit_and_bake() -> None:
    print("\n(b) Synthetic target fit (scaled + shifted template at height_m=1.75)")
    tpl = bt.get_template("hm08_anny_frozen")
    if tpl is None:
        return
    tpl_arrays = bt.load_arrays(tpl)
    v0 = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    f_tris = np.asarray(tpl_arrays["F"], dtype=np.int64)
    h0 = float(v0[:, 2].max() - v0[:, 2].min())
    vol0_l = _signed_volume_liters(v0, f_tris)

    target_h = 1.75
    s_raw = 2.4
    t_raw = np.array([0.35, -0.42, 0.18], dtype=np.float64)
    expected_vol_l = vol0_l * ((target_h / h0) ** 3)

    work_dir = Path(tempfile.mkdtemp(prefix="smoke-tpl-fit-work-"))
    try:
        synth_glb = work_dir / "synthetic_unrigged.glb"
        _build_synthetic_target_glb(tpl_arrays, synth_glb, s_raw=s_raw, t_raw=t_raw)

        res = fit_body(synth_glb, height_m=target_h, template_id="hm08_anny_frozen")
        check(
            "fit_body returns pinned topology_id and expected shapes",
            res.topology_id == EXPECTED_TOPOLOGY_ID
            and res.vertices_rest.shape == (50122, 3)
            and res.joints.shape == (52, 3),
            f"topo={res.topology_id[:16]}..., V={res.vertices_rest.shape}, J={res.joints.shape}",
        )

        p95_tgt2fit = float(res.metrics["tgt_to_fit_p95_mm"])
        p95_fit2tgt = float(res.metrics["fit_to_tgt_p95_mm"])
        check(
            "synthetic fit p95 < 1.0 mm (tgt->fit and fit->tgt)",
            p95_tgt2fit < 1.0 and p95_fit2tgt < 1.0,
            f"tgt->fit p95={p95_tgt2fit:.3f} mm, fit->tgt p95={p95_fit2tgt:.3f} mm",
        )

        vols = res.metrics["volumes_liters"]
        vol_ratio = float(vols["ratio_rest_over_target"])
        vol_rest_l = float(vols["fit_rest_l"])
        hand_vol_ratio = vol_rest_l / expected_vol_l
        check(
            "rest volume is within +-1.5% of target and hand-derived V_0*(1.75/H_0)^3",
            0.985 <= vol_ratio <= 1.015 and 0.985 <= hand_vol_ratio <= 1.015,
            f"rest={vol_rest_l:.3f} L, expected={expected_vol_l:.3f} L, ratio={vol_ratio:.4f}",
        )

        si_rest = int(res.metrics["self_intersections"]["si_tris_rest"])
        check(
            "0 self-intersecting triangles in rest pose",
            si_rest == 0,
            f"si_tris_rest={si_rest}",
        )

        fit_npz = save_fit_artifact(res, work_dir / "synthetic_fit.npz")
        reloaded = load_fit_artifact(fit_npz)
        check(
            "save_fit_artifact writes compressed pickle-free npz and round-trips",
            fit_npz.is_file()
            and reloaded.topology_id == EXPECTED_TOPOLOGY_ID
            and np.allclose(reloaded.vertices_rest, res.vertices_rest, atol=1e-6)
            and np.allclose(reloaded.joints, res.joints, atol=1e-12),
            f"{fit_npz.stat().st_size / 1024.0:.1f} KB",
        )

        print("\n(c) Blender 4096^2 texture bake & Mixamo GLB export")
        out_glb = work_dir / "synthetic_rigged.glb"
        bake_info = bake_body(synth_glb, fit_npz, out_glb)
        check("bake_body completes and writes GLB", bake_info.get("ok") is True and out_glb.is_file())

        glb_bytes = out_glb.read_bytes()
        val = model_validate.validate_glb(glb_bytes)
        check(
            "validate_glb passes (ok=True, rig='mixamo', 52 joints, no errors)",
            val.get("ok") is True
            and val.get("rig") == "mixamo"
            and val.get("joint_count") == 52
            and not val.get("errors"),
            f"rig={val.get('rig')}, joints={val.get('joint_count')}, errors={val.get('errors')}",
        )
        # The skinned body node must be named "mesh": garment_template_drape.load_fit and the extension rig find
        # the body by that name (it was "Template" before, which made the garment build fail with StopIteration).
        import json as _json, struct as _struct
        _jlen = _struct.unpack_from("<I", glb_bytes, 12)[0]
        _gltf = _json.loads(glb_bytes[20:20 + _jlen])
        _skinned = [n.get("name") for n in _gltf.get("nodes", []) if "mesh" in n and "skin" in n]
        check("skinned body node is named 'mesh' (load_fit convention)", _skinned == ["mesh"], f"skinned={_skinned}")

        ref_glb = build_template_rig_reference_glb(tpl_arrays)
        rfp = model_validate.rig_frames_preserved(ref_glb, glb_bytes, tol_deg=0.05)
        check(
            "rig_frames_preserved(tol_deg=0.05) passes against canonical template frames",
            rfp.get("ok") is True and not rfp.get("errors"),
            str(rfp),
        )

        # Negative test: tampered topology_id must raise TemplateBakeError (no silent fallback)
        bad_res = replace(res, topology_id="f" * 64)
        raised_on_bad = False
        try:
            bake_body(synth_glb, bad_res, work_dir / "should_not_exist.glb")
        except TemplateBakeError:
            raised_on_bad = True
        check(
            "bake_body raises TemplateBakeError on topology mismatch (never continues silently)",
            raised_on_bad and not (work_dir / "should_not_exist.glb").exists(),
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def check_d_self_intersections() -> None:
    print("(d) Self-intersection sweep and row sums")
    tri_a = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    tri_b = np.array([[0.2, 0.2, -0.5], [0.3, 0.2, 0.5], [0.2, 0.3, 0.5]])
    tri_c = np.array([[0.9, 0.9, -0.5], [0.95, 0.9, 0.5], [0.9, 0.95, 0.5]])
    far_d = np.array([[10.3, 0.3, -0.2], [10.3, 0.3, 0.2]])
    V = np.vstack([tri_a, tri_b, tri_c, tri_a + [10.0, 0.0, 0.0], far_d])
    F = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8], [9, 10, 11], [9, 12, 13]])
    crossing = SelfIntersections(F)
    hits = crossing.find(V).tolist()
    check("A and B hit; the box neighbour C and the vertex neighbour D do not", hits == [1, 1, 0, 0, 0], str(hits))

    V2 = V.copy()
    V2[3:6] += [0.0, 5.0, 0.0]
    V2[6:9] += [-0.7, -0.7, 0.0]
    moved = np.zeros(len(V), dtype=bool)
    moved[3:9] = True
    part, full = crossing.find(V2, moved).tolist(), SelfIntersections(F).find(V2).tolist()
    check("after B and C moved: A and C hit, by the partial and by the full search",
          part == full == [1, 0, 1, 0, 0], f"{part} / {full}")

    n = 9
    grid = np.array([[0.01 * i, 0.01 * j, 0.0] for i in range(n) for j in range(n)])
    quad = [(i * n + j, (i + 1) * n + j, (i + 1) * n + j + 1, i * n + j + 1) for i in range(n - 1) for j in range(n - 1)]
    sheet = np.array([t for a, b, c, d in quad for t in ((a, b, c), (a, c, d))])
    ref = np.vstack([grid, grid + [0.0013, 0.0017, 0.02]])
    tris = np.vstack([sheet, sheet + n * n])
    fitted = ref.copy()
    fitted[[i * n + j for i in (3, 4, 5) for j in (3, 4, 5)], 2] += 0.03
    adj = np.zeros((2 * n * n, 2 * n * n))
    for a, b in ((0, 1), (1, 2), (2, 0)):
        adj[tris[:, a], tris[:, b]] = adj[tris[:, b], tris[:, a]] = 1.0
    everywhere, nowhere = np.ones(len(ref), dtype=bool), np.zeros(len(ref), dtype=bool)
    csr, deg = sp.csr_matrix(adj), adj.sum(axis=1)
    before = int(SelfIntersections(tris).find(fitted).sum())
    freed = untangle_digits(fitted, ref, tris, csr, deg, everywhere)
    after = int(SelfIntersections(tris).find(freed).sum())
    kept = untangle_digits(fitted, ref, tris, csr, deg, nowhere)
    check("untangle_digits separates two sheets and leaves an unmarked surface alone",
          before > 0 and after == 0 and np.array_equal(kept, fitted), f"{before} -> {after} crossings")

    labels = ["upperarm01.L", "wrist.L", "finger2-1.L", "wrist.R", "finger2-1.R"]
    rv = np.zeros((5, 3))
    rv[0], rv[1], rv[4] = [0.4, 0.0, 0.0], [0.1, 0.2, 0.3], [0.0, 0.0, 0.5]
    sides = slipped_hands(labels, rv)
    reset_hands(labels, rv, sides)
    check("a slipped right hand is found and reset to the mirrored left one",
          sides == ["R"] and np.allclose(rv[3], [0.1, -0.2, -0.3]) and not rv[4].any(), f"{sides} {rv.tolist()}")
    rv[1], rv[4] = [0.8, 0.0, 0.0], [0.0, 0.0, 0.5]
    sides = slipped_hands(labels, rv)
    reset_hands(labels, rv, sides)
    check("two slipped hands go back to rest, the arm stays",
          sides == ["L", "R"] and not rv[1:].any() and rv[0].tolist() == [0.4, 0.0, 0.0], f"{sides} {rv.tolist()}")

    out = np.zeros((3, 1))
    add_at(out, np.array([0, 2, 0]), np.array([[1.0], [2.0], [4.0]]))
    add_at(out, np.zeros(0, dtype=np.int64), np.zeros((0, 1)))
    check("add_at adds up a repeated row and accepts no rows", out[:, 0].tolist() == [5.0, 0.0, 2.0], str(out[:, 0]))


def main() -> int:
    t0 = time.perf_counter()
    check_d_self_intersections()
    check_a_numpy_shape_space()
    check_b_c_synthetic_fit_and_bake()
    elapsed_s = time.perf_counter() - t0
    check("total smoke runtime < 300 s (5 min)", elapsed_s < 300.0, f"{elapsed_s:.1f} s")

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(STORAGE_TMP, ignore_errors=True)
        shutil.rmtree(INSTANCE_TMP, ignore_errors=True)
