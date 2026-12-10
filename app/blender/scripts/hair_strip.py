"""Blender worker script for bald base-body hair stripping (dump & apply modes).

Runs inside Blender's bundled Python (stdlib + bpy/bmesh/mathutils + numpy only;
never imports scipy or PIL).

Modes (``params["mode"]``):
- ``"dump"``: imports ``inputs["glb"]``, welds each mesh object at ``1e-6`` in world
  space, triangulates, and writes concatenated ``V.npy`` and ``F.npy``.
- ``"apply"``: imports ``inputs["glb"]`` with the exact same object order and ``1e-6``
  weld/triangulate so vertex indices match ``dump`` 1:1; diffuses ``newpos.npy`` root
  displacements over ``falloff_rings`` rings; deletes ``delete.npy`` braid vertices
  grown by ``grow_rings`` rings plus concavity closing; drops disconnected pieces only
  when more than half of their vertices were detected hair (``hair.npy``) so separate
  eye/teeth shells survive; cleans non-manifold border spikes/bow-ties; closes each
  hole by constrained 2D Delaunay on its best-fit plane with hexagonal interior points;
  runs uniform bi-Laplacian fairing and projects head-zone patch vertices onto
  ``ellipsoid.json``; transfers UVs from an untouched copy via ``DATA_TRANSFER``
  (``POLYINTERP_NEAREST``) while preserving materials/textures; exports ``model.glb``.
"""
import json
import sys
from collections import Counter
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).parent)
sys.path.insert(0, _SCRIPTS_DIR)
import _common  # noqa: E402
sys.path.remove(_SCRIPTS_DIR)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402
from mathutils.geometry import delaunay_2d_cdt  # noqa: E402

WELD_DIST = 1e-6
#: A loose piece cut off by the braid deletion is dropped while it is smaller than this share of the largest piece.
SEVERED_SHARE = 0.05


def _mesh_objects():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def _welded_bmesh(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=WELD_DIST)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    return bm


def _inside_polygon(poly: np.ndarray, pts: np.ndarray) -> np.ndarray:
    x, y = pts[:, 0], pts[:, 1]
    res = np.zeros(len(pts), dtype=bool)
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        cross = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi)
        res ^= cross
        j = i
    return res


def _run_dump(args):
    src = args["inputs"].get("glb")
    if not src:
        raise ValueError("missing input 'glb'")
    _common.reset_scene()
    _common.import_model(src)
    objs = _mesh_objects()
    if not objs:
        raise ValueError("GLB contains no mesh objects")

    _common.progress("dump")
    vs = []
    fs = []
    off = 0
    for obj in objs:
        bm = _welded_bmesh(obj)
        v_arr = np.array([v.co[:] for v in bm.verts], dtype=np.float64).reshape(-1, 3)
        f_arr = np.array([[v.index for v in f.verts] for f in bm.faces], dtype=np.int64).reshape(-1, 3)
        bm.free()
        vs.append(v_arr)
        fs.append(f_arr + off)
        off += len(v_arr)

    v_all = np.concatenate(vs, axis=0) if vs else np.zeros((0, 3), dtype=np.float64)
    f_all = np.concatenate(fs, axis=0) if fs else np.zeros((0, 3), dtype=np.int64)
    out_dir = Path(args["out_dir"])
    v_path = out_dir / "V.npy"
    f_path = out_dir / "F.npy"
    np.save(v_path, v_all)
    np.save(f_path, f_all)
    return (
        {"verts": int(len(v_all)), "faces": int(len(f_all)), "objects": len(objs)},
        {"V": str(v_path), "F": str(f_path)},
    )


def _apply_to_object(obj, bm, del_sub, pos_sub, hair_sub, ellipsoid, *, grow_rings: int, falloff_rings: int,
                     head_zr: float):
    """Apply root displacement, braid deletion, hole filling, fairing, and UV transfer on one mesh object."""
    orig_world = obj.matrix_world.copy()
    src_copy = obj.copy()
    src_copy.data = obj.data.copy()
    bpy.context.scene.collection.objects.link(src_copy)
    src_copy.parent = None
    src_copy.matrix_world = orig_world

    # Tag detected hair vertices before deletion so loose eye/teeth shells are distinguishable from severed hair.
    hair_layer = bm.verts.layers.int.new("_av_hair")
    for i, v in enumerate(bm.verts):
        v[hair_layer] = 1 if hair_sub[i] else 0

    # 1. Grow braid delete set (topology-only) first so deleted mid-air braid vertices never anchor the skull falloff.
    del_set = {int(i) for i in np.nonzero(del_sub)[0]}
    if del_set:
        for _ in range(grow_rings):
            del_set |= {e.other_vert(bm.verts[i]).index for i in list(del_set) for e in bm.verts[i].link_edges}
        for _ in range(6):
            add = set()
            for i in del_set:
                for e in bm.verts[i].link_edges:
                    w = e.other_vert(bm.verts[i])
                    if w.index in del_set or w.index in add:
                        continue
                    nb = [x.other_vert(w).index for x in w.link_edges]
                    if nb and sum(1 for j in nb if j in del_set) * 2 >= len(nb):
                        add.add(w.index)
            if not add:
                break
            del_set |= add
    del_verts = {bm.verts[i] for i in del_set}

    # 2. Smoothly diffuse root displacements across falloff_rings on the surviving mesh so no seam forms on the skull.
    moved = {}
    for idx in np.nonzero(~np.isnan(pos_sub[:, 0]))[0]:
        v = bm.verts[int(idx)]
        if v not in del_verts:
            moved[v] = np.array(pos_sub[int(idx)], dtype=np.float64) - np.array(v.co[:], dtype=np.float64)

    if moved:
        band = set(moved)
        rings = []
        for _ in range(falloff_rings):
            nxt = {
                e.other_vert(v)
                for v in band
                for e in v.link_edges
                if e.other_vert(v) not in del_verts
            } - band
            if not nxt:
                break
            rings.append(nxt)
            band |= nxt
        outer = rings[-1] if len(rings) == falloff_rings else set()
        disp = {v: moved.get(v, np.zeros(3, dtype=np.float64)) for v in band}
        for v in outer:
            disp[v] = np.zeros(3, dtype=np.float64)
        inner = [v for v in band if v not in outer]
        for _ in range(60):
            upd = {}
            for v in inner:
                nb = [disp[e.other_vert(v)] for e in v.link_edges if e.other_vert(v) in disp]
                if not nb:
                    upd[v] = disp[v]
                    continue
                mean_nb = sum(nb) / len(nb)
                upd[v] = 0.5 * disp[v] + 0.5 * mean_nb if v not in moved else 0.8 * moved[v] + 0.2 * mean_nb
            disp.update(upd)
        for v in inner:
            v.co = v.co + Vector(disp[v])

    # Tag the vertices around the cut: a small loose piece holding one of them was severed by the cut (a skin flap
    # where a braid lay on the chest or a shoulder) and goes; a separate eye or teeth shell never touches the cut.
    cut_layer = bm.verts.layers.int.new("_av_cut")
    for i in del_set:
        for e in bm.verts[i].link_edges:
            w = e.other_vert(bm.verts[i])
            if w.index not in del_set:
                w[cut_layer] = 1

    # 3. Delete the grown braid vertex set.
    deleted_count = 0
    if del_set:
        deleted_count += len(del_set)
        bmesh.ops.delete(bm, geom=[bm.verts[i] for i in del_set], context="VERTS")

    # 4. Drop a disconnected component when more than half of its vertices were detected hair, or when it is a small
    #    piece (under SEVERED_SHARE of the largest) that was cut off by the deletion (holds a vertex tagged at the cut).
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    seen_comp = set()
    comps = []
    for v in bm.verts:
        if v.index in seen_comp:
            continue
        stack = [v]
        comp = []
        seen_comp.add(v.index)
        while stack:
            a = stack.pop()
            comp.append(a)
            for e in a.link_edges:
                b = e.other_vert(a)
                if b.index not in seen_comp:
                    seen_comp.add(b.index)
                    stack.append(b)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    drop_verts = []
    largest = len(comps[0]) if comps else 0
    for k, comp in enumerate(comps):
        hair_in_comp = sum(v[hair_layer] for v in comp)
        severed = k > 0 and len(comp) < SEVERED_SHARE * largest and any(v[cut_layer] for v in comp)
        if hair_in_comp * 2 > len(comp) or severed:
            drop_verts.extend(comp)
    if drop_verts:
        deleted_count += len(drop_verts)
        bmesh.ops.delete(bm, geom=drop_verts, context="VERTS")
    bm.verts.layers.int.remove(hair_layer)
    bm.verts.layers.int.remove(cut_layer)

    # 4. Clean non-manifold border artefacts (single-face tabs, bow-tie vertices, spike faces, loose verts).
    for _ in range(20):
        bad = {v for v in bm.verts if v.is_boundary and len(v.link_faces) <= 1}
        bad |= {v for v in bm.verts if sum(1 for e in v.link_edges if e.is_boundary) > 2}
        spikes = [f for f in bm.faces if sum(1 for e in f.edges if e.is_boundary) >= 2]
        if not bad and not spikes:
            break
        if spikes:
            bmesh.ops.delete(bm, geom=spikes, context="FACES_ONLY")
        bad_valid = [v for v in bad if v.is_valid]
        if bad_valid:
            deleted_count += len(bad_valid)
            bmesh.ops.delete(bm, geom=bad_valid, context="VERTS")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")

    if not bm.faces or not bm.edges:
        bm.free()
        copy_mesh = src_copy.data
        bpy.data.objects.remove(src_copy, do_unlink=True)
        bpy.data.meshes.remove(copy_mesh, do_unlink=True)
        return {"deleted": deleted_count, "moved": len(moved), "loops": 0, "patch_verts": 0, "empty": True}

    # 5. Extract closed boundary loops and fill each hole with constrained Delaunay triangulation.
    edges_len = np.array([e.calc_length() for e in bm.edges], dtype=np.float64)
    target = max(float(np.median(edges_len)), 1e-5)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    n0 = len(bm.verts)

    bedges = [e for e in bm.edges if e.is_boundary]
    nbr = {}
    for e in bedges:
        a, b = e.verts
        nbr.setdefault(a, []).append(b)
        nbr.setdefault(b, []).append(a)
    loops = []
    seen_loop = set()
    for s in list(nbr):
        if s in seen_loop or len(nbr[s]) != 2:
            continue
        loop = [s]
        seen_loop.add(s)
        prev = None
        cur = s
        closed = False
        while True:
            nx = [w for w in nbr[cur] if w is not prev and len(nbr[w]) == 2]
            if len(loop) >= 3 and any(w is s for w in nx):
                closed = True
                break
            nx = [w for w in nx if w not in seen_loop]
            if not nx:
                break
            prev, cur = cur, nx[0]
            loop.append(cur)
            seen_loop.add(cur)
        if closed and len(loop) >= 3:
            loops.append(loop)

    filled_loops = 0
    for loop in loops:
        if len(loop) > 2000:
            continue
        filled_loops += 1
        adj_mats = [f.material_index for v in loop for f in v.link_faces]
        mat_idx = Counter(adj_mats).most_common(1)[0][0] if adj_mats else 0

        B = np.array([v.co[:] for v in loop], dtype=np.float64)
        c = B.mean(axis=0)
        _, _, wt = np.linalg.svd(B - c, full_matrices=False)
        ax1, ax2 = wt[0], wt[1]
        P2 = np.c_[(B - c) @ ax1, (B - c) @ ax2]
        lo, hi = P2.min(axis=0), P2.max(axis=0)
        h = target
        gx = np.arange(lo[0], hi[0], h)
        gy = np.arange(lo[1], hi[1], h * 0.8660254)
        if len(gx) and len(gy):
            G = np.array(
                [(x + (0.5 * h if k % 2 else 0.0), y) for k, y in enumerate(gy) for x in gx],
                dtype=np.float64,
            )
        else:
            G = np.zeros((0, 2), dtype=np.float64)
        if len(G):
            G = G[_inside_polygon(P2, G)]
            if len(G):
                dmin = np.min(np.linalg.norm(G[:, None, :] - P2[None, :, :], axis=2), axis=1)
                G = G[dmin > 0.6 * h]
        pts_2d = np.vstack([P2, G]) if len(G) else P2
        allp = [Vector((float(p[0]), float(p[1]))) for p in pts_2d]
        nb_len = len(P2)
        cons = [(i, (i + 1) % nb_len) for i in range(nb_len)]
        ov, _oe, of, orig_v, *_ = delaunay_2d_cdt(allp, cons, [], 0, 1e-9)
        vmap = {k: ol[0] for k, ol in enumerate(orig_v) if ol}
        newv = {}

        def bv(k_idx):
            orig_i = vmap.get(k_idx)
            if orig_i is not None and orig_i < nb_len:
                return loop[orig_i]
            if k_idx not in newv:
                pt = ov[k_idx]
                newv[k_idx] = bm.verts.new(Vector(c + float(pt[0]) * ax1 + float(pt[1]) * ax2))
            return newv[k_idx]

        PP = np.array([[float(p[0]), float(p[1])] for p in ov], dtype=np.float64)
        for f_tri in of:
            tri_cen = PP[list(f_tri)].mean(axis=0)
            if not _inside_polygon(P2, tri_cen[None, :])[0]:
                continue
            vs = [bv(k_idx) for k_idx in f_tri]
            if len(set(vs)) < 3:
                continue
            try:
                nf = bm.faces.new(vs)
                nf.material_index = mat_idx
            except ValueError:
                pass

    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    free = [v for v in bm.verts if v.index >= n0]

    # 6. Uniform bi-Laplacian fairing (L^2 x = 0) of interior patch vertices + cranium ellipsoid projection.
    if free:
        n_all = len(bm.verts)
        P_all = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
        E_all = np.array([(e.verts[0].index, e.verts[1].index) for e in bm.edges], dtype=np.int64)
        deg = np.bincount(E_all.ravel(), minlength=n_all).astype(np.float64)

        def lap(X_arr: np.ndarray) -> np.ndarray:
            acc = np.zeros_like(X_arr)
            for col in range(X_arr.shape[1]):
                acc[:, col] = (
                    np.bincount(E_all[:, 0], weights=X_arr[E_all[:, 1], col], minlength=n_all)
                    + np.bincount(E_all[:, 1], weights=X_arr[E_all[:, 0], col], minlength=n_all)
                )
            return acc / np.maximum(deg, 1.0)[:, None] - X_arr

        fi = np.array([v.index for v in free], dtype=np.int64)
        mask = np.zeros(n_all, dtype=bool)
        mask[fi] = True

        def bilap_free(x_sub: np.ndarray) -> np.ndarray:
            X_full = np.zeros((n_all, 3), dtype=np.float64)
            X_full[mask] = x_sub
            return lap(lap(X_full))[mask]

        rhs = -lap(lap(np.where(mask[:, None], 0.0, P_all)))[mask]
        x = P_all[mask].copy()
        r = rhs - bilap_free(x)
        p_cg = r.copy()
        rs = float((r * r).sum())
        if rs >= 1e-14:
            for _ in range(3000):
                Ap = bilap_free(p_cg)
                denom = float((p_cg * Ap).sum())
                if abs(denom) < 1e-30:
                    break
                alpha = rs / denom
                x += alpha * p_cg
                r -= alpha * Ap
                rn = float((r * r).sum())
                if rn < 1e-14:
                    break
                p_cg = r + (rn / max(rs, 1e-30)) * p_cg
                rs = rn
        for v, coord in zip(free, x):
            v.co = Vector(coord)

        if ellipsoid is not None:
            cen = np.array(ellipsoid["cen"], dtype=np.float64)
            rad = np.array(ellipsoid["rad"], dtype=np.float64)
            zcut = float(ellipsoid["zmin"]) + head_zr * float(ellipsoid["Hm"])
            proj = []
            for v in free:
                pt = np.array(v.co[:], dtype=np.float64)
                if pt[2] > zcut:
                    q = (pt - cen) / rad
                    qn = float(np.linalg.norm(q))
                    if qn > 1e-9:
                        v.co = Vector(cen + (q / qn) * rad)
                        proj.append(v)
            if proj:
                ring = set(proj)
                for _ in range(2):
                    ring |= {e.other_vert(v) for v in list(ring) for e in v.link_edges}
                for _ in range(15):
                    upd = {
                        v: v.co.lerp(
                            sum((e.other_vert(v).co for e in v.link_edges), Vector((0.0, 0.0, 0.0)))
                            / len(v.link_edges),
                            0.5,
                        )
                        for v in ring
                        if not v.is_boundary and len(v.link_edges) > 0
                    }
                    for v, coord in upd.items():
                        v.co = coord

    # 7. Write mesh back in world space and transfer UVs from untouched copy.
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    if obj.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(obj)
    obj.parent = None
    obj.matrix_world = Matrix.Identity(4)
    bpy.context.view_layer.update()

    if src_copy.data.uv_layers:
        if not obj.data.uv_layers:
            obj.data.uv_layers.new(name=src_copy.data.uv_layers[0].name)
        dt = obj.modifiers.new("uv", "DATA_TRANSFER")
        dt.object = src_copy
        dt.use_loop_data = True
        dt.data_types_loops = {"UV"}
        dt.loop_mapping = "POLYINTERP_NEAREST"
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=dt.name)

    copy_mesh = src_copy.data
    bpy.data.objects.remove(src_copy, do_unlink=True)
    bpy.data.meshes.remove(copy_mesh, do_unlink=True)
    return {
        "deleted": int(deleted_count),
        "moved": int(len(moved)),
        "loops": int(filled_loops),
        "patch_verts": int(len(free)),
        "empty": False,
    }


def _run_apply(args):
    inputs = args["inputs"]
    params = args.get("params") or {}
    src = inputs.get("glb")
    del_path = inputs.get("delete")
    pos_path = inputs.get("newpos")
    ell_path = inputs.get("ellipsoid")
    hair_path = inputs.get("hair")
    if not src or not del_path or not pos_path:
        raise ValueError("apply mode requires 'glb', 'delete', and 'newpos' inputs")

    delete_mask = np.asarray(np.load(del_path), dtype=bool)
    newpos = np.asarray(np.load(pos_path), dtype=np.float64)
    if hair_path:
        hair_mask = np.asarray(np.load(hair_path), dtype=bool)
    else:
        hair_mask = delete_mask | ~np.isnan(newpos[:, 0])
    ellipsoid = json.loads(Path(ell_path).read_text(encoding="utf-8")) if ell_path else None

    grow_rings = int(params.get("grow_rings", 4))
    falloff_rings = int(params.get("falloff_rings", 6))
    head_zr = float(params.get("head_zr", 0.86))

    _common.reset_scene()
    _common.import_model(src)
    objs = _mesh_objects()
    if not objs:
        raise ValueError("GLB contains no mesh objects")

    bms = [(obj, _welded_bmesh(obj)) for obj in objs]
    total_verts = sum(len(bm.verts) for _, bm in bms)
    if total_verts != len(delete_mask) or len(newpos) != total_verts or len(hair_mask) != total_verts:
        for _, bm in bms:
            bm.free()
        raise ValueError(
            f"Welded vertex count {total_verts} does not match mask length {len(delete_mask)}"
        )

    _common.progress("hair_strip")
    totals = {"deleted": 0, "moved": 0, "loops": 0, "patch_verts": 0}
    empty_objs = []
    off = 0
    for obj, bm in bms:
        n_obj = len(bm.verts)
        del_sub = delete_mask[off:off + n_obj]
        pos_sub = newpos[off:off + n_obj]
        hair_sub = hair_mask[off:off + n_obj]
        off += n_obj

        has_moves = bool((~np.isnan(pos_sub[:, 0])).any())
        if not del_sub.any() and not has_moves and not hair_sub.any():
            bm.free()
            continue

        stats = _apply_to_object(
            obj,
            bm,
            del_sub,
            pos_sub,
            hair_sub,
            ellipsoid,
            grow_rings=grow_rings,
            falloff_rings=falloff_rings,
            head_zr=head_zr,
        )
        for key in totals:
            totals[key] += stats[key]
        if stats["empty"]:
            empty_objs.append(obj)

    for obj in empty_objs:
        if len(_mesh_objects()) > 1:
            mesh_data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh_data, do_unlink=True)

    out_path = Path(args["out_dir"]) / "model.glb"
    bpy.ops.export_scene.gltf(filepath=str(out_path), export_format="GLB")
    return totals, {"glb": str(out_path)}


def run(args):
    mode = str((args.get("params") or {}).get("mode") or "").strip()
    if mode == "dump":
        return _run_dump(args)
    if mode == "apply":
        return _run_apply(args)
    raise ValueError(f"unknown hair_strip mode: {mode!r}")


_common.main(run)
