
# Holzsteg / Fussgaengerbruecke fuer Hollerbrunn. Blender 5.3, headless:
#   blender -b -P bruecke.py -- out.glb
# Laengsachse = X (Laenge L), Breite = Y (Blender) -> glTF -Z. Unterkante (Schwellen) bei z=0.
import bpy, bmesh, math, sys, random
from mathutils import Vector, Matrix
out = sys.argv[sys.argv.index('--')+1]
random.seed(7)
bpy.ops.wm.read_factory_settings(use_empty=True)
L, W, RISE = 6.0, 2.3, 0.38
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
STONE = mat('Stein',(0.47,0.46,0.43),0.95,'stone')
objs = []
def box(name, size, loc, rot_y=0.0, m=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object; o.name = name
    o.scale = size; o.rotation_euler = (0, rot_y, 0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if m: o.data.materials.append(m)
    objs.append(o); return o

def deck_z(x):  # Oberkante Tragwerk an Position x (Bogen)
    t = 2*x/L
    return SILL_H + RISE*(1 - t*t)
def slope(x):
    return -8*RISE*x/(L*L)

# Steinschwellen an beiden Enden
for sx in (-1, 1):
    box('Schwelle', (0.55, W+0.3, SILL_H), (sx*(L/2-0.27), 0, SILL_H/2), m=STONE)
# Zwei gebogene Laengstraeger aus Segmenten
N = 12
for y in (-0.75, 0.0, 0.75):
    for i in range(N):
        x0 = -L/2 + i*L/N; x1 = x0 + L/N; xm = (x0+x1)/2
        z = deck_z(xm) - 0.11
        ang = math.atan(slope(xm))
        box('Traeger', (L/N+0.02, 0.14, 0.2), (xm, y, z), rot_y=-ang, m=BEAM)
# Bohlen quer
pw, gap = 0.2, 0.025
x = -L/2 + pw/2
while x <= L/2 - pw/2 + 1e-6:
    ang = math.atan(slope(x))
    z = deck_z(x) + 0.03
    o = box('Bohle', (pw, W + random.uniform(-0.04,0.04), 0.06), (x, random.uniform(-0.02,0.02), z), rot_y=-ang, m=random.choice(WOOD))
    x += pw + gap
# Gelaender: Pfosten + Handlauf + Mittellatte
posts = [-L/2+0.25 + i*(L-0.5)/5 for i in range(6)]
for y in (-(W/2-0.06), (W/2-0.06)):
    for px in posts:
        zb = deck_z(px) + 0.06
        box('Pfosten', (0.1, 0.1, 1.0), (px, y, zb + 0.5), m=BEAM)
    for k in range(len(posts)-1):
        a, b = posts[k], posts[k+1]
        for h, th in ((1.0, 0.09), (0.5, 0.06)):
            za = deck_z(a)+0.06+h; zb2 = deck_z(b)+0.06+h
            ln = math.hypot(b-a, zb2-za); ang = math.atan2(zb2-za, b-a)
            box('Latte', (ln+0.1, 0.08, th), ((a+b)/2, y, (za+zb2)/2), rot_y=-ang, m=random.choice(WOOD))
# zusammenfuegen
bpy.ops.object.select_all(action='DESELECT')
for o in objs: o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]
bpy.ops.object.join()
o = bpy.context.object; o.name = 'Holzbruecke'
bpy.ops.object.origin_set(type='ORIGIN_CURSOR')
mn = min((o.matrix_world @ v.co).z for v in o.data.vertices)
print('BBOX', [round(min((o.matrix_world @ v.co)[i] for v in o.data.vertices),3) for i in range(3)], [round(max((o.matrix_world @ v.co)[i] for v in o.data.vertices),3) for i in range(3)])
bpy.ops.export_scene.gltf(filepath=out, export_format='GLB', use_selection=True, export_apply=True)
