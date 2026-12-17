
# Fuegt der Brunnenschale (wellington-14dfc0) eine Wasserflaeche hinzu.
import bpy, sys, math, random
src, dst = sys.argv[-2], sys.argv[-1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
# Wassertextur (Wellenmuster) prozedural als Bild
W=256
img=bpy.data.images.new('wasser',W,W)
px=[]
random.seed(3)
waves=[(random.uniform(0,6.28),random.uniform(3,9),random.uniform(0,6.28)) for _ in range(7)]
for j in range(W):
    for i in range(W):
        u,v=i/W,j/W
        s=sum(math.sin((u*math.cos(a)+v*math.sin(a))*f*6.283+p) for a,f,p in waves)/7
        hl=max(0,s-0.55)*2.2
        r=0.16+0.05*s+hl*0.5; g=0.36+0.07*s+hl*0.5; b=0.52+0.08*s+hl*0.45
        px+= [min(r,1),min(g,1),min(b,1),1]
img.pixels=px
img.pack()
mat=bpy.data.materials.new('Brunnenwasser'); mat.use_nodes=True
nt=mat.node_tree; bs=nt.nodes['Principled BSDF']
tx=nt.nodes.new('ShaderNodeTexImage'); tx.image=img
nt.links.new(tx.outputs['Color'], bs.inputs['Base Color'])
bs.inputs['Roughness'].default_value=0.08
bs.inputs['Metallic'].default_value=0.0
bpy.ops.mesh.primitive_circle_add(vertices=96, radius=0.445, fill_type='TRIFAN', location=(0,0,-0.121))
d=bpy.context.active_object; d.name='Wasserflaeche'
d.data.materials.append(mat)
bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.uv.cube_project(cube_size=0.5); bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.select_all(action='SELECT')
bpy.ops.export_scene.gltf(filepath=dst, export_format='GLB', use_selection=False)
print('OK')
