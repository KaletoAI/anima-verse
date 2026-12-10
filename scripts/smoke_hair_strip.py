#!/usr/bin/env python3
"""Numeric verification of bald base-body hair stripping (``app/core/hair_strip.py``).

Usage:
    ./.venv/bin/python -m scripts.smoke_hair_strip

No server, no world DB. Checks (a)-(c) and (e) are pure Python/numpy/scipy/PIL;
check (d) runs the end-to-end Blender ``hair_strip`` pipeline when
``app.blender.runner.is_available()`` is True (and prints SKIP otherwise).

Hand-derived geometry and expectations
--------------------------------------
All mesh coordinates in ``detect`` / ``plan`` / ``helmet`` are Z-up metres:
- Body: closed cylinder of radius R_body = 0.150 m over z in [0.000, 1.400] (181 x 128
  grid, <= 7.78 mm edges <= 2.68 px even at 1.15 * 300 px/m so ``detect``'s 2-px
  dilate/close silhouette fit is 100 % watertight across the search grid), joined to
  the head by a coaxial neck cylinder of radius R_neck = 0.045 m over z in [1.380, 1.520]
  so the 2D orthographic silhouette of body + head is one connected foreground component.
- Head: UV sphere of radius R_head = 0.100 m centred at (0.000, 0.000, 1.600), spanning
  z in [1.500, 1.700], tessellated at 64 latitude x 128 longitude bands so head edge
  lengths are <= pi * 0.100 / 64 = 4.91 mm.
- Figure height: zmin = 0.000, zmax = 1.700 -> Hm = 1.700 m, so the 1.70 m reference
  millimetre is exact:
      1 mm = Hm / 1700 = 0.001 m.
- Braid: tubular mesh of cross-sectional radius R_braid = 0.020 m stitched manifoldly
  to the circular ear opening around (0.100, 0.000, 1.600) via 4 short (~5.5 mm)
  root-collar rings out to (0.126, 0.000, 1.600), turning smoothly downward around a
  0.030 m bend to (0.156, 0.000, 1.570) and gliding clear of the shoulder to x = 0.202 m
  down to z = 1.250 m (78 rings + bottom tip cap).
- Orthographic silhouettes (``front``, ``back``, ``left``, ``right``): 600 x 320 RGBA
  PNGs rasterised from the body + head triangles WITHOUT the braid at s = 300 px/m.
  Vertical silhouette span: bot - top = round(1.700 * 300) = 510 px.
  Silhouette tolerance dilation:
      tol = max(2, round(0.008 * 510)) = 4 px = 4 / 300 m = 13.33 mm.

Expected values by hand:
(a) Detection (``CAND_MM = 6``, ``SEED_MM = 25``, ``HEAD_ZR = 0.86``):
    - Candidate threshold outside the raw silhouette in front/back views is
      tol + CAND_MM = 13.33 + 6.00 = 19.33 mm; seed threshold is
      tol + SEED_MM = 13.33 + 25.00 = 38.33 mm.
    - From (0.126, 0, 1.600) down to z = 1.250 m (74 of the 78 braid rings + tip cap),
      every vertex stands >= 26.0 mm outside the bald silhouette, reaching 32..177 mm
      along the neck and torso (> 1,000 seed vertices >> 30 connected into the head zone
      z > 0.86 * 1.70 = 1.462 m). Only the 4 inner collar rings bridging
      x = 0.0985..0.1205 m lie within the 19.33 mm tolerant head silhouette, so
      ~95 % >= 90 % of braid vertices and 0.00 % < 1 % of body/head vertices are marked
      hair.
(b) Cranium ellipsoid fit (``plan``):
    - Non-hair vertices above zr = 0.86 (z > 1.462 m) consist of ~8,000 sphere vertices
      at radius 100.0 mm plus a narrow neck band (< 6 % of points), which the 8-step IRLS
      median gate (2.5 * median, floor 2 mm) rejects on pass 1. Fitted semi-axes must
      equal [100, 100, 100] mm within +- 3 mm.
(c) Hair helmet gate (``helmet(pl)``, ``HELMET_MAX_RADIUS_MM = 120.0``):
    - Plain synthetic head + side braid: fitted ellipsoid semi-axes are ~100 mm <= 120 mm
      -> ``helmet(pl)`` is False.
    - Adding a concentric outer hair shell of radius R_shell = 0.130 m around (0, 0, 1.60)
      (140 x 280 UV dome over z >= 1.508 m, ~39,200 vertices, bridged to the braid):
      ``plan`` fits ``head = ((zr > 0.86) & ~hair) | (zr > 0.95)``, which retains all
      crown vertices (even detected hair) plus the front/back shell forehead/occiput
      (~32,000 outer-shell vertices at R = 0.130 m vs ~8,000 inner-head vertices at
      R = 0.100 m, i.e. ~80 % at 0.130 m). Pass-0 algebraic least squares gives
      R_0 = sqrt((0.80 * 0.13^4 + 0.20 * 0.10^4) / (0.80 * 0.13^2 + 0.20 * 0.10^2))
      = 0.1265 m; outer residuals are 3.5 mm (median 3.5 mm -> IRLS gate 8.7 mm),
      rejecting the inner R = 0.100 m sphere (residual 26.5 mm) on pass 1 and converging
      to rad = [0.130, 0.130, 0.130] m. With Hm = 1.600 + 0.130 = 1.730 m and
      mm = 1.730 / 1700 = 0.0010176 m, the fitted semi-axes in reference mm are
      0.130 / 0.0010176 = 127.7 mm > 120.0 mm -> ``helmet(pl_helm)`` is True.
(d) End-to-end Blender ``strip`` on a static GLB (glTF Y-up <-> Blender Z-up):
    - ``strip`` returns ``status == "applied"`` and a valid unrigged GLB.
    - Braid vertices below zr = 0.84 (plus ``GROW_RINGS = 4`` rings) are deleted, lateral
      roots above zr = 0.84 are projected onto the R_head = 100 mm ellipsoid with the
      4-ring collar absorbed smoothly by ``FALLOFF_RINGS = 6``, and the cut hole on the
      lower side of the head is closed, faired, and projected onto the ellipsoid: no
      vertex in the stripped mesh lies more than 5.0 mm outside body U head.
    - ``FALLOFF_RINGS = 6`` spans 5 inner rings (4 collar rings + the ear-opening ring,
      with ring 6 pinned to zero), < 10 mm onto the head sphere, so every head vertex
      more than 40.0 mm from the braid root keeps its position within 0.1 mm.
(e) UI overview row (``model_overview.base_model_steps``):
    - No ``hair_strip`` record in ``meta`` -> no ``"hair_strip"`` row.
    - With a ``hair_strip`` record -> ``"hair_strip"`` row (label ``"Invented hair"``)
      placed between ``"mesh"`` and ``"face_cleanup"``, mapping ``"applied"`` ->
      ``"done"`` (with ``hair_strip.summary`` and ``braid_verts`` / ``root_verts`` /
      ``holes`` numbers), ``"none"`` -> ``"done"`` (``"None found"``), ``"helmet"`` ->
      ``"warning"`` (with ``" (re-rolled once)"`` when ``retried``), and ``"failed"`` ->
      ``"failed"`` (with the error message).
"""
from __future__ import annotations

import io
import math
import sys
import tempfile
from pathlib import Path
from typing import Dict, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

from app.blender import runner  # noqa: E402
from app.core import glb_mesh, hair_strip, model_overview  # noqa: E402
from app.core.mesh_source import validate_source  # noqa: E402

FAILS = []


def check(cond: bool, label: str) -> None:
    print(("OK   " if cond else "FAIL ") + label)
    if not cond:
        FAILS.append(label)


def _cylinder_mesh(radius: float, z0: float, z1: float, n_z: int, n_theta: int) -> Tuple[np.ndarray, np.ndarray]:
    """Closed triangulated Z-axis cylinder of ``radius`` from ``z0`` to ``z1``."""
    zs = np.linspace(z0, z1, n_z)
    angles = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    cos_a, sin_a = np.cos(angles), np.sin(angles)

    verts = []
    for z in zs:
        verts.append(np.c_[radius * cos_a, radius * sin_a, np.full(n_theta, z)])
    bot_idx = n_z * n_theta
    top_idx = bot_idx + 1
    verts.append(np.array([[0.0, 0.0, z0], [0.0, 0.0, z1]], dtype=np.float64))
    V = np.vstack(verts)

    faces = []
    for iz in range(n_z - 1):
        r0 = iz * n_theta
        r1 = (iz + 1) * n_theta
        for it in range(n_theta):
            jn = (it + 1) % n_theta
            faces.append([r0 + it, r0 + jn, r1 + jn])
            faces.append([r0 + it, r1 + jn, r1 + it])
    for it in range(n_theta):
        jn = (it + 1) % n_theta
        faces.append([bot_idx, jn, it])
        top_ring = (n_z - 1) * n_theta
        faces.append([top_idx, top_ring + it, top_ring + jn])
    return V, np.asarray(faces, dtype=np.int64)


def _head_and_braid_mesh() -> Tuple[np.ndarray, np.ndarray, Dict[str, np.ndarray]]:
    """Build synthetic body + head + manifoldly connected braid in Z-up metres."""
    v_torso, f_torso = _cylinder_mesh(0.15, 0.0, 1.40, n_z=181, n_theta=128)
    v_neck, f_neck = _cylinder_mesh(0.045, 1.38, 1.52, n_z=21, n_theta=48)

    # Head UV sphere: radius 0.10 at (0, 0, 1.60), 64 lat x 128 lon (~4.9 mm edges).
    n_lat, n_lon = 64, 128
    center = np.array([0.0, 0.0, 1.60], dtype=np.float64)
    r_head = 0.10
    head_verts = [np.array([0.0, 0.0, 1.60 - r_head])]
    for ilat in range(1, n_lat):
        theta = -0.5 * math.pi + math.pi * (ilat / n_lat)
        ct, st = math.cos(theta), math.sin(theta)
        for ilon in range(n_lon):
            phi = 2.0 * math.pi * (ilon / n_lon)
            head_verts.append(center + r_head * np.array([ct * math.cos(phi), ct * math.sin(phi), st]))
    north_idx = len(head_verts)
    head_verts.append(np.array([0.0, 0.0, 1.60 + r_head]))
    v_head = np.vstack(head_verts)

    head_faces = []
    for ilon in range(n_lon):
        jn = (ilon + 1) % n_lon
        head_faces.append([0, 1 + jn, 1 + ilon])
    for ilat in range(n_lat - 2):
        r0 = 1 + ilat * n_lon
        r1 = 1 + (ilat + 1) * n_lon
        for ilon in range(n_lon):
            jn = (ilon + 1) % n_lon
            head_faces.append([r0 + ilon, r0 + jn, r1 + jn])
            head_faces.append([r0 + ilon, r1 + jn, r1 + ilon])
    top_ring = 1 + (n_lat - 2) * n_lon
    for ilon in range(n_lon):
        jn = (ilon + 1) % n_lon
        head_faces.append([north_idx, top_ring + ilon, top_ring + jn])
    f_head_full = np.asarray(head_faces, dtype=np.int64)

    # Carve a circular ear-root opening on the +X side of the head around (0.10, 0, 1.60)
    # so the braid extrudes as one watertight manifold with the head sphere.
    r_braid = 0.020
    in_ear_hole = (v_head[:, 0] > 0.090) & (np.hypot(v_head[:, 1], v_head[:, 2] - 1.60) < 0.0175)
    drop_face = in_ear_hole[f_head_full].any(axis=1)
    f_head_kept = f_head_full[~drop_face]

    used_v = np.unique(f_head_kept)
    remap = np.full(len(v_head), -1, dtype=np.int64)
    remap[used_v] = np.arange(len(used_v), dtype=np.int64)
    v_head = v_head[used_v]
    f_head = remap[f_head_kept]

    # Ordered boundary loop around the ear opening on v_head.
    edge_counts: Dict[Tuple[int, int], int] = {}
    directed_next: Dict[int, int] = {}
    for a, b, c in f_head.tolist():
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            edge_counts[key] = edge_counts.get(key, 0) + 1
    for a, b, c in f_head.tolist():
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            if edge_counts[key] == 1:
                directed_next[w] = u

    start_v = next(iter(directed_next))
    collar = [start_v]
    cur = directed_next[start_v]
    while cur != start_v:
        collar.append(cur)
        cur = directed_next[cur]
    collar_idx = np.asarray(collar, dtype=np.int64)
    k_ring = len(collar_idx)
    collar_pts = v_head[collar_idx]
    phis = np.arctan2(collar_pts[:, 2] - 1.60, collar_pts[:, 1])

    braid_rings = []
    # Ring at (0.126, 0, 1.600): vertical Y-Z disc of radius r_braid = 0.020 m.
    ring_start = np.c_[
        np.full(k_ring, 0.126),
        r_braid * np.cos(phis),
        1.60 + r_braid * np.sin(phis),
    ]
    # 4 uniform (~5.5 mm) collar transition rings from the skull ear rim to (0.126, 0, 1.600).
    for step in (1, 2, 3, 4):
        frac = step / 5.0
        braid_rings.append((1.0 - frac) * collar_pts + frac * ring_start)

    # Quarter-circle turn (radius 0.030 m > r_braid) from (0.126, 0, 1.600) moving +X
    # to (0.156, 0, 1.570) moving -Z (10 rings, psi in [0, pi/2]).
    r_turn = 0.030
    for psi in np.linspace(0.0, 0.5 * math.pi, 10):
        x_c = 0.126 + r_turn * math.sin(psi)
        z_c = 1.570 + r_turn * math.cos(psi)
        n1 = np.array([math.sin(psi), 0.0, math.cos(psi)], dtype=np.float64)
        n2 = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        c_pt = np.array([x_c, 0.0, z_c], dtype=np.float64)
        braid_rings.append(
            c_pt[None, :]
            + r_braid * np.cos(phis)[:, None] * n2[None, :]
            + r_braid * np.sin(phis)[:, None] * n1[None, :]
        )

    # Smooth S-glide from (0.156, 0, 1.570) out over the shoulder to x = 0.202 at z <= 1.410,
    # hanging vertically down to z = 1.250 (64 rings, ~5 mm step).
    zs_hang = np.linspace(1.565, 1.250, 64)
    for z_c in zs_hang:
        u = min(max((1.570 - float(z_c)) / 0.160, 0.0), 1.0)
        x_c = 0.156 + 0.046 * 0.5 * (1.0 - math.cos(math.pi * u))
        dx_dz = -0.046 * 0.5 * (math.pi / 0.160) * math.sin(math.pi * u) if 0.0 < u < 1.0 else 0.0
        nrm = math.hypot(1.0, dx_dz)
        n1 = np.array([1.0 / nrm, 0.0, -dx_dz / nrm], dtype=np.float64)
        n2 = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        c_pt = np.array([x_c, 0.0, float(z_c)], dtype=np.float64)
        braid_rings.append(
            c_pt[None, :]
            + r_braid * np.cos(phis)[:, None] * n2[None, :]
            + r_braid * np.sin(phis)[:, None] * n1[None, :]
        )

    n_rings = len(braid_rings)
    tip_pt = np.array([[0.202, 0.0, 1.25]], dtype=np.float64)
    v_braid = np.vstack(braid_rings + [tip_pt])

    off_torso = 0
    off_neck = off_torso + len(v_torso)
    off_head = off_neck + len(v_neck)
    off_braid = off_head + len(v_head)

    braid_faces = []
    for i in range(k_ring):
        jn = (i + 1) % k_ring
        h0, h1 = int(off_head + collar_idx[i]), int(off_head + collar_idx[jn])
        b0, b1 = int(off_braid + i), int(off_braid + jn)
        braid_faces.append([h0, h1, b1])
        braid_faces.append([h0, b1, b0])
    for ir in range(n_rings - 1):
        r0 = off_braid + ir * k_ring
        r1 = off_braid + (ir + 1) * k_ring
        for i in range(k_ring):
            jn = (i + 1) % k_ring
            braid_faces.append([r0 + i, r0 + jn, r1 + jn])
            braid_faces.append([r0 + i, r1 + jn, r1 + i])
    tip_idx = off_braid + n_rings * k_ring
    last_ring = off_braid + (n_rings - 1) * k_ring
    for i in range(k_ring):
        jn = (i + 1) % k_ring
        braid_faces.append([tip_idx, last_ring + jn, last_ring + i])

    V = np.vstack([v_torso, v_neck, v_head, v_braid])
    F = np.vstack([
        f_torso + off_torso,
        f_neck + off_neck,
        f_head + off_head,
        np.asarray(braid_faces, dtype=np.int64),
    ])

    n_total = len(V)
    body_mask = np.zeros(n_total, dtype=bool)
    body_mask[:off_head] = True
    head_mask = np.zeros(n_total, dtype=bool)
    head_mask[off_head:off_braid] = True
    braid_mask = np.zeros(n_total, dtype=bool)
    braid_mask[off_braid:] = True

    meta = {
        "body_mask": body_mask,
        "head_mask": head_mask,
        "braid_mask": braid_mask,
        "collar_pts": collar_pts,
        "v_bald": V[:off_braid].copy(),
        "f_bald": np.vstack([f_torso + off_torso, f_neck + off_neck, f_head + off_head]),
    }
    return V, F, meta


def _with_helmet_shell(V: np.ndarray, F: np.ndarray, braid_mask: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Add a spherical hair helmet shell of radius 0.13 m around (0, 0, 1.60), bridged to the braid."""
    n_lat, n_lon = 140, 280
    center = np.array([0.0, 0.0, 1.60], dtype=np.float64)
    r_shell = 0.13
    shell_verts = []
    n_rings = 0
    for ilat in range(n_lat):
        theta = -0.25 * math.pi + 0.75 * math.pi * (ilat / n_lat)
        ct, st = math.cos(theta), math.sin(theta)
        for ilon in range(n_lon):
            phi = 2.0 * math.pi * (ilon / n_lon)
            shell_verts.append(center + r_shell * np.array([ct * math.cos(phi), ct * math.sin(phi), st]))
        n_rings += 1
    north_idx = len(shell_verts)
    shell_verts.append(center + np.array([0.0, 0.0, r_shell]))
    v_shell = np.vstack(shell_verts)

    shell_faces = []
    for ilat in range(n_rings - 1):
        r0 = ilat * n_lon
        r1 = (ilat + 1) * n_lon
        for ilon in range(n_lon):
            jn = (ilon + 1) % n_lon
            shell_faces.append([r0 + ilon, r0 + jn, r1 + jn])
            shell_faces.append([r0 + ilon, r1 + jn, r1 + ilon])
    top_ring = (n_rings - 1) * n_lon
    for ilon in range(n_lon):
        jn = (ilon + 1) % n_lon
        shell_faces.append([north_idx, top_ring + ilon, top_ring + jn])

    off = len(V)
    V_out = np.vstack([V, v_shell])

    s_target = np.array([0.115, 0.0, 1.54], dtype=np.float64)
    b_target = np.array([0.141, 0.0, 1.54], dtype=np.float64)
    s_near = np.argsort(np.linalg.norm(v_shell - s_target, axis=1))[:8] + off
    braid_idx = np.nonzero(braid_mask)[0]
    b_near = braid_idx[np.argsort(np.linalg.norm(V[braid_idx] - b_target, axis=1))[:8]]
    bridges = []
    for i in range(len(s_near) - 1):
        bridges.append([int(s_near[i]), int(s_near[i + 1]), int(b_near[i])])
        bridges.append([int(b_near[i]), int(s_near[i + 1]), int(b_near[i + 1])])

    F_out = np.vstack([F, np.asarray(shell_faces, dtype=np.int64) + off, np.asarray(bridges, dtype=np.int64)])
    return V_out, F_out


def _rasterise_orthographic_views(V_bald: np.ndarray, F_bald: np.ndarray, out_dir: Path) -> Dict[str, Path]:
    """Rasterise orthographic RGBA silhouettes of ``(V_bald, F_bald)`` (no braid) in pure numpy."""
    H, W = 600, 320
    scale = 300.0
    cx = W * 0.5
    bot_y = 555.0
    axes = {"front": (0, 1), "back": (0, -1), "left": (1, 1), "right": (1, -1)}
    paths: Dict[str, Path] = {}

    for view, (axis, sign) in axes.items():
        u = V_bald[:, axis] * sign
        z = V_bald[:, 2]
        px = cx + u * scale
        py = bot_y - z * scale

        alpha = np.zeros((H, W), dtype=bool)
        x0, y0 = px[F_bald[:, 0]], py[F_bald[:, 0]]
        x1, y1 = px[F_bald[:, 1]], py[F_bald[:, 1]]
        x2, y2 = px[F_bald[:, 2]], py[F_bald[:, 2]]

        xmin = np.maximum(np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(int), 0)
        xmax = np.minimum(np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(int), W - 1)
        ymin = np.maximum(np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(int), 0)
        ymax = np.minimum(np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(int), H - 1)

        for ti in range(len(F_bald)):
            xlo, xhi = int(xmin[ti]), int(xmax[ti])
            ylo, yhi = int(ymin[ti]), int(ymax[ti])
            if xlo > xhi or ylo > yhi:
                continue
            ax0, ay0 = float(x0[ti]), float(y0[ti])
            ax1, ay1 = float(x1[ti]), float(y1[ti])
            ax2, ay2 = float(x2[ti]), float(y2[ti])
            den = (ay1 - ay2) * (ax0 - ax2) + (ax2 - ax1) * (ay0 - ay2)
            if abs(den) < 1e-12:
                continue
            gx, gy = np.meshgrid(
                np.arange(xlo, xhi + 1, dtype=np.float64) + 0.5,
                np.arange(ylo, yhi + 1, dtype=np.float64) + 0.5,
            )
            w0 = ((ay1 - ay2) * (gx - ax2) + (ax2 - ax1) * (gy - ay2)) / den
            w1 = ((ay2 - ay0) * (gx - ax2) + (ax0 - ax2) * (gy - ay2)) / den
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
            alpha[ylo:yhi + 1, xlo:xhi + 1] |= inside

        rgba = np.zeros((H, W, 4), dtype=np.uint8)
        rgba[alpha] = (195, 155, 135, 255)
        out_path = out_dir / f"{view}.png"
        Image.fromarray(rgba, mode="RGBA").save(out_path, format="PNG")
        paths[view] = out_path

    return paths


def _pack_zup_to_glb(V_zup: np.ndarray, F: np.ndarray) -> bytes:
    """Pack a Z-up mesh into a valid textured glTF 2.0 GLB (glTF Y-up: x_g=x, y_g=z, z_g=-y)."""
    V_gltf = np.c_[V_zup[:, 0], V_zup[:, 2], -V_zup[:, 1]]
    u = np.clip(0.5 + V_zup[:, 0] * 1.5, 0.0, 1.0)
    v = np.clip(1.0 - V_zup[:, 2] / 1.75, 0.0, 1.0)
    uvs = np.c_[u, v]
    tex = np.full((64, 64, 3), (195, 155, 135), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(tex, mode="RGB").save(buf, format="PNG")
    return glb_mesh.static_glb(V_gltf, F, uvs, image=buf.getvalue(), mime="image/png")


def _gltf_to_zup(V_gltf: np.ndarray) -> np.ndarray:
    """Convert glTF Y-up accessor positions back to Blender Z-up coordinates (x=x_g, y=-z_g, z=y_g)."""
    return np.c_[V_gltf[:, 0], -V_gltf[:, 2], V_gltf[:, 1]]


def _distance_to_body_union_head(pts: np.ndarray) -> np.ndarray:
    """Euclidean distance (in metres) from each point in ``pts`` to body (torso + neck) U head."""
    r_xy = np.hypot(pts[:, 0], pts[:, 1])
    z = pts[:, 2]
    d_torso = np.hypot(np.maximum(r_xy - 0.15, 0.0), np.maximum(np.maximum(-z, z - 1.40), 0.0))
    d_neck = np.hypot(np.maximum(r_xy - 0.045, 0.0), np.maximum(np.maximum(1.38 - z, z - 1.52), 0.0))
    d_head = np.maximum(np.linalg.norm(pts - np.array([0.0, 0.0, 1.60]), axis=1) - 0.10, 0.0)
    return np.minimum(d_head, np.minimum(d_torso, d_neck))


def _check_overview_steps() -> None:
    """Verify ``model_overview.base_model_steps`` hair_strip row placement and status mapping."""
    base_meta = {"base": True, "mesh_backend": "MV", "source_image": "front.png", "rig": "mixamo"}
    steps_no_rec = model_overview.base_model_steps(base_meta, front_meta=None)
    check(
        all(s["id"] != "hair_strip" for s in steps_no_rec),
        "(e) base_model_steps omits hair_strip row when no record is present",
    )

    applied_rec = {"status": "applied", "braid_verts": 677, "root_verts": 120, "holes": 2}
    steps_applied = model_overview.base_model_steps({**base_meta, "hair_strip": applied_rec}, front_meta=None)
    ids_head = [s["id"] for s in steps_applied[:4]]
    row_app = next((s for s in steps_applied if s["id"] == "hair_strip"), {})
    check(
        ids_head == ["hand_gate", "mesh", "hair_strip", "face_cleanup"],
        f"(e) hair_strip row sits between mesh and face_cleanup (got {ids_head})",
    )
    check(
        row_app.get("label") == "Invented hair"
        and row_app.get("status") == "done"
        and row_app.get("detail") == hair_strip.summary(applied_rec)
        and row_app.get("numbers") == {"braid_verts": 677.0, "root_verts": 120.0, "holes": 2.0},
        f"(e) applied record -> done with summary and numbers (got {row_app})",
    )

    steps_none = model_overview.base_model_steps(
        {**base_meta, "hair_strip": {"status": "none", "hair_verts": 0}}, front_meta=None
    )
    row_none = next((s for s in steps_none if s["id"] == "hair_strip"), {})
    check(
        row_none.get("status") == "done" and row_none.get("detail") == "None found",
        f"(e) none record -> done 'None found' (got {row_none})",
    )

    helmet_msg = "The mesher modelled a hair helmet on the bald body — rebuild the base model"
    steps_helm = model_overview.base_model_steps(
        {**base_meta, "hair_strip": {"status": "helmet", "ellipsoid_mm": [110.0, 158.0, 102.0]}},
        front_meta=None,
    )
    row_helm = next((s for s in steps_helm if s["id"] == "hair_strip"), {})
    steps_helm_retried = model_overview.base_model_steps(
        {**base_meta, "hair_strip": {"status": "helmet", "retried": True, "ellipsoid_mm": [110.0, 158.0, 102.0]}},
        front_meta=None,
    )
    row_helm_retried = next((s for s in steps_helm_retried if s["id"] == "hair_strip"), {})
    check(
        row_helm.get("status") == "warning"
        and row_helm.get("detail") == helmet_msg
        and row_helm_retried.get("status") == "warning"
        and row_helm_retried.get("detail") == f"{helmet_msg} (re-rolled once)",
        f"(e) helmet record -> warning with optional re-roll suffix (got {row_helm}, {row_helm_retried})",
    )

    steps_fail = model_overview.base_model_steps(
        {**base_meta, "hair_strip": {"status": "failed", "error": "blender timeout"}}, front_meta=None
    )
    row_fail = next((s for s in steps_fail if s["id"] == "hair_strip"), {})
    check(
        row_fail.get("status") == "failed" and row_fail.get("detail") == "blender timeout",
        f"(e) failed record -> failed with error (got {row_fail})",
    )


def main() -> int:
    V, F, meta = _head_and_braid_mesh()
    body_mask = meta["body_mask"]
    head_mask = meta["head_mask"]
    braid_mask = meta["braid_mask"]
    bald_mask = body_mask | head_mask

    with tempfile.TemporaryDirectory(prefix="smoke-hair-strip-") as tmp:
        views = _rasterise_orthographic_views(meta["v_bald"], meta["f_bald"], Path(tmp))

        # (a) detect() marks >= 90 % of braid vertices and < 1 % of body/head vertices as hair.
        det = hair_strip.detect(V, F, views)
        mm = det["mm"]
        check(abs(mm - 0.001) < 1e-6, f"scale mm == 0.001 m exact (got {mm:.6f})")

        hair = det["hair"]
        braid_share = float(hair[braid_mask].mean())
        bald_share = float(hair[bald_mask].mean())
        check(
            braid_share >= 0.90,
            f"(a) detect marks >= 90 % of braid vertices as hair (got {100.0 * braid_share:.1f} %)",
        )
        check(
            bald_share < 0.01,
            f"(a) detect marks < 1 % of body/head vertices as hair (got {100.0 * bald_share:.2f} %)",
        )

        # (b) plan() head ellipsoid fit returns radii 100 mm +- 3 mm.
        pl = hair_strip.plan(V, F, det)
        rad_mm = [r / mm for r in pl["ellipsoid"]["rad"]]
        check(
            all(abs(r - 100.0) <= 3.0 for r in rad_mm),
            f"(b) ellipsoid fit returns head radii 100 +- 3 mm (got {[round(r, 2) for r in rad_mm]} mm)",
        )

        # (c) helmet(pl) is False on the plain synthetic head (~100 mm), True with r=0.13 shell (~127.7 mm > 120 mm).
        is_helmet_braid = hair_strip.helmet(pl)
        check(
            not is_helmet_braid,
            f"(c) helmet is False on plain head + side braid (got {is_helmet_braid}, axes={pl['ellipsoid_mm']} mm)",
        )

        V_helm, F_helm = _with_helmet_shell(V, F, braid_mask)
        det_helm = hair_strip.detect(V_helm, F_helm, views)
        pl_helm = hair_strip.plan(V_helm, F_helm, det_helm)
        is_helmet_shell = hair_strip.helmet(pl_helm)
        check(
            is_helmet_shell,
            f"(c) helmet is True with r=0.13 head shell added (got {is_helmet_shell}, axes={pl_helm['ellipsoid_mm']} mm)",
        )

        # (d) End-to-end Blender strip() on GLB when Blender is available.
        if not runner.is_available():
            print("SKIP (d) Blender is not available on this machine")
        else:
            glb_in = _pack_zup_to_glb(V, F)
            check(validate_source(glb_in).get("ok") is True, "(d) synthetic input GLB passes validate_source")

            glb_out, rec = hair_strip.strip(glb_in, views)
            check(rec.get("status") == "applied", f"(d) strip status == 'applied' (got {rec.get('status')!r})")
            check(
                validate_source(glb_out).get("ok") is True,
                "(d) stripped output GLB passes validate_source",
            )
            check(bool(hair_strip.summary(rec)), f"(d) summary non-empty: {hair_strip.summary(rec)}")

            pos_gltf, _faces_out, _uvs_out, _img, _mime, _mat = glb_mesh.static_arrays(glb_out)
            V_out = _gltf_to_zup(pos_gltf)

            # No surviving vertex may sit more than 5 mm from body U head.
            dist_out_mm = _distance_to_body_union_head(V_out) / mm
            max_out_mm = float(dist_out_mm.max())
            check(
                max_out_mm <= 5.0,
                f"(d) braid removed: max distance from body U head <= 5.0 mm (got {max_out_mm:.2f} mm)",
            )

            # Head vertices more than 40 mm from the braid root keep their position within 0.1 mm.
            v_head_orig = V[head_mask]
            collar_pts = meta["collar_pts"]
            dist_from_root_mm = cKDTree(collar_pts).query(v_head_orig)[0] / mm
            far_head = v_head_orig[dist_from_root_mm > 40.0]
            nearest_shift_mm = cKDTree(V_out).query(far_head)[0] / mm
            max_far_shift_mm = float(nearest_shift_mm.max())
            check(
                max_far_shift_mm <= 0.1,
                f"(d) head vertices > 40 mm from braid root move <= 0.1 mm (got {max_far_shift_mm:.4f} mm)",
            )

    _check_overview_steps()

    if FAILS:
        print(f"\nFAILED: {len(FAILS)} check(s)")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
