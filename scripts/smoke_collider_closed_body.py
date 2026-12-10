"""Smoke: closing open boundary loops on the body copy prevents the 5 mm voxel collider from leaking (close_body_holes).

Usage:
    ./.venv/bin/python scripts/smoke_collider_closed_body.py

Skips cleanly (exit 0) when no usable Blender (5.2 <= version < 6.0, ``app.blender.runner.find_executable``) is
installed. Runs a procedural probe headless inside Blender (``-b --factory-startup``) with no external files.

Hand-derived geometry and expected bounds:
  Body fixture: closed UV sphere of radius R = 0.20 m, U = 48 meridians x V = 24 latitude rings (1 152 faces,
    sphere surface area A = 4 * pi * R^2 = 4 * pi * 0.04 = 0.502655 m^2; inscribed polyhedron ~0.5005 m^2).
    Latitude arc step ds_v = pi * R / V = 0.62832 / 24 = 26.18 mm; mid-latitude meridian step ds_u in [19.9, 26.2] mm.
    OpenVDB's ``meshToLevelSet`` uses a 3-voxel narrow band each side of every polygon (2 * 3 * 5 mm = 30 mm across a
    hole on a clean outward-wound single sheet; on real generated bodies mixed windings or hole clusters let smaller
    individual holes leak too). Removing 12 disjoint patches of 2-3 adjacent faces each (six 2-face + six 3-face = 30
    faces removed, hole spans ~26-52 mm > 30 mm) therefore lets OpenVDB's flood fill leak into the interior unless the
    boundary loops are closed first. Four interior edges are also split and shifted by 0.02 mm (< ``BODY_WELD_M =
    1e-4`` = 0.1 mm) so ``remove_doubles`` must weld the seam split before ``holes_fill`` (84 boundary edges before
    closing = 76 around the 12 holes + 8 along the 4-edge split seam).

  [1] ``close_body_holes`` welds the 0.02 mm seam split (4 edges -> 0 boundary edges) and fills each of the 12 open
      hole loops with 1 polygon: returns 12 (> 0), and leaves 0 boundary edges afterwards.
  [2] Voxel remesh at ``COLLIDER_VOXEL_M = 0.005`` m:
      Voxel cell face area v^2 = (0.005)^2 = 2.5e-5 m^2 -> A / v^2 = 0.502655 / 2.5e-5 = 20 106.
      Stepping a smooth closed surface onto axis-aligned voxel faces multiplies area by the sphere-averaged L1 norm of
      a unit normal, <|n_x| + |n_y| + |n_z|>_{S^2} = 3 / 2 = 1.5:
          N_expected = 1.5 * (4 * pi * R^2) / v^2 = 1.5 * 20 106 = 30 159 quads  (+-10 % band: [27 143, 33 175]).
      Measured (Blender 5.3.1):
        - intact sphere remesh:                   30 054 faces (0.35 % below 30 159);
        - holed sphere WITHOUT close_body_holes:      24 raw faces (19 after _drop_inner_walls) — leaked fragment;
        - holed sphere WITH close_body_holes:     30 056 faces (+2 faces = +0.01 % vs intact, well within 10 %).
  [3] Open garment surfaces (an open cylinder "skirt" with 32 segments, uncapped -> 32 + 32 = 64 boundary edges at
      waist and hem) must keep their openings:
      - joining the open cylinder AFTER ``close_body_holes`` leaves its 64 boundary edges untouched (0 + 64 = 64;
        closing after joining caps both ends to 0);
      - in ``rest_collider(holed_body, extra=[skirt])``, ``_join_extra`` receives ``col`` already closed (0 boundary
        edges) while ``skirt`` still has 64 boundary edges, and ``COLLIDER_HOLES`` records [12] for the build;
      - in every body-copy collider function of ``garment_template_drape.py`` (``drop_outer_shells``,
        ``skinned_collider``, ``rest_collider``, ``drape``), ``close_body_holes(`` precedes the first
        ``_join_extra(`` / ``_join_body_collider(`` / ``_remesh(``, and ``garment_template_build.py`` records
        ``"collider_holes": list(gd.COLLIDER_HOLES)``.
"""
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DRAPE_PY = ROOT / "app" / "blender" / "scripts" / "garment_template_drape.py"
BUILD_PY = ROOT / "app" / "blender" / "scripts" / "garment_template_build.py"

BLENDER_PROBE = r'''
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
scripts_dir, out_path = argv[0], argv[1]
sys.path.insert(0, scripts_dir)
import garment_template_drape as gd  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)


def boundary_edges(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    n = sum(1 for e in bm.edges if e.is_boundary)
    bm.free()
    return n


def make_sphere(name, radius=0.20, u_seg=48, v_seg=24):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u_seg, v_segments=v_seg, radius=radius)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def cut_holes_and_seam(obj):
    """Delete 12 disjoint patches of 2-3 faces each (~26-52 mm wide) + split 4 interior edges by 0.02 mm (< 0.1 mm)."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    # 12 target directions well separated over the sphere (avoiding poles and x > 0, y ~ 0 seam)
    dirs = []
    for k in range(12):
        z = -0.65 + 1.30 * (k / 11.0)
        r = math.sqrt(max(0.0, 1.0 - z * z))
        phi = 0.7 + k * 2.39996323  # golden-angle spread
        dirs.append((r * math.cos(phi), r * math.sin(phi), z))
    used_verts = set()
    to_delete = []
    patches = []
    for idx, (dx, dy, dz) in enumerate(dirs):
        target = (dx * 0.20, dy * 0.20, dz * 0.20)
        # nearest face not touching any already-used vertex
        candidates = sorted(
            bm.faces,
            key=lambda f: (f.calc_center_median().x - target[0]) ** 2
            + (f.calc_center_median().y - target[1]) ** 2
            + (f.calc_center_median().z - target[2]) ** 2,
        )
        seed = next(f for f in candidates if not any(v.index in used_verts for v in f.verts))
        want = 2 if idx % 2 == 0 else 3
        patch = [seed]
        for e in seed.edges:
            if len(patch) >= want:
                break
            for nb in e.link_faces:
                if nb not in patch and len(nb.verts) == 4 and not any(v.index in used_verts for v in nb.verts):
                    patch.append(nb)
                    break
        for f in patch:
            to_delete.append(f)
            for v in f.verts:
                used_verts.add(v.index)
                for e in v.link_edges:
                    for v2 in e.verts:
                        used_verts.add(v2.index)
        patches.append(len(patch))
    bmesh.ops.delete(bm, geom=to_delete, context="FACES")

    # Also split a short clean edge run (4 interior edges far from holes) by 0.02 mm (< BODY_WELD_M = 1e-4)
    bm.edges.ensure_lookup_table()
    seam_edges = []
    for e in bm.edges:
        if not e.is_boundary and all(v.index not in used_verts for v in e.verts):
            seam_edges.append(e)
            for v in e.verts:
                used_verts.add(v.index)
            if len(seam_edges) == 4:
                break
    if seam_edges:
        bmesh.ops.split_edges(bm, edges=seam_edges)
        for v in bm.verts:
            if any(e.is_boundary for e in v.link_edges) and v.index not in used_verts:
                v.co.x += 2e-5  # 0.02 mm <= 0.1 mm weld threshold

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return patches


def voxel_remesh_faces(src, close_first, segs):
    c = bpy.data.objects.new("remesh_probe", src.data.copy())
    bpy.context.scene.collection.objects.link(c)
    added = gd.close_body_holes(c) if close_first else 0
    bnd_after_close = boundary_edges(c)
    vox = c.modifiers.new("vox", "REMESH")
    vox.mode = "VOXEL"
    vox.voxel_size = gd.COLLIDER_VOXEL_M
    bpy.context.view_layer.objects.active = c
    bpy.ops.object.modifier_apply(modifier=vox.name)
    raw_vox_faces = len(c.data.polygons)
    dropped_inner = gd._drop_inner_walls(c, segs) if len(segs) else 0
    after_inner_faces = len(c.data.polygons)
    bpy.data.objects.remove(c)
    return {
        "added": added,
        "bnd_after_close": bnd_after_close,
        "raw_vox_faces": raw_vox_faces,
        "dropped_inner": dropped_inner,
        "after_inner_faces": after_inner_faces,
    }


def make_open_skirt(name, radius=0.24, depth=0.20, segs=32):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=False, cap_tris=False, segments=segs, radius1=radius, radius2=radius, depth=depth)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


intact = make_sphere("intact")
holed = make_sphere("holed")
patches = cut_holes_and_seam(holed)
bnd_holed = boundary_edges(holed)

# Core axis segment inside the sphere (as core_segments provides on a rigged body)
segs = np.array([[[-0.0, 0.0, -0.10], [0.0, 0.0, 0.10]]], float)

# [1] Direct close_body_holes check on a copy of holed
probe1 = bpy.data.objects.new("probe1", holed.data.copy())
bpy.context.scene.collection.objects.link(probe1)
added1 = gd.close_body_holes(probe1)
bnd1 = boundary_edges(probe1)

# [2] Voxel remesh at COLLIDER_VOXEL_M = 0.005: intact vs holed-unclosed vs holed-closed
rem_intact = voxel_remesh_faces(intact, close_first=False, segs=segs)
rem_open = voxel_remesh_faces(holed, close_first=False, segs=segs)
rem_closed = voxel_remesh_faces(holed, close_first=True, segs=segs)

# [3a] Joining an open cylinder ("skirt") AFTER closing keeps its boundary edges
skirt = make_open_skirt("skirt", segs=32)
skirt_bnd = boundary_edges(skirt)
bm = bmesh.new()
bm.from_mesh(probe1.data)
bm.from_mesh(skirt.data)
bm.to_mesh(probe1.data)
bm.free()
probe1.data.update()
bnd_joined_after_close = boundary_edges(probe1)

# Counter-check: if close_body_holes were run AFTER joining the skirt, the skirt's openings would be capped to 0
gd.close_body_holes(probe1)
bnd_if_closed_after_join = boundary_edges(probe1)
bpy.data.objects.remove(probe1)

# [3b] Live order check through rest_collider(holed, extra=[skirt])
bpy.context.view_layer.update()
gd.COLLIDER_HOLES.clear()
order_log = []
orig_join_extra = gd._join_extra


def spy_join_extra(col, ex, dg, **kw):
    order_log.append({"col_bnd_at_join_extra": boundary_edges(col), "extra_bnd": boundary_edges(ex)})
    return orig_join_extra(col, ex, dg, **kw)


gd._join_extra = spy_join_extra
try:
    rcol, _rtree = gd.rest_collider(holed, extra=[skirt])
finally:
    gd._join_extra = orig_join_extra
bpy.data.objects.remove(rcol)

out = {
    "patches": patches,
    "bnd_holed": bnd_holed,
    "c1_added": added1,
    "c1_bnd_after": bnd1,
    "rem_intact": rem_intact,
    "rem_open": rem_open,
    "rem_closed": rem_closed,
    "skirt_bnd": skirt_bnd,
    "bnd_joined_after_close": bnd_joined_after_close,
    "bnd_if_closed_after_join": bnd_if_closed_after_join,
    "rest_collider_order": order_log,
    "collider_holes_recorded": list(gd.COLLIDER_HOLES),
}
Path(out_path).write_text(json.dumps(out, indent=2), encoding="utf-8")
'''

FAILS = []


def check(label, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + label + ("" if ok else f"  ({detail})"))
    if not ok:
        FAILS.append(label)


def check_source_order():
    """Verify every body-copy collider function in garment_template_drape.py calls close_body_holes before joining or
    remeshing, and garment_template_build.py exports collider_holes."""
    src = DRAPE_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    after_targets = {"_join_extra", "_join_body_collider", "_remesh"}
    for fname in ("drop_outer_shells", "skinned_collider", "rest_collider", "drape"):
        fn = funcs.get(fname)
        if fn is None:
            check(f"[3] function {fname} present", False, "missing")
            continue
        close_lines = []
        target_lines = []
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                cname = node.func.id if isinstance(node.func, ast.Name) else None
                if cname == "close_body_holes":
                    close_lines.append(node.lineno)
                elif cname in after_targets:
                    target_lines.append((node.lineno, cname))
        ok = bool(close_lines) and bool(target_lines) and min(close_lines) < min(ln for ln, _ in target_lines)
        check(
            f"[3] {fname}: close_body_holes (line {min(close_lines) if close_lines else None}) "
            f"< first join/remesh ({min(target_lines) if target_lines else None})",
            ok,
            (close_lines, target_lines),
        )
    build_src = BUILD_PY.read_text(encoding="utf-8")
    check('[3] garment_template_build records "collider_holes"', '"collider_holes": list(gd.COLLIDER_HOLES)' in build_src)


def main() -> int:
    check_source_order()
    from app.blender import runner
    exe = runner.find_executable()
    if not exe:
        print("SKIP Blender part: no usable Blender found")
        return 1 if FAILS else 0

    scripts_dir = str(ROOT / "app" / "blender" / "scripts")
    with tempfile.TemporaryDirectory(prefix="smoke-closed-body-") as tmp:
        probe_py = Path(tmp) / "probe.py"
        out_json = Path(tmp) / "out.json"
        probe_py.write_text(BLENDER_PROBE, encoding="utf-8")
        proc = subprocess.run(
            [exe, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(probe_py), "--", scripts_dir, str(out_json)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or not out_json.is_file():
            check("Blender probe exited cleanly", False, (proc.stdout + proc.stderr)[-1500:])
            return 1
        r = json.loads(out_json.read_text(encoding="utf-8"))

    print("  measured:", json.dumps(r))
    # [1]
    check(
        f"[1] close_body_holes returns > 0 (got {r['c1_added']}) and leaves 0 boundary edges "
        f"(before: {r['bnd_holed']}, after: {r['c1_bnd_after']})",
        r["c1_added"] > 0 and r["c1_bnd_after"] == 0,
        r,
    )
    # [2]
    f_intact = r["rem_intact"]["raw_vox_faces"]
    f_open_raw = r["rem_open"]["raw_vox_faces"]
    f_open_after = r["rem_open"]["after_inner_faces"]
    f_closed_raw = r["rem_closed"]["raw_vox_faces"]
    f_closed_after = r["rem_closed"]["after_inner_faces"]
    check(
        f"[2] intact sphere remesh ({f_intact}) matches hand-derived 30 159 +- 10 % ([27 143, 33 175])",
        27143 <= f_intact <= 33175,
        f_intact,
    )
    check(
        f"[2] unclosed holed remesh ({f_open_raw} raw / {f_open_after} after _drop_inner_walls) has clearly fewer "
        f"faces than closed ({f_closed_raw} raw / {f_closed_after} after _drop_inner_walls)",
        f_open_raw < 0.75 * f_closed_raw and f_open_after < 0.75 * f_closed_after,
        (r["rem_open"], r["rem_closed"]),
    )
    rel_diff = abs(f_closed_raw - f_intact) / max(1, f_intact)
    check(
        f"[2] closed holed remesh ({f_closed_raw}) within 10 % of intact sphere remesh ({f_intact}; diff {rel_diff:.2%})",
        rel_diff <= 0.10,
        (f_closed_raw, f_intact),
    )
    # [3]
    check(
        f"[3] open skirt joined AFTER close_body_holes keeps all {r['skirt_bnd']} boundary edges "
        f"(got {r['bnd_joined_after_close']}; closing after join would give {r['bnd_if_closed_after_join']})",
        r["skirt_bnd"] == 64 and r["bnd_joined_after_close"] == 64 and r["bnd_if_closed_after_join"] == 0,
        r,
    )
    order = r["rest_collider_order"]
    check(
        f"[3] rest_collider closes body before _join_extra ({order}) and records COLLIDER_HOLES ({r['collider_holes_recorded']})",
        len(order) == 1
        and order[0]["col_bnd_at_join_extra"] == 0
        and order[0]["extra_bnd"] == 64
        and r["collider_holes_recorded"] == [r["c1_added"]],
        r,
    )
    if FAILS:
        print(f"FAILED: {len(FAILS)}")
        return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
