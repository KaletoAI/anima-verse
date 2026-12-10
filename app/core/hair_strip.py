"""Strip invented hair from a freshly generated bald base-body mesh before face cleanup.

Image-to-mesh backends occasionally invent hair on a bald humanoid base body: either
braids/pigtails hanging from the ears down to the shoulders/chest, or a complete hair
helmet covering the cranium.

Pipeline (ported from the verified four-stage prototype):
1. ``detect(V, F, views)`` registers each available bald base-body view silhouette
   (``front``, ``back``, ``left``, ``right``) to the orthographic projection of the
   body below the shoulders (``zr < BODY_FIT_ZR``), measures each vertex's outside
   depth via a Euclidean distance transform on a tolerant silhouette, ignores side
   views above ``HEAD_ZR`` (where facial profile drift would cause false positives),
   and extracts connected outside components (``depth > CAND_MM``) that reach the
   head zone (``zr > HEAD_ZR``) with more than ``SEED_MIN_VERTS`` deep seed vertices
   (``depth > SEED_MM``).
2. ``plan(V, F, detection)`` fits a robust axis-aligned ellipsoid to the non-hair head
   and crown vertices (8-iteration IRLS), projects protruding lateral hair roots
   (``|x - cx| > ROOT_SIDE * rx``, ``dall > ROOT_OUT_MM``) radially onto the fitted
   cranium, and marks hanging braids (``zr <= BRAID_ZR`` and not root) for deletion.
3. ``helmet(pl)`` checks whether ``plan()``'s fitted cranium ellipsoid ballooned into a
   hair volume (any semi-axis above ``HELMET_MAX_RADIUS_MM = 120.0`` on the 1.70 m
   reference scale). The caller triggers a single mesh re-roll on ``helmet``.
4. ``strip(glb, views)`` runs the Blender ``hair_strip`` script in ``dump`` mode to
   obtain welded ``(V, F)``, runs ``detect`` (``"none"`` when no hair is found), runs
   ``plan`` and ``helmet`` (``"helmet"`` when the fitted head ellipsoid exceeds skull
   bounds), and otherwise runs ``hair_strip`` in ``apply`` mode to diffuse root
   displacements over ``FALLOFF_RINGS`` rings, delete braids grown by ``GROW_RINGS``
   rings, close and bi-Laplacian-fair the resulting holes, transfer UVs from an
   untouched copy, and re-export the GLB.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from app.core.timeutils import utc_now_iso

VERSION = 1
REFERENCE_HEIGHT_MM = 1700.0

# Detection thresholds (millimetres on a 1.70 m reference figure, scaled by mesh height).
CAND_MM = 6.0              # candidate vertex depth outside the dilated view silhouette
SEED_MM = 25.0             # deep seed vertex depth outside the dilated view silhouette
SEED_MIN_VERTS = 30        # strictly more than this many seed vertices keep a head-reaching component
HEAD_ZR = 0.86             # relative height of the head zone; side views are ignored above this
BODY_FIT_ZR = 0.84         # relative height below which view registration fits the torso/limbs

# Cranium fit, root projection, and braid deletion thresholds.
BRAID_ZR = 0.90            # hair at or below this relative height (unless root) is deleted as braid
ROOT_ZR_LOW_OFFSET = 0.06  # lower margin below BRAID_ZR where lateral ear roots are pulled in
ROOT_ZR_HIGH = 0.985       # upper relative height bound for lateral root projection
ROOT_OUT_MM = 3.0          # minimum protrusion outside the fitted head ellipsoid for a root vertex
ROOT_SIDE = 0.45           # |x - cx| > ROOT_SIDE * rx selects lateral roots over the ears

# Blender topology edit parameters.
GROW_RINGS = 4             # edge rings added around the deleted braid mask before hole filling
FALLOFF_RINGS = 6          # edge rings over which root displacement diffuses onto the skull

# Crown band and hair helmet rule (on the 1.70 m reference scale).
CROWN_ZR = 0.95                # crown band (top 5 % of figure height)
#: Blender run budgets (seconds): the dump only welds; the apply runs the diffusion, fill and fairing loops in
#: Blender's Python (a real 100k-vertex body with braids took about 3.5 minutes on the CPU).
DUMP_TIMEOUT_S = 300
APPLY_TIMEOUT_S = 900
HELMET_MAX_RADIUS_MM = 120.0   # any fitted head semi-axis above this indicates a hair helmet

_VIEW_ORDER = ("front", "back", "left", "right")
_VIEW_AXES: Dict[str, Tuple[int, int]] = {
    "front": (0, 1),
    "back": (0, -1),
    "left": (1, 1),
    "right": (1, -1),
}
_BG_COLOR_THRESHOLD = 20.0


def _mask_of(path: Path) -> np.ndarray:
    """Binary foreground silhouette of a bald view PNG.

    Uses the RGBA alpha matte when present; falls back to thresholding RGB distance
    against the median colour of the four image corners when the image is opaque.
    Cleans single-pixel noise, keeps the largest connected component, and fills holes.
    """
    with Image.open(path) as im:
        rgba = np.asarray(im.convert("RGBA"))
    alpha = rgba[:, :, 3]
    has_alpha = bool((alpha <= 127).mean() >= 0.01 and (alpha > 127).any())
    if has_alpha:
        mask = alpha > 127
    else:
        rgb = rgba[:, :, :3].astype(np.float64)
        h, w = rgb.shape[:2]
        patch = max(4, min(h, w) // 32)
        corners = np.concatenate([
            rgb[:patch, :patch].reshape(-1, 3),
            rgb[:patch, w - patch:].reshape(-1, 3),
            rgb[h - patch:, :patch].reshape(-1, 3),
            rgb[h - patch:, w - patch:].reshape(-1, 3),
        ], axis=0)
        bg = np.median(corners, axis=0)
        mask = np.linalg.norm(rgb - bg[None, None, :], axis=2) > _BG_COLOR_THRESHOLD

    mask = ndimage.binary_opening(mask, iterations=1)
    lab, k = ndimage.label(mask)
    if k > 1:
        sizes = ndimage.sum(mask, lab, range(1, k + 1))
        mask = lab == (1 + int(np.argmax(sizes)))
    return ndimage.binary_fill_holes(mask)


def detect(V: np.ndarray, F: np.ndarray, views: Dict[str, Path]) -> Dict[str, Any]:
    """Detect invented hair vertices by comparing ``(V, F)`` against bald view silhouettes.

    Pure function (numpy/scipy/PIL). ``V`` is ``(N, 3)`` in Z-up space (as dumped by
    the Blender ``dump`` mode), ``F`` is ``(M, 3)`` triangle indices, and ``views``
    maps view names among ``front``, ``back``, ``left``, ``right`` to PNG paths.
    """
    V = np.asarray(V, dtype=np.float64)
    F = np.asarray(F, dtype=np.int64)
    if V.ndim != 2 or V.shape[1] != 3 or len(V) == 0:
        raise ValueError("V must be a non-empty (N, 3) vertex array")
    if F.ndim != 2 or F.shape[1] != 3:
        raise ValueError("F must be an (M, 3) triangle index array")

    ordered_views = [(v, Path(views[v])) for v in _VIEW_ORDER if views.get(v) is not None]
    if not ordered_views:
        raise ValueError("No valid view images supplied for hair detection")

    z = V[:, 2]
    zmin, zmax = float(z.min()), float(z.max())
    Hm = zmax - zmin
    if Hm <= 1e-9:
        raise ValueError("Mesh has zero vertical height")
    mm = Hm / REFERENCE_HEIGHT_MM
    zr = (z - zmin) / Hm
    low = z < zmin + BODY_FIT_ZR * Hm
    if not low.any():
        low = np.ones(len(V), dtype=bool)

    params_by_view: Dict[str, Dict[str, Any]] = {}
    iou_by_view: Dict[str, float] = {}
    report_by_view: Dict[str, Dict[str, Any]] = {}
    outside_raw = np.zeros(len(V), dtype=bool)
    depth_any = np.zeros(len(V), dtype=np.float64)

    for view, path in ordered_views:
        img = _mask_of(path)
        H, W = img.shape
        rows = np.where(img.any(axis=1))[0]
        if len(rows) == 0:
            raise ValueError(f"View silhouette {view!r} is empty")
        top, bot = int(rows[0]), int(rows[-1])
        if bot <= top:
            raise ValueError(f"View silhouette {view!r} has degenerate height")

        axis, sign = _VIEW_AXES[view]
        best = None
        best_params: Dict[str, Any] = {}

        row_counts = np.count_nonzero(img, axis=1)
        img_below = np.zeros(H + 1, dtype=np.int64)
        img_below[:H] = np.cumsum(row_counts[::-1])[::-1]

        mid_start = int(top + 0.45 * (bot - top))
        mid_cols = np.nonzero(img[mid_start:bot])[1]
        if len(mid_cols) == 0:
            mid_cols = np.nonzero(img)[1]
        cx_img = float(mid_cols.mean())
        s0 = (bot - top) / Hm
        z_low = z[low] - zmin

        for flip in (sign, -sign):
            u = V[:, axis] * flip
            u_low_mean = float(u[low].mean())
            u_low = u[low] - u_low_mean

            def score(p: Tuple[float, float, float, float]) -> float:
                s, ax, dx, dy = p
                py_l = np.round(bot + dy - z_low * s).astype(int)
                px_l = np.round(cx_img + dx + u_low * (s * ax)).astype(int)
                ok_l = (px_l >= 0) & (px_l < W) & (py_l >= 0) & (py_l < H)
                if not ok_l.any():
                    return 0.0
                px_ok = px_l[ok_l]
                py_ok = py_l[ok_l]
                r0 = max(int(py_ok.min()) - 6, 0)
                r1 = min(int(py_ok.max()) + 7, H)
                c0 = max(int(px_ok.min()) - 6, 0)
                c1 = min(int(px_ok.max()) + 7, W)
                sub = np.zeros((r1 - r0, c1 - c0), dtype=bool)
                sub[py_ok - r0, px_ok - c0] = True
                sub = ndimage.binary_closing(ndimage.binary_dilation(sub, iterations=2), iterations=2)
                sub = ndimage.binary_fill_holes(sub)
                cut = min(max(int(round(bot + dy - BODY_FIT_ZR * Hm * s)), 0), H)
                split = min(max(cut - r0, 0), r1 - r0)
                m_total = int(np.count_nonzero(sub))
                inter = int(np.count_nonzero(sub[split:] & img[r0 + split:r1, c0:c1]))
                union = m_total + int(img_below[cut]) - inter
                return inter / max(union, 1)

            cand_fit = None
            for sc in np.linspace(0.85, 1.15, 13):
                for ax in (0.9, 1.0, 1.1):
                    for dx in np.linspace(-0.06, 0.06, 13) * W:
                        p = (float(s0 * sc), float(ax), float(dx), 0.0)
                        v = score(p)
                        if cand_fit is None or v > cand_fit[0]:
                            cand_fit = (v, p)
            assert cand_fit is not None
            v, p = cand_fit
            steps = np.array([s0 * 0.01, 0.01, 2.0, 2.0], dtype=np.float64)
            for _ in range(4):
                improved = True
                while improved:
                    improved = False
                    for i in range(4):
                        for sgn in (1.0, -1.0):
                            q = np.array(p, dtype=np.float64)
                            q[i] += sgn * steps[i]
                            qt = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
                            vq = score(qt)
                            if vq > v:
                                v, p, improved = vq, qt, True
                steps = steps / 2.0

            if best is None or v > best[0]:
                s, ax, dx, dy = p
                py_all = np.round(bot + dy - (z - zmin) * s).astype(int)
                px_all = np.round(cx_img + dx + (u - u_low_mean) * (s * ax)).astype(int)
                best = (v, flip, s, px_all, py_all)
                best_params = {
                    "flip": int(flip),
                    "s": float(s),
                    "ax": float(ax),
                    "dx": float(dx),
                    "dy": float(dy),
                    "cx_img": float(cx_img),
                    "umean": float(u_low_mean),
                    "bot": int(bot),
                    "axis": int(axis),
                }

        assert best is not None
        iou, flip, s, px, py = best
        tol = max(2, int(round(0.008 * (bot - top))))
        inside = ndimage.binary_dilation(img, iterations=tol)
        dist_out = ndimage.distance_transform_edt(~inside)
        ok = (px >= 0) & (px < W) & (py >= 0) & (py < H)
        d = np.where(ok, dist_out[np.clip(py, 0, H - 1), np.clip(px, 0, W - 1)], 99.0) / max(s, 1e-9)
        if view in ("left", "right"):
            # Side views are not trusted on the head because of facial profile drift.
            d = np.where(zr > HEAD_ZR, 0.0, d)
        out_v = d > 0.0
        outside_raw |= out_v
        depth_any = np.maximum(depth_any, d)
        iou_val = round(float(iou), 4)
        params_by_view[view] = best_params
        iou_by_view[view] = iou_val
        report_by_view[view] = {
            "iou_body": iou_val,
            "flip": int(flip),
            "px_per_unit": round(float(s), 1),
            "outside_verts": int(out_v.sum()),
        }

    cand = depth_any > (CAND_MM * mm)
    seed = depth_any > (SEED_MM * mm)
    if len(F) > 0 and cand.any():
        edges = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=0)
        edges = edges[cand[edges[:, 0]] & cand[edges[:, 1]]]
        adj = coo_matrix((np.ones(len(edges), dtype=np.float64), (edges[:, 0], edges[:, 1])),
                         shape=(len(V), len(V)))
        ncomp, lab = connected_components(adj, directed=False)
        reaches_head = np.bincount(lab[cand & (zr > HEAD_ZR)], minlength=ncomp) > 0
        seed_counts = np.bincount(lab[cand & seed], minlength=ncomp)
        keep_comp = reaches_head & (seed_counts > SEED_MIN_VERTS)
        hair = cand & keep_comp[lab]
    else:
        hair = np.zeros(len(V), dtype=bool)

    return {
        "hair": hair,
        "candidate": cand,
        "seed": seed,
        "outside": cand,
        "outside_raw": outside_raw,
        "depth": depth_any,
        "depth_mm": depth_any / mm,
        "zr": zr,
        "zmin": zmin,
        "zmax": zmax,
        "Hm": Hm,
        "mm": mm,
        "params": params_by_view,
        "iou": iou_by_view,
        "views": report_by_view,
        "hair_verts": int(hair.sum()),
        "hair_zmin_rel": float(zr[hair].min()) if hair.any() else None,
    }


def _crown_hair_share(V: np.ndarray, detection: Dict[str, Any]) -> float:
    """Informational fraction of crown vertices (``zr > CROWN_ZR``) marked as hair."""
    V = np.asarray(V, dtype=np.float64)
    z = V[:, 2]
    zmin = float(detection.get("zmin", z.min()))
    Hm = float(detection.get("Hm", z.max() - zmin))
    if Hm <= 1e-9:
        return 0.0
    zr = (z - zmin) / Hm
    crown = zr > CROWN_ZR
    if not crown.any():
        return 0.0
    hair = np.asarray(detection["hair"], dtype=bool)
    return float(hair[crown].mean())


def helmet(pl: Dict[str, Any]) -> bool:
    """Return True when ``plan()``'s fitted head ellipsoid balloons to a hair-helmet volume.

    Image silhouettes alone cannot distinguish a bare skull crown from a hair helmet:
    when the bald view silhouettes register slightly small at the head, even a smooth
    bald skull with lateral braids/pigtails can reach ``crown_hair_share`` = 0.69.
    Instead, the decision comes from the mesh's own head ellipsoid fitted in ``plan()``:
    - Measured on a real braid-on-bald-skull mesh: ellipsoid semi-axes ``87 / 106 / 99 mm``
      (a normal human skull, head length ~200 mm -> max semi-axis ~100 mm; not a helmet).
    - Measured on a real hair-helmet mesh: ellipsoid semi-axes ``110 / 158 / 102 mm``
      (the dome itself is hair volume, so the ellipsoid fit balloons far beyond skull size).

    ``HELMET_MAX_RADIUS_MM = 120.0`` (on the 1.70 m reference scale) leaves a 20 %
    margin above a ~100 mm human skull semi-axis while catching the 158 mm helmet.
    """
    ell = pl.get("ellipsoid")
    if isinstance(ell, dict) and ell.get("rad") and ell.get("Hm"):
        mm = float(ell["Hm"]) / REFERENCE_HEIGHT_MM
        if mm > 1e-12:
            return any(float(r) / mm > HELMET_MAX_RADIUS_MM for r in ell["rad"])
    rad_mm = pl.get("ellipsoid_mm") or ()
    return any(float(r) > HELMET_MAX_RADIUS_MM for r in rad_mm)


def _solve_axis_ellipsoid(pts: np.ndarray) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
    """Algebraic least-squares fit ``a x^2 + b y^2 + c z^2 + d x + e y + f z = 1``."""
    M = np.c_[pts ** 2, pts]
    p, *_ = np.linalg.lstsq(M, np.ones(len(pts), dtype=np.float64), rcond=None)
    a, b, c, d, e, f = (float(x) for x in p)
    if abs(a) <= 1e-15 or abs(b) <= 1e-15 or abs(c) <= 1e-15:
        return None, None
    cen = -np.array([d / (2.0 * a), e / (2.0 * b), f / (2.0 * c)], dtype=np.float64)
    g = 1.0 + (d * d) / (4.0 * a) + (e * e) / (4.0 * b) + (f * f) / (4.0 * c)
    ratios = g / np.array([a, b, c], dtype=np.float64)
    if not np.all(np.isfinite(ratios)) or not np.all(ratios > 1e-12):
        return None, None
    return cen, np.sqrt(ratios)


def _fit_ellipsoid(pts: np.ndarray, mm: float) -> Tuple[np.ndarray, np.ndarray]:
    """Fit an axis-aligned ellipsoid to ``pts``, with centred fallback if the origin lies on the shell."""
    cen, rad = _solve_axis_ellipsoid(pts)
    if cen is not None and rad is not None:
        return cen, rad
    mu = pts.mean(axis=0)
    cen_c, rad_c = _solve_axis_ellipsoid(pts - mu)
    if cen_c is not None and rad_c is not None:
        return cen_c + mu, rad_c
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    return 0.5 * (lo + hi), np.maximum(0.5 * (hi - lo), mm)


def _ellipsoid_dist(Y: np.ndarray, cen: np.ndarray, rad: np.ndarray) -> np.ndarray:
    """Approximate signed radial distance from an axis-aligned ellipsoid (outside > 0)."""
    diff = Y - cen
    q = diff / rad
    r = np.linalg.norm(q, axis=1)
    return (r - 1.0) * np.linalg.norm(diff, axis=1) / np.maximum(r, 1e-9)


def plan(V: np.ndarray, F: np.ndarray, detection: Dict[str, Any]) -> Dict[str, Any]:
    """Plan root projection onto the fitted head ellipsoid and hanging-braid deletion."""
    _ = F  # signature symmetry with detect(); plan operates on vertex positions and masks
    V = np.asarray(V, dtype=np.float64)
    hair = np.asarray(detection["hair"], dtype=bool)
    zmin = float(detection.get("zmin", V[:, 2].min()))
    zmax = float(detection.get("zmax", V[:, 2].max()))
    Hm = zmax - zmin
    if Hm <= 1e-9:
        raise ValueError("Mesh has zero vertical height")
    mm = Hm / REFERENCE_HEIGHT_MM
    zr = (V[:, 2] - zmin) / Hm

    head = ((zr > HEAD_ZR) & ~hair) | (zr > CROWN_ZR)
    X = V[head]
    if len(X) < 12:
        raise ValueError(f"Too few non-hair head vertices for cranium fit ({len(X)})")

    keep = np.ones(len(X), dtype=bool)
    for _ in range(8):
        cen, rad = _fit_ellipsoid(X[keep], mm)
        dd = _ellipsoid_dist(X, cen, rad)
        thresh = max(2.0 * mm, 2.5 * float(np.median(np.abs(dd[keep]))))
        nxt = np.abs(dd) < thresh
        if int(nxt.sum()) < 12:
            break
        keep = nxt
    cen, rad = _fit_ellipsoid(X[keep], mm)

    dall = _ellipsoid_dist(V, cen, rad) / mm
    side = np.abs(V[:, 0] - cen[0]) > (ROOT_SIDE * rad[0])
    root = hair & (zr > (BRAID_ZR - ROOT_ZR_LOW_OFFSET)) & (zr < ROOT_ZR_HIGH) & (dall > ROOT_OUT_MM) & side
    braid = hair & (zr <= BRAID_ZR) & ~root
    delete = braid.copy()

    newpos = np.full(V.shape, np.nan, dtype=np.float64)
    if root.any():
        q = (V[root] - cen) / rad
        qn = np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-9)
        newpos[root] = cen + (q / qn) * rad

    ellipsoid = {
        "cen": [float(x) for x in cen],
        "rad": [float(x) for x in rad],
        "zmin": float(zmin),
        "Hm": float(Hm),
    }
    ellipsoid_mm = [round(float(r / mm), 1) for r in rad]
    return {
        "delete": delete,
        "root": root,
        "braid": braid,
        "newpos": newpos,
        "ellipsoid": ellipsoid,
        "ellipsoid_mm": ellipsoid_mm,
        "braid_verts": int(braid.sum()),
        "root_verts": int(root.sum()),
        "delete_verts": int(delete.sum()),
        "kept_fit": int(keep.sum()),
        "head_verts": int(head.sum()),
    }


def strip(glb: bytes, views: Dict[str, Path]) -> Tuple[bytes, Dict[str, Any]]:
    """Detect and strip invented hair from a bald base-body GLB via Blender.

    Returns ``(new_glb_bytes, record)`` where ``record["status"]`` is one of:
    - ``"none"``: no invented hair detected (or nothing to delete/move); ``glb`` unchanged.
    - ``"helmet"``: skull dome is a hair helmet; ``glb`` unchanged so caller can re-roll.
    - ``"applied"``: braids deleted, roots pulled onto skull, holes closed; new GLB returned.
    Raises on Blender runner failure or invalid mesh so the caller records ``"failed"``.
    """
    from app.blender import runner

    with tempfile.TemporaryDirectory(prefix="av-hair-strip-") as tmp:
        tmp_dir = Path(tmp)
        glb_path = tmp_dir / "input.glb"
        glb_path.write_bytes(glb)

        dump_out = tmp_dir / "dump_out"
        dump_out.mkdir()
        res_dump = runner.run(
            "hair_strip",
            inputs={"glb": glb_path},
            params={"mode": "dump"},
            out_dir=dump_out,
            timeout_s=DUMP_TIMEOUT_S,
        )
        if not res_dump.get("ok"):
            raise RuntimeError(
                f"Blender hair_strip dump failed ({res_dump.get('outcome')}): {res_dump.get('error')}"
            )

        V = np.load(res_dump["outputs"]["V"])
        F = np.load(res_dump["outputs"]["F"])
        det = detect(V, F, views)
        crown_share = round(_crown_hair_share(V, det), 4)

        if not det["hair"].any():
            return glb, {
                "status": "none",
                "version": VERSION,
                "at": utc_now_iso(),
                "hair_verts": 0,
                "crown_hair_share": crown_share,
                "iou": det["iou"],
            }

        pl = plan(V, F, det)
        if helmet(pl):
            return glb, {
                "status": "helmet",
                "version": VERSION,
                "at": utc_now_iso(),
                "hair_verts": int(det["hair"].sum()),
                "crown_hair_share": crown_share,
                "ellipsoid_mm": pl["ellipsoid_mm"],
                "iou": det["iou"],
            }

        if pl["braid_verts"] == 0 and pl["root_verts"] == 0:
            return glb, {
                "status": "none",
                "version": VERSION,
                "at": utc_now_iso(),
                "hair_verts": int(det["hair"].sum()),
                "braid_verts": 0,
                "root_verts": 0,
                "crown_hair_share": crown_share,
                "ellipsoid_mm": pl["ellipsoid_mm"],
                "iou": det["iou"],
            }

        del_path = tmp_dir / "delete.npy"
        pos_path = tmp_dir / "newpos.npy"
        hair_path = tmp_dir / "hair.npy"
        ell_path = tmp_dir / "ellipsoid.json"
        np.save(del_path, pl["delete"])
        np.save(pos_path, pl["newpos"])
        np.save(hair_path, det["hair"])
        ell_path.write_text(json.dumps(pl["ellipsoid"]), encoding="utf-8")

        apply_out = tmp_dir / "apply_out"
        apply_out.mkdir()
        res_apply = runner.run(
            "hair_strip",
            inputs={
                "glb": glb_path,
                "delete": del_path,
                "newpos": pos_path,
                "hair": hair_path,
                "ellipsoid": ell_path,
            },
            params={
                "mode": "apply",
                "grow_rings": GROW_RINGS,
                "falloff_rings": FALLOFF_RINGS,
                "head_zr": HEAD_ZR,
            },
            out_dir=apply_out,
            timeout_s=APPLY_TIMEOUT_S,
        )
        if not res_apply.get("ok"):
            raise RuntimeError(
                f"Blender hair_strip apply failed ({res_apply.get('outcome')}): {res_apply.get('error')}"
            )

        out_bytes = Path(res_apply["outputs"]["glb"]).read_bytes()
        data = res_apply.get("data") or {}
        return out_bytes, {
            "status": "applied",
            "version": VERSION,
            "at": utc_now_iso(),
            "hair_verts": int(det["hair"].sum()),
            "braid_verts": int(pl["braid_verts"]),
            "root_verts": int(pl["root_verts"]),
            "holes": int(data.get("loops", 0)),
            "deleted_verts": int(data.get("deleted", 0)),
            "moved_verts": int(data.get("moved", 0)),
            "patch_verts": int(data.get("patch_verts", 0)),
            "crown_hair_share": crown_share,
            "ellipsoid_mm": pl["ellipsoid_mm"],
            "iou": det["iou"],
        }


def summary(record: Dict[str, Any]) -> str:
    """One-line human-readable summary of a ``hair_strip`` record."""
    if not isinstance(record, dict):
        return ""
    status = str(record.get("status") or "")
    retried = " (re-rolled once)" if record.get("retried") else ""
    if status == "applied":
        return (
            f"stripped {record.get('braid_verts', 0)} braid vertices, "
            f"pulled {record.get('root_verts', 0)} root vertices, "
            f"closed {record.get('holes', 0)} hole(s){retried}"
        )
    if status == "none":
        return f"no invented hair{retried}"
    if status == "helmet":
        ell = record.get("ellipsoid_mm")
        axes = f" (ellipsoid {'/'.join(str(x) for x in ell)} mm)" if isinstance(ell, list) and ell else ""
        return f"hair helmet detected{axes}{retried}"
    if status == "failed":
        return f"failed: {record.get('error') or 'unknown error'}{retried}"
    if status == "skipped":
        return str(record.get("reason") or "skipped")
    return status


__all__ = [
    "VERSION",
    "REFERENCE_HEIGHT_MM",
    "CAND_MM",
    "SEED_MM",
    "SEED_MIN_VERTS",
    "HEAD_ZR",
    "BODY_FIT_ZR",
    "BRAID_ZR",
    "ROOT_ZR_LOW_OFFSET",
    "ROOT_ZR_HIGH",
    "ROOT_OUT_MM",
    "ROOT_SIDE",
    "GROW_RINGS",
    "FALLOFF_RINGS",
    "CROWN_ZR",
    "HELMET_MAX_RADIUS_MM",
    "detect",
    "plan",
    "helmet",
    "strip",
    "summary",
]
