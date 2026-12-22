"""Execute finished hull meshes and materials; geometry belongs to Python core."""
import json
from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).parent)
sys.path.insert(0, _SCRIPTS_DIR)
import _common
sys.path.remove(_SCRIPTS_DIR)
import bpy


def _material(spec: dict, inputs: dict):
    """Create the supplied material, embedding its optional image on export."""
    material = bpy.data.materials.new(spec["name"])
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*spec["color"], spec["alpha"])
    shader.inputs["Alpha"].default_value = spec["alpha"]
    shader.inputs["Roughness"].default_value = spec["roughness"]
    if spec["alpha"] < 1:
        material.surface_render_method = "DITHERED"
    if spec["texture"]:
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(inputs[spec["texture"]]), check_existing=True)
        material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    if spec.get("normal"):
        texture = _data_image(material, inputs[spec["normal"]])
        bump = material.node_tree.nodes.new("ShaderNodeNormalMap")
        material.node_tree.links.new(texture.outputs["Color"], bump.inputs["Color"])
        material.node_tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    if spec.get("orm"):
        texture = _data_image(material, inputs[spec["orm"]])
        split = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        material.node_tree.links.new(texture.outputs["Color"], split.inputs["Color"])
        material.node_tree.links.new(split.outputs["Green"], shader.inputs["Roughness"])
        material.node_tree.links.new(split.outputs["Blue"], shader.inputs["Metallic"])
    return material


def _data_image(material, path):
    """A non-colour picture node (normal, occlusion/roughness/metal)."""
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = bpy.data.images.load(str(path), check_existing=True)
    texture.image.colorspace_settings.name = "Non-Color"
    return texture


def _object(spec: dict, materials: dict, extras: dict, tint=(1.0, 1.0, 1.0)):
    """Copy vertices, faces and corner attributes into a single-material object."""
    mesh = bpy.data.meshes.new(spec["name"])
    mesh.from_pydata(spec["vertices"], [], spec["faces"])
    mesh.update()
    obj = bpy.data.objects.new(spec["name"], mesh)
    bpy.context.scene.collection.objects.link(obj)
    mesh.materials.append(materials[spec["material"]])
    uv_layer = mesh.uv_layers.new(name="UVMap")
    colors = mesh.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
    mesh.color_attributes.active_color = colors
    for polygon, uvs, shades in zip(mesh.polygons, spec["uvs"], spec["colors"]):
        for index, uv, shade in zip(polygon.loop_indices, uvs, shades):
            uv_layer.data[index].uv = uv
            colors.data[index].color = (shade * tint[0], shade * tint[1], shade * tint[2], 1.0)
    if spec.get("uvs2"):
        # Paket 3: the window cells of the night glow (TEXCOORD_1; the first
        # layer stays the active render map).
        cells = mesh.uv_layers.new(name="UVMap2")
        for polygon, uvs in zip(mesh.polygons, spec["uvs2"]):
            for index, uv in zip(polygon.loop_indices, uvs):
                cells.data[index].uv = uv
    for key, value in extras.items():
        obj[key] = value
    return obj


def build(args: dict) -> tuple:
    """Export each tier's objects as a GLB with extras, UVs and vertex colours."""
    job = json.loads(Path(args["inputs"]["job"]).read_text(encoding="utf-8"))
    _common.reset_scene()
    materials = {spec["name"]: _material(spec, args["inputs"]) for spec in job["materials"]}
    tints = {spec["name"]: spec["tint"] for spec in job["materials"] if spec.get("tint")}
    data, outputs = {}, {}
    for tier, payload in job["tiers"].items():
        bpy.ops.object.select_all(action="DESELECT")
        objects = [_object(spec, materials, job["extras"], tints.get(spec["material"], (1.0, 1.0, 1.0)))
                   for spec in payload["meshes"]]
        for obj in objects:
            obj.select_set(True)
        target = Path(args["out_dir"]) / job["export"][tier]
        bpy.ops.export_scene.gltf(filepath=str(target), export_format="GLB", use_selection=True,
                                  export_extras=True, export_vertex_color="ACTIVE")
        vertices = [point for spec in payload["meshes"] for point in spec["vertices"]]
        data[tier] = {"tris": sum(len(face) - 2 for spec in payload["meshes"] for face in spec["faces"]),
                      "bytes": target.stat().st_size,
                      "bbox": [min(point[i] for point in vertices) for i in range(3)] +
                              [max(point[i] for point in vertices) for i in range(3)]}
        outputs[tier] = str(target)
    return data, outputs


_common.main(build)
