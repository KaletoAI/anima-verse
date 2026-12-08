"""Renders the pose files of the native client's ``--check channels-real`` (native/Check/ChannelRealShot.cs: one
Wavefront OBJ per case, the figures skinned by the client into world space) from the side — the headless client has
no renderer, so this is how its pose becomes a picture. What it shows is the client's geometry in plain colours, not
the client's shading or textures.

Usage:
    blender -b --python scripts/render_pair_obj.py -- IN_DIR OUT_DIR

Per ``IN_DIR/<name>.obj``: ``OUT_DIR/<name>.png`` (the whole pair from the side: the camera looks along the horizontal
normal of the line between the two figures' centres) and ``OUT_DIR/<name>-close.png`` (the same view around the
object ``mark_tip``, with the receiving figure cut by the plane through the mark so the inside shows). Objects: the
entering figure, the receiving figure, and the marks (the chain's tip, each channel's opening). Cycles on the CPU.
"""
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector


def material(name, colour, emit=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*colour, 1)
    bsdf.inputs["Roughness"].default_value = 0.6
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*colour, 1)
        bsdf.inputs["Emission Strength"].default_value = emit
    return mat


def render(obj_file: Path, out_dir: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # The file is already in the client's world frame (y up): keep the axes, and work with y up here.
    bpy.ops.wm.obj_import(filepath=str(obj_file), forward_axis="Y", up_axis="Z")
    objects = {o.name: o for o in bpy.context.scene.objects if o.type == "MESH"}
    colours = {"entering": (0.35, 0.5, 0.8), "receiving": (0.85, 0.6, 0.5)}
    centres = {}
    for name, obj in objects.items():
        if name.startswith("mark_"):
            obj.data.materials.append(material(name, (1.0, 0.1, 0.1) if name == "mark_tip" else (0.1, 0.9, 0.2), emit=4.0))
        else:
            obj.data.materials.append(material(name, colours.get(name, (0.7, 0.7, 0.7))))
            for poly in obj.data.polygons:
                poly.use_smooth = True
        pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
        centres[name] = sum(pts, Vector()) / max(1, len(pts))
    a, b = centres.get("entering"), centres.get("receiving")
    if a is None or b is None:
        print(f"{obj_file.name}: no entering/receiving object")
        return
    up = Vector((0, 1, 0))
    along = (b - a)
    along.y = 0
    along = along.normalized() if along.length > 1e-6 else Vector((0, 0, 1))
    side = along.cross(up).normalized()
    mid = (a + b) / 2
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = False
    scene.render.resolution_x, scene.render.resolution_y = 1280, 960
    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.75, 0.78, 0.82, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.9
    scene.world = world
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 3.0
    scene.collection.objects.link(sun)
    sun.rotation_euler = (side * 1.0 + up * 1.5 - along * 0.4).to_track_quat("Z", "Y").to_euler()  # a sun shines along its -z
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.data.type = "ORTHO"

    def shoot(target: Vector, scale: float, name: str) -> None:
        cam.location = target + side * 6.0
        # The camera's own axes in the file's frame: x = right, y = the file's up, z = towards the camera.
        cam.rotation_euler = Matrix((up.cross(side), up, side)).transposed().to_euler()
        cam.data.ortho_scale = scale
        cam.data.clip_start, cam.data.clip_end = 0.01, 50
        scene.render.filepath = str(out_dir / name)
        bpy.ops.render.render(write_still=True)

    lo = min((obj.matrix_world @ v.co).y for n, obj in objects.items() if not n.startswith("mark_") for v in obj.data.vertices)
    hi = max((obj.matrix_world @ v.co).y for n, obj in objects.items() if not n.startswith("mark_") for v in obj.data.vertices)
    shoot(Vector((mid.x, (lo + hi) / 2, mid.z)), max(2.4, (hi - lo) * 1.35), obj_file.stem + ".png")
    tip = centres.get("mark_tip")
    if tip is not None:
        # Cut both figures by the vertical plane through the tip that faces the camera: what is nearer is removed.
        for name, obj in objects.items():
            if name.startswith("mark_"):
                continue
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            local = obj.matrix_world.inverted()
            bpy.ops.mesh.bisect(plane_co=local @ tip, plane_no=(local.to_3x3() @ side), clear_outer=True, use_fill=False)
            bpy.ops.object.mode_set(mode="OBJECT")
        shoot(tip, 0.55, obj_file.stem + "-close.png")


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1:]
    src, out = Path(args[0]), Path(args[1])
    out.mkdir(parents=True, exist_ok=True)
    for obj_file in sorted(src.glob("*.obj")):
        render(obj_file, out)
        print("rendered", obj_file.stem)


main()
