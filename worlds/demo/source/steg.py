
# Bootssteg (Weihersteg) fuer Hollerbrunn. Blender 5.3, headless:
#   blender -b -P bruecke.py -- out.glb
# Laengsachse = X (Laenge L), Breite = Y (Blender) -> glTF -Z. Unterkante (Schwellen) bei z=0.
import bpy, bmesh, math, sys, random
from mathutils import Vector, Matrix
out = sys.argv[sys.argv.index('--')+1]
random.seed(7)
bpy.ops.wm.read_factory_settings(use_empty=True)
L, W = 7.0, 1.6
SILL_H = 0.22

def tex(name, rgb, kind):
    S = 256
    img = bpy.data.images.new(name, S, S)
    px = [0.0]*(S*S*4)
    rnd = random.Random(hash(name) & 0xffff)
    phase = [rnd.uniform(0, 6.28) for _ in range(8)]
    for yy in range(S):
        for xx in range(S):
            if kind == 'wood':
                # Maserung laeuft entlang u (Laengsrichtung der Bohle)
                v = yy / S
                g = 0.5 + 0.5*math.sin(v*60 + 3*math.sin(xx/S*6.28*2 + phase[0]) + phase[1])
                g = 0.82 + 0.18*g + rnd.uniform(-0.04, 0.04)
            else:
                g = 0.85 + rnd.uniform(-0.12, 0.12) + 0.05*math.sin(xx*0.3+phase[2])*math.sin(yy*0.27+phase[3])
            i = (yy*S+xx)*4
            px[i] = rgb[0]*g; px[i+1] = rgb[1]*g; px[i+2] = rgb[2]*g; px[i+3] = 1.0
    img.pixels = px
    img.pack()
    return img

def mat(name, rgb, rough=0.85, kind='wood'):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; b = nt.nodes['Principled BSDF']
    t = nt.nodes.new('ShaderNodeTexImage'); t.image = tex(name+'_tex', rgb, kind)
    nt.links.new(t.outputs['Color'], b.inputs['Base Color'])
    b.inputs['Roughness'].default_value = rough
    return m
WOOD = [mat('Planke_hell',(0.42,0.29,0.17)), mat('Planke_mittel',(0.36,0.24,0.14)), mat('Planke_alt',(0.40,0.31,0.21))]
BEAM = mat('Balken',(0.25,0.17,0.10))
objs = []
def box(name, size, loc, rot_y=0.0, m=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object; o.name = name
    o.scale = size; o.rotation_euler = (0, rot_y, 0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if m: o.data.materials.append(m)
    objs.append(o); return o


H = 1.0   # Pfostenfuss z=0, Deck-Oberkante z=H
# Pfahlpaare
for i in range(6):
    x = -L/2 + 0.2 + i*(L-0.4)/5
    for y in (-(W/2-0.1), (W/2-0.1)):
        box('Pfahl', (0.16, 0.16, H-0.02), (x, y, (H-0.02)/2), m=BEAM)
    box('Joch', (0.14, W, 0.14), (x, 0, H-0.13), m=BEAM)
for y in (-(W/2-0.1), 0, (W/2-0.1)):
    box('Laengsholz', (L, 0.12, 0.12), (0, y, H-0.09), m=BEAM)
pw, gap = 0.18, 0.02
x = -L/2 + pw/2
while x <= L/2 - pw/2 + 1e-6:
    box('Bohle', (pw, W + random.uniform(-0.05,0.05), 0.05), (x, random.uniform(-0.02,0.02), H-0.025+random.uniform(-0.005,0.005)), m=random.choice(WOOD))
    x += pw + gap
# Poller am Kopfende und Seil-Ring
for y in (-(W/2-0.1), (W/2-0.1)):
    box('Poller', (0.18, 0.18, 0.5), (L/2-0.2, y, H+0.25), m=BEAM)
bpy.ops.object.select_all(action='DESELECT')
for o in objs: o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]
bpy.ops.object.join()
o = bpy.context.object; o.name = 'Bootssteg'
print('BBOX', [round(min((o.matrix_world @ v.co)[i] for v in o.data.vertices),3) for i in range(3)], [round(max((o.matrix_world @ v.co)[i] for v in o.data.vertices),3) for i in range(3)])
bpy.ops.export_scene.gltf(filepath=out, export_format='GLB', use_selection=True, export_apply=True)
