"""Write native/fixtures/cloth/tube.glb: a skinned body and one moving garment for `--check cloth`
(fixtures/README.md "Cloth motion").

Joints (bind rotations identity): mixamorig:Hips (0, 1, 0) -> mixamorig:Spine (0, 1.3, 0) -> mixamorig:Neck (0, 1.6, 0).
Every vertex is skinned by height: Spine's weight clamp((y - 1.15) / 0.3, 0, 1), Hips the rest.

  Body      a cylinder r 0.15, y 0.9 .. 1.7 (24 sides, rings every 0.05 m), outward faces. The faces between
            y 1.05 and 1.5 are NOT drawn: they are the primitive of the mesh "body_under" that no node uses
            (docs/schnittstellen-3d.md § A3a), on the same accessors as the drawn body.
  Garment   node "garment_clothing_tube", a tube r 0.165, y 1.0 .. 1.5 (24 sides, 11 rings), extras
            {"garment": {"kind": "clothing", "cloth": <silk of app/core/cloth_fabrics.py>}}.

Usage:  python3 native/tools/cloth_glb.py native/fixtures/cloth/tube.glb
"""
import json, math, struct, sys

SIDES = 24
SILK = {"fabric": "silk", "bend": 0.15, "friction": 0.2, "drag": 1.2, "settle": 25.0, "reach": 0.03,
        "body_reach": 0.03, "sleeve_reach": 0.03, "opening_band": 0.0, "seam": 0.0}
joints = [("mixamorig:Hips", None, (0, 1, 0)), ("mixamorig:Spine", 0, (0, 0.3, 0)), ("mixamorig:Neck", 1, (0, 0.3, 0))]
world = {0: (0, 1, 0), 1: (0, 1.3, 0), 2: (0, 1.6, 0)}


def cylinder(r, y0, rings):
    v, n = [], []
    for k in range(rings):
        y = round(y0 + 0.05 * k, 6)
        for s in range(SIDES):
            a = 2 * math.pi * s / SIDES
            v.append((r * math.cos(a), y, r * math.sin(a)))
            n.append((math.cos(a), 0.0, math.sin(a)))
    quads = []
    for k in range(rings - 1):
        for s in range(SIDES):
            a, b = k * SIDES + s, k * SIDES + (s + 1) % SIDES
            c, d = a + SIDES, b + SIDES
            quads.append(((a, c, b), (b, c, d)))   # counter-clockwise seen from outside
    return v, n, quads


def skin(v):
    out = []
    for p in v:
        w = min(max((p[1] - 1.15) / 0.3, 0.0), 1.0)
        out.append((1 - w, w))
    return out


bv, bn, bq = cylinder(0.15, 0.9, 17)
gv, gn, gq = cylinder(0.165, 1.0, 11)
drawn, under = [], []
for q in bq:
    ys = [bv[i][1] for t in q for i in t]
    (under if min(ys) >= 1.05 - 1e-6 and max(ys) <= 1.5 + 1e-6 else drawn).extend(i for t in q for i in t)
gidx = [i for q in gq for t in q for i in t]

blobs = []
def add(data):
    blobs.append(data)
    return len(blobs) - 1
def vec(rows, fmt):
    return b''.join(struct.pack(fmt, *r) for r in rows)
def idx(rows):
    b = b''.join(struct.pack('<H', i) for i in rows)
    return b + b'\0' * ((4 - len(b) % 4) % 4)

accessors = []
def acc(view, ctype, count, typ, extra=None):
    accessors.append({"bufferView": view, "componentType": ctype, "count": count, "type": typ, **(extra or {})})
    return len(accessors) - 1
def box(v):
    return {"min": [min(p[k] for p in v) for k in range(3)], "max": [max(p[k] for p in v) for k in range(3)]}

def attrs(v, n):
    w = skin(v)
    return {
        "POSITION": acc(add(vec(v, '<3f')), 5126, len(v), "VEC3", box(v)),
        "NORMAL": acc(add(vec(n, '<3f')), 5126, len(v), "VEC3"),
        "JOINTS_0": acc(add(vec([(0, 1, 0, 0)] * len(v), '<4B')), 5121, len(v), "VEC4"),
        "WEIGHTS_0": acc(add(vec([(a, b, 0, 0) for a, b in w], '<4f')), 5126, len(v), "VEC4"),
    }

body_attrs = attrs(bv, bn)
garment_attrs = attrs(gv, gn)
ibm = acc(add(b''.join(struct.pack('<16f', 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -world[i][0], -world[i][1], -world[i][2], 1)
                       for i in range(len(joints)))), 5126, len(joints), "MAT4")
drawn_i = acc(add(idx(drawn)), 5123, len(drawn), "SCALAR")
under_i = acc(add(idx(under)), 5123, len(under), "SCALAR")
garment_i = acc(add(idx(gidx)), 5123, len(gidx), "SCALAR")

views, off = [], 0
for b in blobs:
    views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
    off += len(b)
bin_ = b''.join(blobs)

nodes = []
for i, (name, parent, t) in enumerate(joints):
    node = {"name": name, "translation": list(t)}
    kids = [k for k, j in enumerate(joints) if j[1] == i]
    if kids:
        node["children"] = kids
    nodes.append(node)
nodes.append({"name": "Body", "mesh": 0, "skin": 0})
nodes.append({"name": "garment_clothing_tube", "mesh": 1, "skin": 0,
              "extras": {"garment": {"kind": "clothing", "cloth": SILK}}})
gltf = {
    "asset": {"version": "2.0", "generator": "anima-native fixture cloth_glb.py"},
    "scene": 0, "scenes": [{"nodes": [0, 3, 4]}],
    "nodes": nodes,
    "skins": [{"joints": [0, 1, 2], "inverseBindMatrices": ibm, "skeleton": 0}],
    "materials": [{"name": "Skin", "pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.6, 0.5, 1], "metallicFactor": 0}},
                  {"name": "Silk", "doubleSided": True,
                   "pbrMetallicRoughness": {"baseColorFactor": [0.9, 0.9, 0.95, 1], "metallicFactor": 0}}],
    "meshes": [{"name": "body", "primitives": [{"attributes": body_attrs, "indices": drawn_i, "material": 0}]},
               {"name": "garment_clothing_tube", "primitives": [{"attributes": garment_attrs, "indices": garment_i, "material": 1}]},
               {"name": "body_under", "extras": {"body_under": True},
                "primitives": [{"attributes": body_attrs, "indices": under_i, "material": 0}]}],
    "buffers": [{"byteLength": len(bin_)}],
    "bufferViews": views,
    "accessors": accessors,
}
js = json.dumps(gltf, separators=(',', ':')).encode()
js += b' ' * ((4 - len(js) % 4) % 4)
out = b'glTF' + struct.pack('<II', 2, 12 + 8 + len(js) + 8 + len(bin_))
out += struct.pack('<I', len(js)) + b'JSON' + js + struct.pack('<I', len(bin_)) + b'BIN\0' + bin_
open(sys.argv[1], 'wb').write(out)
print(f"{sys.argv[1]}: body {len(bv)} v, drawn {len(drawn) // 3} / under {len(under) // 3} faces; garment {len(gv)} v")
