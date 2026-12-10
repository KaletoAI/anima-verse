#!/usr/bin/env python3
"""The base mesh repair (``app/core/base_mesh_repair.py``, Ruling A34): holes filled on the CPU, a rebuilt chest tip
smoothed first over the part's footprint.

Usage:
    ./.venv/bin/python scripts/smoke_base_mesh_repair.py
    RUN_BASE_MESH_REPAIR_REAL=1 A34_STAGES=<dir> ./.venv/bin/python scripts/smoke_base_mesh_repair.py
    RUN_BASE_MESH_REPAIR_SLITS=<path/to/body.glb> ./.venv/bin/python scripts/smoke_base_mesh_repair.py

Synthetic meshes only (no world, no server, no Blender); the optional real-data section reads COPIES of a base
model's stages from ``A34_STAGES`` (``s0_mesher.glb``: the mesher output, closed; ``s4_prerig_normalized.glb``:
the rigged clean source with the rigger's three dropped faces). Storage is a temp dir (``paths.init`` before any
world module) for the model3d section.

Fixture: an icosphere (icosahedron subdivided 3 times: 642 vertices, 1280 triangles) of radius r = 4 cm, as a real
skinned GLB (POSITION, NORMAL, TEXCOORD_0 = (x, y)/r, JOINTS_0 = (0, 1, 0, 0), WEIGHTS_0 = (w, 1 - w, 0, 0) with
w = (z + r) / 2r — joint 0 carries the top). Expected, derived by hand:

[1] Closed sphere: ``repair_glb`` returns THE SAME bytes object (byte for byte), record holes 0, filled 0,
    status applied; the summary "Closed — no hole".
[2] Hole: every triangle whose centroid lies within 20 degrees of +z removed. The rim then sits at the polar angle
    theta_rim of its vertices (measured, mean). A fair fill spans at least the flat disc of the rim,
    pi (r sin theta_rim)^2, and at most the spherical cap 2 pi r^2 (1 - cos theta_rim); with the icosphere's facets
    a little flatter than the sphere the patch area must lie in [disc, 1.05 cap]. Closed afterwards: 0 open edges
    (``open_edge_count``), record holes 1, filled 1, largest_cm = the rim's largest vertex-to-vertex distance (the
    size rule of ``_loop_size``; about 2 r sin theta_rim = 2 x 4 x sin 20 = 2.7 cm, a jagged rim reaches farther),
    open_edges_after 0. That is under the default largest hole 4 cm (checked on the run's own number; with r = 5 cm
    the jagged rim measured 4.08 cm and was — correctly — left open).
    The patch is FAIRED, not flat: its centre vertex lies at least half the cap's sagitta r (1 - cos theta_rim)
    above the rim's plane.
[3] The fill's attributes: every new vertex's weights sum to 1 (+-1e-6), use only joints 0/1 (the rim's), and
    w0 lies within the rim's [min, max] (harmonic interpolation: maximum principle); its UV within the rim's UV
    box; its NORMAL unit length and pointing outwards (dot with the position > 0).
[4] One dropped triangle (the rigger's case on Kira's base: 3-vertex holes of 0.5-1.8 mm): exactly one triangle
    added, no vertex, 0 open edges after.
[5] The largest hole setting at 0.5 cm and the 20-degree hole (~3 cm across): not filled, record unfilled
    [{size_cm, reason "larger than the largest hole to fill"}], the bytes returned unchanged, the summary
    "1 hole left open (… cm — larger than the largest hole to fill)". Switched off: status skipped, same bytes.
[7] Settings: defaults {enabled True, max_hole_cm 4.0}; 0.4 and 21 cm, a string, an unknown key -> ValueError;
    the fingerprint changes with max_hole_cm and with VERSION.
[8] model3d: a base body's staged bytes are repaired (``_repaired_base``: record in meta, version VERSION, the
    settings fingerprint of the defaults); an outfit model's (meta without ``base``) come back untouched with no
    record; ``_mesh_repair_due``: no record -> True, the record just written -> False, saved settings
    max_hole_cm 6 -> True.
[9] Real data (RUN_BASE_MESH_REPAIR_REAL=1): s0_mesher closed -> same bytes; s4_prerig_normalized: holes 3,
    filled 3, largest <= 0.2 cm (measured 2026-11-14: 0.18), faces_added 3, vertices_added 0, open edges 7 -> 0.
    With RUN_BASE_MESH_REPAIR_SLITS=<path to a glb>: prints open edges before/after and max split-normal
    difference after, checking only open_edges_after <= open_edges_before.
[S1] Slit: base icosahedron edge (8, 9) lies on the +x meridian y = 0 between latitudes +-arctan(1/phi) =
    +-31.72 deg (chord 2 r / sqrt(phi^2 + 1) = 4.206 cm > 4 cm). After 3 subdivisions its 7 interior vertices
    span the 60-degree meridian arc |lat| < 30 deg. Splitting those 7 vertices into two copies (faces on y > 0
    re-indexed to the copies) and shifting the two sides +-0.12 mm in y produces a 0.24 mm slit of 16 open edges,
    4.21 cm end-to-end: fill_holes alone leaves it open ("larger than the largest hole to fill"). With repair_glb,
    close_slits snaps the 3 interior pairs > SLIT_LOOP_GAP = 4 steps from both tips (slits.slit_pairs = 3 > 0),
    fill_holes closes the two 6-edge end loops (~1.6 cm < 4 cm), open_edges_after = 0, and the repaired surface
    area stays within 0.1 % of the intact sphere's.
[S2] Real 3 mm hole: icosphere(r = 7 mm, levels = 4) has edge length ~0.46 mm (< SLIT_M = 0.5 mm); dropping the
    triangles within 12 deg of +z opens a ~3.0 mm circular hole (2 r sin 12 deg = 2.91 mm, jagged rim 3.3 mm) of
    18 rim edges. Adjacent rim vertices are < 0.5 mm apart but within SLIT_LOOP_GAP = 4 steps (and edge-joined),
    while vertices > 4 steps apart sit > 1.5 mm apart across the hole -> close_slits snaps 0 pairs, and fill_holes
    fills the hole cleanly into 1 closed manifold component (open_edges_after = 0).
[S3] Split normals: duplicating the equatorial UV-seam band (vertices shared by z >= 0 and z < 0 faces, south faces
    re-indexed to the copies) keeps 0 welded open edges. When the copies' normals already agree (0 deg, or tilted
    0.5 deg <= 1 deg), repair_glb returns THE SAME bytes object. When one copy's normals are rotated by 20 deg
    around a perpendicular axis (still outward, so orient fixes 0 normals), unify_split_normals unifies all seam
    groups (max_deg_before ~20 deg) so every copy pair in the output differs by <= 1 deg. Copies rotated by 120 deg
    (> SPLIT_NORMAL_FOLD_DEG 90: two sheets touching at a fold) are left as they are: groups_changed 0.
"""
import json
import math
import os
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []


def check(label, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + label + (f" — {detail}" if detail else ""))
    if not ok:
        FAILS.append(label)


def icosphere(r, levels):
    t = (1 + 5 ** 0.5) / 2
    V = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
         (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    F = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6),
         (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10),
         (8, 6, 7), (9, 8, 1)]
    V = [np.array(v, float) / np.linalg.norm(v) for v in V]
    for _ in range(levels):
        cache, nf = {}, []

        def mid(a, b):
            key = (min(a, b), max(a, b))
            if key not in cache:
                m = V[a] + V[b]
                V.append(m / np.linalg.norm(m))
                cache[key] = len(V) - 1
            return cache[key]
        for a, b, c in F:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        F = nf
    return np.array(V) * r, np.array(F, np.int64)


def build_glb(P, F, r):
    """A skinned one-primitive GLB (module docstring)."""
    P = np.asarray(P, np.float32)
    N = (P / np.linalg.norm(P, axis=1, keepdims=True)).astype(np.float32)
    UV = (P[:, :2] / r).astype(np.float32)
    w = ((P[:, 2] + r) / (2 * r)).astype(np.float32)
    J = np.tile(np.array([0, 1, 0, 0], np.uint8), (len(P), 1))
    W = np.stack([w, 1 - w, np.zeros_like(w), np.zeros_like(w)], 1).astype(np.float32)
    I = np.asarray(F, np.uint32).reshape(-1)
    blobs, views, accessors = [], [], []

    def add(arr, comp, typ, target, minmax=False):
        raw = arr.tobytes()
        offset = sum(len(b) for b in blobs)
        blobs.append(raw + b"\0" * (-len(raw) % 4))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target})
        acc = {"bufferView": len(views) - 1, "componentType": comp, "count": int(arr.shape[0]), "type": typ}
        if minmax:
            acc["min"], acc["max"] = arr.min(0).tolist(), arr.max(0).tolist()
        accessors.append(acc)
        return len(accessors) - 1
    attrs = {"POSITION": add(P, 5126, "VEC3", 34962, True), "NORMAL": add(N, 5126, "VEC3", 34962),
             "TEXCOORD_0": add(UV, 5126, "VEC2", 34962), "JOINTS_0": add(J, 5121, "VEC4", 34962),
             "WEIGHTS_0": add(W, 5126, "VEC4", 34962)}
    idx = add(I.reshape(-1, 1), 5125, "SCALAR", 34963)
    body = b"".join(blobs)
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1]}],
            "nodes": [{"name": "Body", "mesh": 0, "skin": 0}, {"name": "Hips", "children": [2]}, {"name": "Spine"}],
            "skins": [{"joints": [1, 2]}],
            "meshes": [{"primitives": [{"attributes": attrs, "indices": idx}]}],
            "buffers": [{"byteLength": len(body)}], "bufferViews": views, "accessors": accessors}
    js = json.dumps(gltf).encode()
    js += b" " * (-len(js) % 4)
    chunks = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(body), b"BIN\0") + body
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


def area(P, F):
    return float(np.linalg.norm(np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]]), axis=1).sum() / 2)


def max_split_normal_deg(prims, tol):
    from app.core import base_mesh_repair as R
    with_n = [p for p in prims if p.attributes.get("NORMAL") is not None]
    if not with_n:
        return 0.0
    P = np.concatenate([p.positions for p in with_n])
    N = np.concatenate([p.attributes["NORMAL"] for p in with_n])
    U = N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-30)
    w = R.weld(P, tol)
    order = np.argsort(w, kind="stable")
    _, starts, counts = np.unique(w[order], return_index=True, return_counts=True)
    worst = 0.0
    for st, cnt in zip(starts[counts >= 2].tolist(), counts[counts >= 2].tolist()):
        grp = U[order[st:st + cnt]]
        min_dot = float(np.clip(grp @ grp.T, -1.0, 1.0).min())
        worst = max(worst, math.degrees(math.acos(min_dot)))
    return worst


def main() -> int:
    tmp = tempfile.TemporaryDirectory(prefix="base-mesh-repair-")
    root = Path(tmp.name)
    os.environ["STORAGE_DIR"] = str(root / "world")
    os.environ["INSTANCE_DIR"] = str(root / "instance")
    from app.core import paths
    paths.init(root / "world")
    paths.init_instance(root / "instance")
    from app.core import base_mesh_repair as R, glb_mesh

    r = 0.04
    P, F = icosphere(r, 3)
    check("fixture 642 vertices, 1280 triangles", (len(P), len(F)) == (642, 1280), f"{len(P)}, {len(F)}")

    print("[1] closed sphere")
    closed = build_glb(P, F, r)
    out, rec = R.repair_glb(closed)
    check("same bytes object", out is closed and out == closed)
    check("record", (rec["status"], rec["holes"], rec["filled"]) == ("applied", 0, 0), str(rec))
    check("summary", R.summary(rec) == "Closed — no hole", R.summary(rec))

    print("[2] a 20-degree hole")
    cen = P[F].mean(1)
    polar = np.degrees(np.arccos(np.clip(cen[:, 2] / np.linalg.norm(cen, axis=1), -1, 1)))
    keep = polar > 20.0
    holed = build_glb(P, F[keep], r)
    prims = glb_mesh.body_primitive_arrays(holed)
    loops, _ = R.boundary_loops(prims[0].positions, prims[0].faces)
    rim = prims[0].positions[[raw for _, raw, _ in loops[0]]]
    theta = float(np.mean(np.arccos(np.clip(rim[:, 2] / np.linalg.norm(rim, axis=1), -1, 1))))
    disc, cap = math.pi * (r * math.sin(theta)) ** 2, 2 * math.pi * r * r * (1 - math.cos(theta))
    print(f"       theta_rim {math.degrees(theta):.2f} deg, disc {disc * 1e4:.3f} cm2, cap {cap * 1e4:.3f} cm2")
    d = rim[:, None, :] - rim[None, :, :]
    across = float(np.sqrt((d * d).sum(-1)).max())
    check("rim under the default largest hole", across < 0.04, f"{across * 100:.2f} cm")
    out, rec = R.repair_glb(holed)
    after = glb_mesh.body_primitive_arrays(out)[0]
    check("closed afterwards", R.open_edge_count(after.positions, after.faces) == 0 and rec["open_edges_after"] == 0)
    check("record holes 1 filled 1", (rec["holes"], rec["filled"], rec["unfilled"]) == (1, 1, []), str(rec))
    check("largest_cm = the rim's largest distance", abs(rec["largest_cm"] - across * 100) <= 0.005,
          f"{rec['largest_cm']} vs {across * 100:.3f}")
    new_faces = after.faces[len(prims[0].faces):]
    patch = area(after.positions, new_faces)
    check("patch area in [disc, 1.05 cap]", disc <= patch <= 1.05 * cap,
          f"{patch * 1e4:.3f} cm2 in [{disc * 1e4:.3f}, {1.05 * cap * 1e4:.3f}]")
    n0 = len(prims[0].positions)
    new = after.positions[n0:]
    plane_z = float(rim[:, 2].mean())
    sagitta = r * (1 - math.cos(theta))
    top = float(new[:, 2].max() - plane_z) if len(new) else 0.0
    check("faired: centre above the rim plane by >= half the sagitta", top >= 0.5 * sagitta,
          f"{top * 1000:.2f} mm vs sagitta {sagitta * 1000:.2f} mm")

    print("[3] attributes of the fill")
    rim_raw = [raw for _, raw, _ in loops[0]]
    Wn, Jn = after.weights[n0:], after.joints[n0:]
    check("new vertices exist", len(new) > 0, str(len(new)))
    check("weights sum to 1", bool(np.all(np.abs(Wn.sum(1) - 1) < 1e-6)), f"{np.abs(Wn.sum(1) - 1).max():.2e}")
    used = {int(j) for j, w in zip(Jn.ravel(), Wn.ravel()) if w > 0}
    check("only the rim's joints", used <= {0, 1}, str(used))
    w0 = np.array([sum(w for j, w in zip(js, ws) if j == 0) for js, ws in zip(Jn, Wn)])
    rim_w0 = prims[0].weights[rim_raw, 0]
    check("w0 within the rim's range", bool(np.all((w0 >= rim_w0.min() - 1e-6) & (w0 <= rim_w0.max() + 1e-6))),
          f"[{w0.min():.4f}, {w0.max():.4f}] in [{rim_w0.min():.4f}, {rim_w0.max():.4f}]")
    uv, rim_uv = after.attributes["TEXCOORD_0"][n0:], prims[0].attributes["TEXCOORD_0"][rim_raw]
    check("UV within the rim's box", bool(np.all((uv >= rim_uv.min(0) - 1e-9) & (uv <= rim_uv.max(0) + 1e-9))))
    nn = after.attributes["NORMAL"][n0:]
    check("normals unit and outward", bool(np.all(np.abs(np.linalg.norm(nn, axis=1) - 1) < 1e-5)
                                          and np.all((nn * new).sum(1) > 0)))

    print("[4] one dropped triangle")
    one = build_glb(P, np.delete(F, 100, axis=0), r)
    out, rec = R.repair_glb(one)
    after1 = glb_mesh.body_primitive_arrays(out)[0]
    check("one triangle, no vertex", (rec["filled"], rec["faces_added"], rec["vertices_added"]) == (1, 1, 0), str(rec))
    check("closed", R.open_edge_count(after1.positions, after1.faces) == 0)

    print("[5] too large / switched off")
    out, rec = R.repair_glb(holed, {"max_hole_cm": 0.5})   # the hole is ~3 cm across
    check("not filled, bytes unchanged", out is holed and rec["filled"] == 0
          and [u["reason"] for u in rec["unfilled"]] == ["larger than the largest hole to fill"], str(rec))
    check("summary names it", R.summary(rec).startswith("1 hole left open (")
          and R.summary(rec).endswith("cm — larger than the largest hole to fill)"), R.summary(rec))
    out, rec = R.repair_glb(holed, {"enabled": False})
    check("switched off", out is holed and rec["status"] == "skipped" and R.summary(rec) == "Switched off")

    print("[S1] 60-degree meridian slit (0.24 mm wide, > 4 cm long)")
    intact_area = area(P, F)
    arc_mask = (np.abs(P[:, 1]) < 1e-9) & (P[:, 0] > 0) & (np.abs(P[:, 2]) < r * math.sin(math.radians(30.0)))
    arc_verts = np.flatnonzero(arc_mask)
    P_slit = np.concatenate([P.copy(), P[arc_verts].copy()])
    copy_of = {int(v): len(P) + k for k, v in enumerate(arc_verts)}
    P_slit[arc_verts, 1] -= 0.00012
    P_slit[len(P):, 1] += 0.00012
    F_slit = F.copy()
    plus_y = P[F].mean(1)[:, 1] > 0
    for idx in np.flatnonzero(plus_y):
        for c in range(3):
            v = int(F_slit[idx, c])
            if v in copy_of:
                F_slit[idx, c] = copy_of[v]
    slit_glb = build_glb(P_slit, F_slit, r)
    slit_prims_before = glb_mesh.body_primitive_arrays(slit_glb)
    slit_open_before = R.open_edge_count(slit_prims_before[0].positions, slit_prims_before[0].faces)
    check("slit open edges > 0 before", slit_open_before > 0, str(slit_open_before))
    only_fill = R.fill_holes(glb_mesh.body_primitive_arrays(slit_glb), max_hole_m=0.04)
    check("fill_holes alone leaves slit open (> 4 cm)",
          only_fill["filled"] == 0 and len(only_fill["unfilled"]) == 1
          and "larger than the largest hole" in only_fill["unfilled"][0]["reason"], str(only_fill))
    out_slit, rec_slit = R.repair_glb(slit_glb)
    after_slit = glb_mesh.body_primitive_arrays(out_slit)[0]
    check("slits.slit_pairs > 0", rec_slit["slits"]["slit_pairs"] > 0, str(rec_slit["slits"]))
    check("slit closed (open_edges_after 0)",
          rec_slit.get("open_edges_after") == 0 and R.open_edge_count(after_slit.positions, after_slit.faces) == 0,
          str(rec_slit))
    slit_area_err = abs(area(after_slit.positions, after_slit.faces) - intact_area) / intact_area
    check("area within 0.1 % of intact sphere", slit_area_err <= 0.001, f"{slit_area_err * 100:.4f} %")

    print("[S2] real 3 mm hole is not snapped")
    r_fine = 0.007
    P_fine, F_fine = icosphere(r_fine, 4)
    cen_fine = P_fine[F_fine].mean(1)
    polar_fine = np.degrees(np.arccos(np.clip(cen_fine[:, 2] / np.linalg.norm(cen_fine, axis=1), -1, 1)))
    hole_3mm = build_glb(P_fine, F_fine[polar_fine > 12.0], r_fine)
    out_3mm, rec_3mm = R.repair_glb(hole_3mm)
    after_3mm = glb_mesh.body_primitive_arrays(out_3mm)[0]
    check("3 mm hole size ~0.3 cm", 0.25 <= rec_3mm["largest_cm"] <= 0.36, f"{rec_3mm['largest_cm']} cm")
    check("3 mm hole not snapped",
          rec_3mm["slits"]["slit_pairs"] == 0 and rec_3mm["slits"]["slit_vertices"] == 0, str(rec_3mm["slits"]))
    check("3 mm hole filled as before",
          (rec_3mm["holes"], rec_3mm["filled"], rec_3mm["open_edges_after"]) == (1, 1, 0)
          and R.open_edge_count(after_3mm.positions, after_3mm.faces) == 0, str(rec_3mm))

    print("[S3] split normals at a UV seam")
    north = P[F].mean(1)[:, 2] >= 0
    seam_verts = np.intersect1d(np.unique(F[north]), np.unique(F[~north]))
    P_seam = np.concatenate([P.copy(), P[seam_verts].copy()])
    seam_map = {int(v): len(P) + k for k, v in enumerate(seam_verts)}
    F_seam = F.copy()
    for idx in np.flatnonzero(~north):
        for c in range(3):
            v = int(F_seam[idx, c])
            if v in seam_map:
                F_seam[idx, c] = seam_map[v]
    seam_agreed = build_glb(P_seam, F_seam, r)
    out_agreed, rec_agreed = R.repair_glb(seam_agreed)
    check("agreed copies: byte for byte unchanged",
          out_agreed is seam_agreed and out_agreed == seam_agreed and rec_agreed["normals"]["groups_changed"] == 0,
          str(rec_agreed["normals"]))

    def tilt_copies(base_glb, deg):
        prim = glb_mesh.body_primitive_arrays(base_glb)[0]
        N = prim.attributes["NORMAL"].copy()
        n_orig = N[len(P):]
        axis = np.array([0.0, 0.0, 1.0])
        perp = np.cross(n_orig, axis)
        perp /= np.maximum(np.linalg.norm(perp, axis=1, keepdims=True), 1e-30)
        rad = math.radians(deg)
        N[len(P):] = n_orig * math.cos(rad) + perp * math.sin(rad)
        prim.attributes["NORMAL"] = N
        return glb_mesh.rewrite_body_primitives(base_glb, {0: prim})

    seam_sub1 = tilt_copies(seam_agreed, 0.5)
    out_sub1, rec_sub1 = R.repair_glb(seam_sub1)
    check("copies within 1 deg: byte for byte unchanged",
          out_sub1 is seam_sub1 and out_sub1 == seam_sub1 and rec_sub1["normals"]["groups_changed"] == 0,
          str(rec_sub1["normals"]))

    seam_20 = tilt_copies(seam_agreed, 20.0)
    out_20, rec_20 = R.repair_glb(seam_20)
    after_20 = glb_mesh.body_primitive_arrays(out_20)
    diff_after = max_split_normal_deg(after_20, R.WELD_M)
    check("20-deg split normals unified",
          rec_20["normals"]["groups_changed"] == len(seam_verts)
          and abs(rec_20["normals"]["max_deg_before"] - 20.0) < 0.1,
          str(rec_20["normals"]))
    check("every copy pair differs by <= 1 deg after repair", diff_after <= 1.0, f"{diff_after:.4f} deg")
    # a fold: copies 120 deg apart (> SPLIT_NORMAL_FOLD_DEG 90) are two sheets, not one point — kept as they are
    fold_prims = glb_mesh.body_primitive_arrays(tilt_copies(seam_agreed, 120.0))
    fold_before = fold_prims[0].attributes["NORMAL"].copy()
    rep_fold = R.unify_split_normals(fold_prims)
    check("120-deg copies (a fold) keep their normals",
          rep_fold["groups_changed"] == 0 and np.array_equal(fold_prims[0].attributes["NORMAL"], fold_before),
          str(rep_fold))

    print("[7] settings")
    check("defaults", R.validated_settings(None) == {"enabled": True, "max_hole_cm": 4.0})
    for bad in ({"max_hole_cm": 0.4}, {"max_hole_cm": 21}, {"max_hole_cm": "3"}, {"other": 1}, {"enabled": 1}):
        try:
            R.validated_settings(bad)
            check(f"refuses {bad}", False)
        except ValueError:
            check(f"refuses {bad}", True)
    a = R.settings_fingerprint({})
    check("fingerprint follows max_hole_cm", a != R.settings_fingerprint({"max_hole_cm": 6}))
    R.VERSION += 1
    check("fingerprint follows VERSION", a != R.settings_fingerprint({}))
    R.VERSION -= 1

    print("[8] model3d")
    from app.core import model3d
    options = {"mesh_repair": R.validated_settings(None)}
    model3d.get_model3d_options = lambda name: options
    meta = {"base": True, "rig": "mixamo"}
    repaired = model3d._repaired_base("Demo", one, meta)
    record = meta.get("mesh_repair") or {}
    check("base repaired", repaired != one and record.get("filled") == 1
          and record.get("version") == R.VERSION and record.get("settings") == R.settings_fingerprint({}), str(record))
    outfit = {"rig": "mixamo"}
    check("outfit untouched", model3d._repaired_base("Demo", one, outfit) is one and "mesh_repair" not in outfit)
    path = root / "base.glb"
    check("due without a record", model3d._mesh_repair_due("Demo", path, {"base": True, "rig": "mixamo"}))
    check("not due with it", not model3d._mesh_repair_due("Demo", path, meta))
    options["mesh_repair"] = R.validated_settings({"max_hole_cm": 6})
    check("due after a saved setting", model3d._mesh_repair_due("Demo", path, meta))

    if os.environ.get("RUN_BASE_MESH_REPAIR_REAL") == "1":
        print("[9] real data (copies)")
        stages = Path(os.environ.get("A34_STAGES", ""))
        s0, s4 = stages / "s0_mesher.glb", stages / "s4_prerig_normalized.glb"
        if not s0.is_file() or not s4.is_file():
            check("stage copies present", False, str(stages))
        else:
            blob = s0.read_bytes()
            out, rec = R.repair_glb(blob)
            check("mesher output closed: same bytes", out is blob and rec["holes"] == 0, str(rec))
            blob = s4.read_bytes()
            before = R.open_edge_count(*R._concat(glb_mesh.body_primitive_arrays(blob)))
            out, rec = R.repair_glb(blob)
            check("rigged source: 3 holes filled", (rec["holes"], rec["filled"], rec["faces_added"],
                                                    rec["vertices_added"]) == (3, 3, 3, 0), str(rec))
            check("largest <= 0.2 cm", rec["largest_cm"] <= 0.2, str(rec["largest_cm"]))
            check("open edges 7 -> 0", (before, rec["open_edges_after"]) == (7, 0), f"{before} -> {rec['open_edges_after']}")
    else:
        print("[9] real data skipped (RUN_BASE_MESH_REPAIR_REAL=1 A34_STAGES=<dir>)")

    slits_path = os.environ.get("RUN_BASE_MESH_REPAIR_SLITS")
    if slits_path:
        print("[9b] real data slits (RUN_BASE_MESH_REPAIR_SLITS)")
        blob = Path(slits_path).read_bytes()
        before = R.open_edge_count(*R._concat(glb_mesh.body_primitive_arrays(blob)))
        out, rec = R.repair_glb(blob)
        after_prims = glb_mesh.body_primitive_arrays(out)
        after_open = R.open_edge_count(*R._concat(after_prims))
        max_deg_after = max_split_normal_deg(after_prims, R.WELD_M)
        print(f"       open edges: {before} -> {after_open}")
        print(f"       max split-normal difference after: {max_deg_after:.3f} deg")
        check("open_edges_after <= open_edges_before", after_open <= before, f"{before} -> {after_open}")
    else:
        print("[9b] real data slits skipped (RUN_BASE_MESH_REPAIR_SLITS=<path to a glb>)")

    tmp.cleanup()
    print()
    if FAILS:
        print(f"FAILED ({len(FAILS)}): " + ", ".join(FAILS))
        return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
