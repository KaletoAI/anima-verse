"""Bake 4096x4096 Albedo + ORM + OpenGL Tangent-Space Normal onto a body template and export Mixamo GLB.

Invoked through ``app.blender.runner.run("template_bake", inputs=..., params=..., out_dir=...)``:

    inputs:
        source    unrigged source character .glb; left out for a body without one (``skin``)
        template  body-template package template.npz
        fit       saved fit artifact .npz (X_posed, X_rest, J_rest, J_rest_tail)
        skin      albedo .png of a body without a source mesh; then also written: ``unrigged.glb`` (the body as it
                  stands in X_posed, no rig) and ``view_front|back|left|right.png`` of it
        atlas     .npy (T, 3, 2): the UV of every triangle corner that ``skin`` is painted on, or that a source is baked
                  into instead of the template's own UVs
    params:
        target_height_m  character profile height in metres (required)
        resolution       square texture resolution in pixels (default 4096)
        threads          optional fixed CPU thread budget for Cycles baking
        view_px          height of the views in pixels (default 1536)
"""

import math
import os
import sys
import time
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).parent)
sys.path.insert(0, _SCRIPTS_DIR)
import _common                                                # noqa: E402
sys.path.remove(_SCRIPTS_DIR)

import bpy                                                    # noqa: E402
import numpy as np                                            # noqa: E402
from mathutils import Matrix, Vector                          # noqa: E402


def _rasterize_uv_mask(uv_loops: np.ndarray, fl: np.ndarray, res: int) -> np.ndarray:
    mask = np.zeros((res, res), dtype=bool)
    tris = uv_loops[fl] * float(res)
    a_pt, b_pt, c_pt = tris[:, 0], tris[:, 1], tris[:, 2]

    lo_x = np.maximum(
        np.floor(np.minimum(np.minimum(a_pt[:, 0], b_pt[:, 0]), c_pt[:, 0]) - 0.5).astype(np.int32),
        0,
    )
    hi_x = np.minimum(
        np.ceil(np.maximum(np.maximum(a_pt[:, 0], b_pt[:, 0]), c_pt[:, 0]) - 0.5).astype(np.int32),
        res - 1,
    )
    lo_y = np.maximum(
        np.floor(np.minimum(np.minimum(a_pt[:, 1], b_pt[:, 1]), c_pt[:, 1]) - 0.5).astype(np.int32),
        0,
    )
    hi_y = np.minimum(
        np.ceil(np.maximum(np.maximum(a_pt[:, 1], b_pt[:, 1]), c_pt[:, 1]) - 0.5).astype(np.int32),
        res - 1,
    )

    for i in range(len(tris)):
        x0, x1 = int(lo_x[i]), int(hi_x[i])
        y0, y1 = int(lo_y[i]), int(hi_y[i])
        if x1 < x0 or y1 < y0:
            continue
        ax, ay = float(a_pt[i, 0]), float(a_pt[i, 1])
        bx, by = float(b_pt[i, 0]), float(b_pt[i, 1])
        cx, cy = float(c_pt[i, 0]), float(c_pt[i, 1])
        v0x, v0y = cx - ax, cy - ay
        v1x, v1y = bx - ax, by - ay
        d00 = v0x * v0x + v0y * v0y
        d01 = v0x * v1x + v0y * v1y
        d11 = v1x * v1x + v1y * v1y
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-12:
            continue
        inv_d = 1.0 / denom
        xs = np.arange(x0, x1 + 1, dtype=np.float64) + 0.5 - ax
        ys = np.arange(y0, y1 + 1, dtype=np.float64) + 0.5 - ay
        d02 = v0x * xs[None, :] + v0y * ys[:, None]
        d12 = v1x * xs[None, :] + v1y * ys[:, None]
        u = (d11 * d02 - d01 * d12) * inv_d
        v = (d00 * d12 - d01 * d02) * inv_d
        inside = (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1.0001)
        mask[y0:y1 + 1, x0:x1 + 1] |= inside
    return mask


def _inpaint_missed_texels(rgb: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    c_pyr = [np.where(valid_mask[..., None], rgb, 0.0).astype(np.float32)]
    w_pyr = [valid_mask.astype(np.float32)]
    while c_pyr[-1].shape[0] > 4:
        c_prev, w_prev = c_pyr[-1], w_pyr[-1]
        c_sum = c_prev[0::2, 0::2] + c_prev[1::2, 0::2] + c_prev[0::2, 1::2] + c_prev[1::2, 1::2]
        w_sum = w_prev[0::2, 0::2] + w_prev[1::2, 0::2] + w_prev[0::2, 1::2] + w_prev[1::2, 1::2]
        has = w_sum > 1e-6
        c_dn = np.where(has[..., None], c_sum / np.maximum(w_sum[..., None], 1e-6), 0.0).astype(np.float32)
        w_dn = np.where(has, 1.0, 0.0).astype(np.float32)
        c_pyr.append(c_dn)
        w_pyr.append(w_dn)

    if float(w_pyr[-1].sum()) > 0.0:
        g_mean = (c_pyr[-1].sum(axis=(0, 1)) / float(w_pyr[-1].sum())).astype(np.float32)
    else:
        g_mean = np.array([0.5, 0.5, 0.5], dtype=np.float32)
    cur = np.where(w_pyr[-1][..., None] > 0.5, c_pyr[-1], g_mean[None, None, :])

    for lvl in range(len(c_pyr) - 2, -1, -1):
        up = np.repeat(np.repeat(cur, 2, axis=0), 2, axis=1)
        pad = np.pad(up, ((1, 1), (1, 1), (0, 0)), mode="edge")
        up_smooth = (
            pad[:-2, :-2] + pad[:-2, 1:-1] + pad[:-2, 2:]
            + pad[1:-1, :-2] + pad[1:-1, 1:-1] + pad[1:-1, 2:]
            + pad[2:, :-2] + pad[2:, 1:-1] + pad[2:, 2:]
        ) * np.float32(1.0 / 9.0)
        cur = np.where(w_pyr[lvl][..., None] > 0.5, c_pyr[lvl], up_smooth)
    return cur


def _setup_emission_albedo(gbody):
    orig_surface_sockets = []
    temp_nodes = []
    for mat in gbody.data.materials:
        if not mat or not mat.node_tree:
            continue
        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if not out_node:
            continue
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            orig_from = (
                out_node.inputs["Surface"].links[0].from_socket
                if out_node.inputs["Surface"].is_linked
                else bsdf.outputs["BSDF"]
            )
            orig_surface_sockets.append((nt, out_node, orig_from))
            em = nt.nodes.new("ShaderNodeEmission")
            em.name = "_tmp_emit_albedo"
            bc = bsdf.inputs["Base Color"]
            if bc.is_linked:
                nt.links.new(bc.links[0].from_socket, em.inputs["Color"])
            else:
                em.inputs["Color"].default_value = bc.default_value
            nt.links.new(em.outputs["Emission"], out_node.inputs["Surface"])
            temp_nodes.append((nt, [em]))
        elif out_node.inputs["Surface"].is_linked:
            orig_surface_sockets.append((nt, out_node, out_node.inputs["Surface"].links[0].from_socket))
    return orig_surface_sockets, temp_nodes


def _setup_emission_orm(gbody):
    has_rough_tex = False
    has_metal_tex = False
    temp_nodes = []
    for mat in gbody.data.materials:
        if not mat or not mat.node_tree:
            continue
        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if not out_node:
            continue
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        comb = nt.nodes.new("ShaderNodeCombineColor")
        comb.mode = "RGB"
        comb.inputs["Red"].default_value = 1.0

        if bsdf is not None:
            r_in = bsdf.inputs["Roughness"]
            if r_in.is_linked:
                nt.links.new(r_in.links[0].from_socket, comb.inputs["Green"])
                has_rough_tex = True
            else:
                comb.inputs["Green"].default_value = float(r_in.default_value)

            m_in = bsdf.inputs["Metallic"]
            if m_in.is_linked:
                nt.links.new(m_in.links[0].from_socket, comb.inputs["Blue"])
                has_metal_tex = True
            else:
                comb.inputs["Blue"].default_value = float(m_in.default_value)
        else:
            comb.inputs["Green"].default_value = 0.8
            comb.inputs["Blue"].default_value = 0.0

        em = nt.nodes.new("ShaderNodeEmission")
        em.name = "_tmp_emit_orm"
        nt.links.new(comb.outputs["Color"], em.inputs["Color"])
        nt.links.new(em.outputs["Emission"], out_node.inputs["Surface"])
        temp_nodes.append((nt, [comb, em]))
    return has_rough_tex, has_metal_tex, temp_nodes


def _restore_principled_surface(orig_surface_sockets, temp_node_groups):
    for grp in temp_node_groups:
        for nt, nodes in grp:
            for node in nodes:
                if node.name in nt.nodes:
                    nt.nodes.remove(node)
    for nt, out_node, orig_from in orig_surface_sockets:
        nt.links.new(orig_from, out_node.inputs["Surface"])


def _bake_from_source(tpl, src_unrigged, uv_tpl, fl_tpl, target_height_m, req_res, threads, out_dir):
    """Bake the source mesh's textures onto ``tpl`` (standing in the source's pose); returns the bake's numbers."""
    sc = bpy.context.scene
    # Import unrigged source GLB and normalize to target_height_m
    pre_objs = set(bpy.data.objects)
    pre_imgs = set(bpy.data.images)
    pre_mats = set(bpy.data.materials)
    bpy.ops.import_scene.gltf(filepath=str(src_unrigged))
    _common._drop_bone_shape_objects(bpy)

    new_objs = [o for o in bpy.data.objects if o not in pre_objs]
    for o in list(new_objs):
        if o.type == "MESH" and len(o.data.vertices) < 500:
            bpy.data.objects.remove(o, do_unlink=True)
            new_objs.remove(o)
    mesh_candidates = [o for o in new_objs if o.type == "MESH"]
    if not mesh_candidates:
        raise ValueError("No mesh with >= 500 vertices found in source GLB")
    gbody = max(mesh_candidates, key=lambda o: len(o.data.vertices))
    if gbody.data.shape_keys:
        gbody.shape_key_clear()

    src_imgs = [im for im in bpy.data.images if im not in pre_imgs and im.size[0] > 0]
    src_max_res = max([max(int(im.size[0]), int(im.size[1])) for im in src_imgs], default=req_res)
    bake_res = req_res

    gmw = gbody.matrix_world.copy()
    gbody.parent = None
    gbody.matrix_world = gmw
    bpy.ops.object.select_all(action="DESELECT")
    gbody.select_set(True)
    bpy.context.view_layer.objects.active = gbody
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    n_gv = len(gbody.data.vertices)
    gv = np.empty(n_gv * 3, dtype=np.float64)
    gbody.data.vertices.foreach_get("co", gv)
    gv = gv.reshape(-1, 3)
    lo_g, hi_g = gv.min(axis=0), gv.max(axis=0)
    raw_h = float(hi_g[2] - lo_g[2])
    if raw_h <= 1e-6:
        raise ValueError(f"Degenerate source mesh height: {raw_h}")
    scale_g = target_height_m / raw_h
    gv_sc = gv * scale_g
    lo_s, hi_s = gv_sc.min(axis=0), gv_sc.max(axis=0)
    shift_g = np.array([-0.5 * (lo_s[0] + hi_s[0]), -0.5 * (lo_s[1] + hi_s[1]), -lo_s[2]], dtype=np.float64)
    gv_norm = (gv_sc + shift_g[None, :]).astype(np.float32)
    gbody.data.vertices.foreach_set("co", gv_norm.ravel())
    gbody.data.polygons.foreach_set("use_smooth", [True] * len(gbody.data.polygons))
    gbody.data.update()

    for o in list(new_objs):
        if o is not gbody and o.name in bpy.data.objects:
            bpy.data.objects.remove(o, do_unlink=True)

    # Bake 4096x4096 Albedo + ORM + OpenGL Tangent-Space Normal via Cycles CPU
    _common.progress("baking")
    t_bake0 = time.perf_counter()
    uv_island_mask = _rasterize_uv_mask(uv_tpl, fl_tpl, bake_res)
    uv_atlas_cov_pct = float(100.0 * uv_island_mask.mean())

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 1
    if threads > 0:
        sc.render.threads_mode = "FIXED"
        sc.render.threads = threads
    sc.render.bake.use_selected_to_active = True
    sc.render.bake.cage_extrusion = 0.005
    sc.render.bake.max_ray_distance = 0.025
    sc.render.bake.margin = 0

    tpl.data.materials.clear()
    bake_mat = bpy.data.materials.new("Material_0")
    bake_mat.use_nodes = True
    nt_tpl = bake_mat.node_tree
    bsdf_tpl = next(n for n in nt_tpl.nodes if n.type == "BSDF_PRINCIPLED")

    img_albedo = bpy.data.images.new("baked_albedo", bake_res, bake_res, alpha=False, float_buffer=False)
    img_albedo.colorspace_settings.name = "sRGB"
    node_albedo = nt_tpl.nodes.new("ShaderNodeTexImage")
    node_albedo.image = img_albedo

    img_orm = bpy.data.images.new("baked_orm", bake_res, bake_res, alpha=False, float_buffer=False)
    img_orm.colorspace_settings.name = "Non-Color"
    node_orm = nt_tpl.nodes.new("ShaderNodeTexImage")
    node_orm.image = img_orm

    img_normal = bpy.data.images.new("baked_normal", bake_res, bake_res, alpha=False, float_buffer=False)
    img_normal.colorspace_settings.name = "Non-Color"
    node_normal = nt_tpl.nodes.new("ShaderNodeTexImage")
    node_normal.image = img_normal

    tpl.data.materials.append(bake_mat)
    tpl.data.polygons.foreach_set("material_index", [0] * len(tpl.data.polygons))

    def select_source_to_template():
        bpy.ops.object.select_all(action="DESELECT")
        gbody.select_set(True)
        tpl.select_set(True)
        bpy.context.view_layer.objects.active = tpl

    orig_surf, tmp_alb_nodes = _setup_emission_albedo(gbody)
    nt_tpl.nodes.active = node_albedo
    select_source_to_template()
    bpy.ops.object.bake(type="EMIT")

    has_rough_tex, has_metal_tex, tmp_orm_nodes = _setup_emission_orm(gbody)
    nt_tpl.nodes.active = node_orm
    select_source_to_template()
    bpy.ops.object.bake(type="EMIT")

    _restore_principled_surface(orig_surf, [tmp_alb_nodes, tmp_orm_nodes])
    sc.render.bake.normal_space = "TANGENT"
    sc.render.bake.normal_r = "POS_X"
    sc.render.bake.normal_g = "POS_Y"
    sc.render.bake.normal_b = "POS_Z"
    nt_tpl.nodes.active = node_normal
    select_source_to_template()
    bpy.ops.object.bake(type="NORMAL")

    buf_alb = np.empty(bake_res * bake_res * 4, dtype=np.float32)
    img_albedo.pixels.foreach_get(buf_alb)
    rgba_alb = buf_alb.reshape(bake_res, bake_res, 4)

    buf_orm = np.empty(bake_res * bake_res * 4, dtype=np.float32)
    img_orm.pixels.foreach_get(buf_orm)
    rgba_orm = buf_orm.reshape(bake_res, bake_res, 4)

    buf_nrm = np.empty(bake_res * bake_res * 4, dtype=np.float32)
    img_normal.pixels.foreach_get(buf_nrm)
    rgba_nrm = buf_nrm.reshape(bake_res, bake_res, 4)

    raw_hit = rgba_orm[:, :, 0] >= 0.98
    interior_hit = raw_hit & uv_island_mask
    clean_normal_hit = interior_hit & (rgba_nrm[:, :, 2] >= 0.62)

    hit_rate_interior_pct = float(100.0 * interior_hit.sum() / max(int(uv_island_mask.sum()), 1))
    clean_nrm_rate_pct = float(100.0 * clean_normal_hit.sum() / max(int(uv_island_mask.sum()), 1))

    hit_alb = rgba_alb[:, :, :3][clean_normal_hit] if clean_normal_hit.any() else rgba_alb[:, :, :3].reshape(-1, 3)
    hit_orm = rgba_orm[:, :, :3][clean_normal_hit] if clean_normal_hit.any() else rgba_orm[:, :, :3].reshape(-1, 3)
    rough_mean = float(hit_orm[:, 1].mean())
    metal_mean = float(hit_orm[:, 2].mean())

    rgba_alb[:, :, :3] = np.clip(_inpaint_missed_texels(rgba_alb[:, :, :3], clean_normal_hit), 0.0, 1.0)
    rgba_alb[:, :, 3] = 1.0

    orm_inp = np.clip(_inpaint_missed_texels(rgba_orm[:, :, :3], clean_normal_hit), 0.0, 1.0)
    orm_inp[:, :, 0] = 1.0
    rgba_orm[:, :, :3] = orm_inp
    rgba_orm[:, :, 3] = 1.0

    n_vec = np.zeros((bake_res, bake_res, 3), dtype=np.float32)
    n_vec[:, :, 2] = 1.0
    raw_n = 2.0 * rgba_nrm[:, :, :3] - 1.0
    raw_n[:, :, 2] = np.maximum(raw_n[:, :, 2], 0.20)
    n_len = np.maximum(np.linalg.norm(raw_n, axis=2, keepdims=True), 1e-6)
    raw_n_unit = raw_n / n_len
    n_vec = np.where(clean_normal_hit[..., None], raw_n_unit, n_vec)
    rgba_nrm[:, :, :3] = np.clip(0.5 * n_vec + 0.5, 0.0, 1.0)
    rgba_nrm[:, :, 3] = 1.0

    img_albedo.pixels.foreach_set(rgba_alb.ravel())
    img_orm.pixels.foreach_set(rgba_orm.ravel())
    img_normal.pixels.foreach_set(rgba_nrm.ravel())

    nt_tpl.links.new(node_albedo.outputs["Color"], bsdf_tpl.inputs["Base Color"])
    sep = nt_tpl.nodes.new("ShaderNodeSeparateColor")
    sep.mode = "RGB"
    nt_tpl.links.new(node_orm.outputs["Color"], sep.inputs["Color"])
    nt_tpl.links.new(sep.outputs["Green"], bsdf_tpl.inputs["Roughness"])
    nt_tpl.links.new(sep.outputs["Blue"], bsdf_tpl.inputs["Metallic"])

    nrm_map_node = nt_tpl.nodes.new("ShaderNodeNormalMap")
    nrm_map_node.space = "TANGENT"
    nrm_map_node.uv_map = tpl.data.uv_layers.active.name
    nrm_map_node.inputs["Strength"].default_value = 1.0
    nt_tpl.links.new(node_normal.outputs["Color"], nrm_map_node.inputs["Color"])
    nt_tpl.links.new(nrm_map_node.outputs["Normal"], bsdf_tpl.inputs["Normal"])

    tmp_tex_dir = Path(os.environ.get("TMPDIR") or (out_dir.parent / "tmp"))
    tmp_tex_dir.mkdir(parents=True, exist_ok=True)
    for im_obj, suffix in ((img_albedo, "albedo"), (img_orm, "orm"), (img_normal, "normal")):
        im_obj.filepath_raw = str(tmp_tex_dir / f"baked_{suffix}.png")
        im_obj.file_format = "PNG"
        im_obj.save()
        im_obj.pack()

    time_bake_s = round(time.perf_counter() - t_bake0, 3)

    # Remove source mesh & imported materials/images before GLB export
    gbody_mesh_data = gbody.data
    bpy.data.objects.remove(gbody, do_unlink=True)
    if gbody_mesh_data.users == 0:
        bpy.data.meshes.remove(gbody_mesh_data)
    for m in [m for m in list(bpy.data.materials) if m not in pre_mats and m is not bake_mat]:
        bpy.data.materials.remove(m, do_unlink=True)
    for im in [im for im in list(bpy.data.images) if im not in pre_imgs and im not in (img_albedo, img_orm, img_normal)]:
        bpy.data.images.remove(im, do_unlink=True)
    return {
        "source_max_tex_res": int(src_max_res),
        "bake_tex_res": int(bake_res),
        "has_source_roughness_map": bool(has_rough_tex),
        "has_source_metallic_map": bool(has_metal_tex),
        "baked_albedo_mean_rgb": [round(float(x), 4) for x in hit_alb.mean(axis=0)],
        "baked_roughness_mean": round(rough_mean, 4),
        "baked_metallic_mean": round(metal_mean, 4),
        "uv_atlas_coverage_pct": round(uv_atlas_cov_pct, 2),
        "ray_hit_interior_uv_pct": round(hit_rate_interior_pct, 2),
        "clean_normal_hit_interior_uv_pct": round(clean_nrm_rate_pct, 2),
    }, time_bake_s


def _skin_material(tpl, skin_png, roughness):
    """A body without a source mesh: its painted skin (``template_fit.skin``) as the embedded albedo."""
    image = bpy.data.images.load(str(skin_png))
    image.name = "skin_albedo"
    image.colorspace_settings.name = "sRGB"
    image.pack()
    mat = bpy.data.materials.new("Material_0")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = image
    nt.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = 0.0
    tpl.data.materials.clear()
    tpl.data.materials.append(mat)
    tpl.data.polygons.foreach_set("material_index", [0] * len(tpl.data.polygons))
    return {"skin_px": int(image.size[0])}


#: The camera of each view (it looks at the body from there) — the ``left`` view shows the left flank and faces the left
#: edge of the picture (``view_facing``). The body faces -y, its left is +x.
VIEW_FROM = {"front": (0.0, -1.0), "back": (0.0, 1.0), "left": (1.0, 0.0), "right": (-1.0, 0.0)}


def _export_static(tpl, path):
    """The body as it stands now, without a rig."""
    bpy.ops.object.select_all(action="DESELECT")
    tpl.select_set(True)
    bpy.context.view_layer.objects.active = tpl
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_skins=False,
                              export_animations=False, export_morph=False, export_image_format="AUTO")


def _render_views(tpl, out_dir, height_px, threads):
    """Orthographic pictures of the body from its four sides on a transparent ground, all at one scale: even light and
    a soft lamp that stands with the camera. Cycles on the CPU — a server has no display for EEVEE."""
    sc = bpy.context.scene
    co = np.empty(3 * len(tpl.data.vertices), dtype=np.float32)
    tpl.data.vertices.foreach_get("co", co)
    lo, hi = co.reshape(-1, 3).min(axis=0), co.reshape(-1, 3).max(axis=0)
    mid = 0.5 * (lo + hi)
    margin = 0.06 * float(hi[2] - lo[2])
    span_z = float(hi[2] - lo[2]) + 2.0 * margin
    world = bpy.data.worlds.new("views")
    sc.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.7
    camera = bpy.data.objects.new("view", bpy.data.cameras.new("view"))
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "AUTO"
    camera.data.clip_end = 100.0
    lamp = bpy.data.objects.new("view_lamp", bpy.data.lights.new("view_lamp", "SUN"))
    lamp.data.energy = 1.1
    lamp.data.angle = math.radians(40.0)
    for obj in (camera, lamp):
        sc.collection.objects.link(obj)
    sc.camera = camera
    r = sc.render
    r.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 24
    sc.cycles.use_denoising = False
    if threads > 0:
        r.threads_mode, r.threads = "FIXED", threads
    r.film_transparent = True
    r.resolution_percentage = 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "Standard"
    out = {}
    for view, (dx, dy) in VIEW_FROM.items():
        wide = float(hi[0] - lo[0] if dx == 0.0 else hi[1] - lo[1]) + 2.0 * margin
        r.resolution_y = height_px
        r.resolution_x = max(1, int(math.ceil(wide / span_z * height_px)))
        camera.data.ortho_scale = max(wide, span_z)
        camera.location = (float(mid[0]) + 20.0 * dx, float(mid[1]) + 20.0 * dy, float(mid[2]))
        turn = math.atan2(dx, -dy)
        camera.rotation_euler = (math.radians(90.0), 0.0, turn)
        lamp.rotation_euler = (math.radians(50.0), 0.0, turn + math.radians(25.0))
        out[f"view_{view}"] = str(out_dir / f"view_{view}.png")
        r.filepath = out[f"view_{view}"]
        bpy.ops.render.render(write_still=True)
    for obj in (camera, lamp):
        bpy.data.objects.remove(obj, do_unlink=True)
    return out


def run(job):
    t_wall0 = time.perf_counter()
    inputs = job.get("inputs") or {}
    params = job.get("params") or {}

    src_unrigged = Path(inputs["source"]) if inputs.get("source") else None
    if src_unrigged is None and not (inputs.get("skin") and inputs.get("atlas")):
        raise ValueError("template_bake needs a source mesh or a skin with its atlas")
    tpl_npz_path = Path(inputs["template"])
    fit_npz_path = Path(inputs["fit"])
    out_dir = Path(job["out_dir"])
    out_glb = out_dir / "model.glb"
    outputs = {"model": str(out_glb)}

    target_height_m = float(params["target_height_m"])
    if not math.isfinite(target_height_m) or target_height_m <= 0.0:
        raise ValueError(f"Invalid target_height_m: {target_height_m}")
    req_res = int(params.get("resolution") or 4096)
    if req_res < 64:
        raise ValueError(f"Invalid bake resolution: {req_res}")
    threads = int(params.get("threads") or 0)

    _common.progress("loading")
    with np.load(tpl_npz_path, allow_pickle=False) as tpl_data:
        f_tpl = np.asarray(tpl_data["F"], dtype=np.int64)
        fl_tpl = np.asarray(tpl_data["FL"], dtype=np.int64)
        uv_tpl = np.asarray(tpl_data["UV"], dtype=np.float64)
        w52 = np.asarray(tpl_data["W52"], dtype=np.float64)
        bone_names = [str(x) for x in tpl_data["bone_names"]]
        parent_idx = np.asarray(tpl_data["parent_idx"], dtype=np.int64)
        j0_head = np.asarray(tpl_data["J0_head"], dtype=np.float64)
        j0_tail = np.asarray(tpl_data["J0_tail"], dtype=np.float64)
        r0_world = np.asarray(tpl_data["R0_world"], dtype=np.float64)
        rolls = np.asarray(tpl_data["rolls"], dtype=np.float64)

    with np.load(fit_npz_path, allow_pickle=False) as fit_data:
        x_posed = np.ascontiguousarray(fit_data["X_posed"], dtype=np.float32)
        x_rest = np.ascontiguousarray(fit_data["X_rest"], dtype=np.float32)
        j_rest = np.ascontiguousarray(fit_data["J_rest"], dtype=np.float64)
        j_rest_tail = np.ascontiguousarray(fit_data["J_rest_tail"], dtype=np.float64)
        topology_id = str(fit_data["topology_id"]) if "topology_id" in fit_data.files else ""

    if len(x_posed) != len(w52) or len(x_rest) != len(w52):
        raise ValueError("Fit vertex count does not match template vertex count")

    _common.reset_scene()
    sc = bpy.context.scene

    # Build Template mesh from static template arrays at X_posed for ray-baking
    me = bpy.data.meshes.new("mesh")
    me.from_pydata(x_posed.tolist(), [], f_tpl.tolist())
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    loop_v = np.empty(len(me.loops), dtype=np.int64)
    me.loops.foreach_get("vertex_index", loop_v)
    if not np.array_equal(loop_v, f_tpl.ravel()):
        raise RuntimeError("Blender loop vertex order diverged from F_tpl")

    uv_layer = me.uv_layers.new(name="UVMap")
    me.uv_layers.active = uv_layer
    corners = np.load(inputs["atlas"], allow_pickle=False) if inputs.get("atlas") else uv_tpl[fl_tpl]
    if corners.shape != (len(f_tpl), 3, 2):
        raise ValueError("The skin's atlas does not fit the template")
    uv_corners = np.ascontiguousarray(corners.reshape(-1, 2), dtype=np.float32)
    uv_layer.data.foreach_set("uv", uv_corners.ravel())

    tpl = bpy.data.objects.new("mesh", me)
    sc.collection.objects.link(tpl)

    vgs = [tpl.vertex_groups.new(name=bn) for bn in bone_names]
    for bi in range(len(bone_names)):
        nz = np.where(w52[:, bi] > 0.0)[0]
        weights_col = w52[nz, bi]
        vg = vgs[bi]
        for vi, w_val in zip(nz.tolist(), weights_col.tolist()):
            vg.add([vi], w_val, "REPLACE")

    if src_unrigged is None:
        t_views = time.perf_counter()
        bake_data = _skin_material(tpl, inputs["skin"], 0.6)
        _common.progress("views")
        outputs["unrigged"] = str(out_dir / "unrigged.glb")
        _export_static(tpl, outputs["unrigged"])
        outputs.update(_render_views(tpl, out_dir, int(params.get("view_px") or 1536), threads))
        time_bake_s = round(time.perf_counter() - t_views, 3)
    else:
        bake_data, time_bake_s = _bake_from_source(tpl, src_unrigged, corners.reshape(-1, 2),
                                                   np.arange(3 * len(f_tpl)).reshape(-1, 3), target_height_m, req_res,
                                                   threads, out_dir)

    # Set Template vertices to X_rest and build 52-joint Mixamo TArmature with canonical rest frames
    _common.progress("exporting")
    t_exp0 = time.perf_counter()
    tpl.data.vertices.foreach_set("co", x_rest.ravel())
    tpl.data.update()

    arm_data = bpy.data.armatures.new("TArmatureData")
    arm = bpy.data.objects.new("TArmature", arm_data)
    sc.collection.objects.link(arm)

    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")

    eb_list = []
    for bn in bone_names:
        eb = arm_data.edit_bones.new(bn)
        eb.use_connect = False
        eb_list.append(eb)
    for idx, eb in enumerate(eb_list):
        p = int(parent_idx[idx])
        if p >= 0:
            eb.parent = eb_list[p]
    for idx, eb in enumerate(eb_list):
        h_vec = Vector(j_rest[idx])
        length = max(float((Vector(j_rest_tail[idx]) - h_vec).length), 0.005)
        y_dir = Vector(j0_tail[idx]) - Vector(j0_head[idx])
        if y_dir.length < 1e-9:
            y_dir = Vector(r0_world[idx, :, 1])
        y_dir.normalize()
        eb.head = h_vec
        eb.tail = h_vec + y_dir * length
        eb.roll = float(rolls[idx])
    bpy.ops.object.mode_set(mode="OBJECT")

    b2i = {bn: idx for idx, bn in enumerate(bone_names)}
    max_rot_dev_deg = 0.0
    for b in arm.data.bones:
        idx = b2i[b.name]
        q_now = (arm.matrix_world @ b.matrix_local).to_3x3().normalized().to_quaternion()
        q_ref = Matrix(r0_world[idx].tolist()).to_quaternion()
        if q_now.dot(q_ref) < 0.0:
            q_now = -q_now
        ang_rad = 2.0 * math.atan2((q_now - q_ref).magnitude, (q_now + q_ref).magnitude)
        max_rot_dev_deg = max(max_rot_dev_deg, math.degrees(ang_rad))

    am = tpl.modifiers.new("Armature", "ARMATURE")
    am.object = arm
    tpl.parent = arm
    tpl.matrix_parent_inverse = arm.matrix_world.inverted()
    # Downstream steps (garment_template_drape.load_fit, extension rig) find the body object by the name
    # "mesh", the mesh-mia convention; the source import may have claimed that name first.
    if tpl.name != "mesh":
        clash = bpy.data.objects.get("mesh")
        if clash is not None:
            clash.name = "_src_mesh"
        tpl.name = "mesh"
    tpl.data.name = "mesh"

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=False,
        export_skins=True,
        export_animations=False,
        export_morph=False,
        export_tangents=True,
        export_image_format="AUTO",
    )

    time_export_s = round(time.perf_counter() - t_exp0, 3)
    wall_total_s = round(time.perf_counter() - t_wall0, 3)

    data = {
        "topology_id": topology_id,
        "glb_size_bytes": int(out_glb.stat().st_size),
        "glb_size_mb": round(out_glb.stat().st_size / (1024.0 * 1024.0), 3),
        **bake_data,
        "joints_exported": int(len(arm.data.bones)),
        "max_rest_rot_dev_vs_template_deg": round(max_rot_dev_deg, 6),
        "timing_s": {
            "bake_s": time_bake_s,
            "export_s": time_export_s,
            "wall_total_s": wall_total_s,
        },
    }
    return data, outputs


_common.main(run)
