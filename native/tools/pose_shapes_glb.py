"""Write native/fixtures/poseshapes/figure.glb: a skinned body and two garments with pose shapes for `--check poseshapes`
(fixtures/README.md "Pose shapes"). Contract: docs/schnittstellen-3d.md § A3a, extras.garment.pose_shapes.

Joints, bind positions in the model space (every bind rotation is the identity, except Hips: 90 degrees about +Y, so the
frame joint's own bind rotation has to be honoured):
  Hips (0, 1, 0); per side s = +1 Left / -1 Right: UpLeg (0.1 s, 0.95, 0), Leg (0.1 s, 0.5, 0), Foot (0.1 s, 0.05, 0);
  Spine2 (0, 1.3, 0); LeftArm (0.15, 1.4, 0), LeftForeArm (0.4, 1.4, 0), LeftHand (0.65, 1.4, 0). There is NO right arm.

Every mesh is a cylinder of 24 sides with rings every 0.05 m and outward normals, rigid on one joint:
  Body                    r 0.15,  y 0.5 .. 1.7, on Hips; morph "mouth_open": z + 0.02 and the normal turned to
                          normalize(n + (0, 1, 0)) for y >= 1.6 (POSITION and NORMAL deltas, as the built mouth has them)
  garment_clothing_skirt  r 0.165, y 0.5 .. 1.0, on Hips; morphs "other" (y + 0.5, driven by nothing) and "sit"
                          (z + 0.2 (1 - y)), POSITION only; one group "legs" (frame Hips, sigma 0.5) with the samples rest
                          (anchor), sit and kneel - "kneel" is a target the mesh does NOT carry; extras.garment.cloth = silk
  garment_clothing_top    r 0.17,  y 1.2 .. 1.5, on Spine2; morphs "arms_down_l" / "arms_down_r" (x +- (y - 1.2) / 3),
                          POSITION only; groups "arm_l" and "arm_r" (frame Spine2, sigma 0.55) - arm_r names joints the rig lacks

Usage:  python3 native/tools/pose_shapes_glb.py native/fixtures/poseshapes/figure.glb
"""
import json, math, struct, sys

SIDES = 24
SILK = {"fabric": "silk", "bend": 0.15, "friction": 0.2, "drag": 1.2, "settle": 25.0, "reach": 0.03,
        "body_reach": 0.03, "sleeve_reach": 0.03, "opening_band": 0.0, "seam": 0.0}
H = math.sqrt(0.5)
JOINTS = [("Hips", None, (0, 1, 0)),
          ("LeftUpLeg", 0, (0.1, 0.95, 0)), ("LeftLeg", 1, (0.1, 0.5, 0)), ("LeftFoot", 2, (0.1, 0.05, 0)),
          ("RightUpLeg", 0, (-0.1, 0.95, 0)), ("RightLeg", 4, (-0.1, 0.5, 0)), ("RightFoot", 5, (-0.1, 0.05, 0)),
          ("Spine2", 0, (0, 1.3, 0)), ("LeftArm", 7, (0.15, 1.4, 0)), ("LeftForeArm", 8, (0.4, 1.4, 0)),
          ("LeftHand", 9, (0.65, 1.4, 0))]
DOWN, FRONT, BACK, OUT_L, OUT_R = [0, -1, 0], [0, 0, 1], [0, 0, -1], [1, 0, 0], [-1, 0, 0]
LEGS = {"name": "legs", "frame": "Hips", "sigma": 0.5, "targets": ["kneel", "sit"],
        "segments": [["LeftUpLeg", "LeftLeg"], ["RightUpLeg", "RightLeg"], ["LeftLeg", "LeftFoot"], ["RightLeg", "RightFoot"]],
        "samples": [{"pose": "rest", "target": None, "dirs": [DOWN, DOWN, DOWN, DOWN]},
                    {"pose": "sit", "target": "sit", "dirs": [FRONT, FRONT, DOWN, DOWN]},
                    {"pose": "kneel", "target": "kneel", "dirs": [DOWN, DOWN, BACK, BACK]}]}


def arm(side, out):
    s = side[0].lower()
    return {"name": f"arm_{s}", "frame": "Spine2", "sigma": 0.55, "targets": [f"arms_down_{s}"],
            "segments": [[f"{side}Arm", f"{side}ForeArm"], [f"{side}ForeArm", f"{side}Hand"]],
            "samples": [{"pose": "rest", "target": None, "dirs": [out, out]},
                        {"pose": "arms_down", "target": f"arms_down_{s}", "dirs": [DOWN, DOWN]}]}


def cylinder(r, y0, rings):
    v, n, index = [], [], []
    for k in range(rings):
        y = round(y0 + 0.05 * k, 6)
        for s in range(SIDES):
            a = 2 * math.pi * s / SIDES
            v.append((r * math.cos(a), y, r * math.sin(a)))
            n.append((math.cos(a), 0.0, math.sin(a)))
    for k in range(rings - 1):
        for s in range(SIDES):
            a, b = k * SIDES + s, k * SIDES + (s + 1) % SIDES
            index += [a, a + SIDES, b, b, a + SIDES, b + SIDES]      # counter-clockwise seen from outside
    return v, n, index


blobs, views, accessors, offset = [], [], [], 0


def acc(data, ctype, count, typ, **extra):
    global offset
    data += b"\0" * (-len(data) % 4)
    views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data)})
    blobs.append(data)
    offset += len(data)
    accessors.append({"bufferView": len(views) - 1, "componentType": ctype, "count": count, "type": typ, **extra})
    return len(accessors) - 1


def vec3(rows, box=False):
    extra = {"min": [min(p[k] for p in rows) for k in range(3)], "max": [max(p[k] for p in rows) for k in range(3)]} if box else {}
    return acc(b"".join(struct.pack("<3f", *p) for p in rows), 5126, len(rows), "VEC3", **extra)


def mesh(name, geometry, joint, material, morphs):
    v, n, index = geometry
    targets = []
    for _, move, turn in morphs:
        target = {"POSITION": vec3([move(p) for p in v], True)}
        if turn:
            target["NORMAL"] = vec3([turn(p, q) for p, q in zip(v, n)])
        targets.append(target)
    prim = {"attributes": {"POSITION": vec3(v, True), "NORMAL": vec3(n),
                           "JOINTS_0": acc(bytes([joint, 0, 0, 0]) * len(v), 5121, len(v), "VEC4"),
                           "WEIGHTS_0": acc(struct.pack("<4f", 1, 0, 0, 0) * len(v), 5126, len(v), "VEC4")},
            "indices": acc(b"".join(struct.pack("<H", i) for i in index), 5123, len(index), "SCALAR"),
            "material": material, "targets": targets}
    return {"name": name, "primitives": [prim], "weights": [0] * len(morphs), "extras": {"targetNames": [m[0] for m in morphs]}}


def smile(p, n):
    return tuple(H * (n[k] + (k == 1)) - n[k] for k in range(3)) if p[1] >= 1.6 - 1e-9 else (0, 0, 0)


meshes = [
    mesh("body", cylinder(0.15, 0.5, 25), 0, 0, [("mouth_open", lambda p: (0, 0, 0.02 if p[1] >= 1.6 - 1e-9 else 0), smile)]),
    mesh("garment_clothing_skirt", cylinder(0.165, 0.5, 11), 0, 1,
         [("other", lambda p: (0, 0.5, 0), None), ("sit", lambda p: (0, 0, 0.2 * (1 - p[1])), None)]),
    mesh("garment_clothing_top", cylinder(0.17, 1.2, 7), 7, 1,
         [("arms_down_l", lambda p: ((p[1] - 1.2) / 3, 0, 0), None), ("arms_down_r", lambda p: ((1.2 - p[1]) / 3, 0, 0), None)]),
]
unturn = lambda p: (-p[2], p[1], p[0])     # the inverse of 90 degrees about +Y
ibm = b""
nodes = []
for i, (name, parent, at) in enumerate(JOINTS):
    local = [a - (JOINTS[parent][2][k] if parent is not None else 0) for k, a in enumerate(at)]
    node = {"name": f"mixamorig:{name}", "translation": list(unturn(local) if parent == 0 else local)}
    if parent is None:
        node["rotation"] = [0, H, 0, H]
    elif parent == 0:
        node["rotation"] = [0, -H, 0, H]
    kids = [k for k, j in enumerate(JOINTS) if j[1] == i]
    if kids:
        node["children"] = kids
    nodes.append(node)
    move = [-c for c in at]
    if i == 0:       # columns of the inverse rotation: x -> z, z -> -x
        move = unturn(move)
        ibm += struct.pack("<16f", 0, 0, 1, 0, 0, 1, 0, 0, -1, 0, 0, 0, *move, 1)
    else:
        ibm += struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *move, 1)
binds = acc(ibm, 5126, len(JOINTS), "MAT4")
first = len(nodes)
skirt = {"kind": "clothing", "cloth": SILK, "pose_shapes": {"version": 2, "targets": ["kneel", "sit"], "groups": [LEGS]}}
top = {"kind": "clothing", "pose_shapes": {"version": 2, "targets": ["arms_down_l", "arms_down_r"],
                                           "groups": [arm("Left", OUT_L), arm("Right", OUT_R)]}}
nodes += [{"name": "Body", "mesh": 0, "skin": 0},
          {"name": "garment_clothing_skirt", "mesh": 1, "skin": 0, "extras": {"garment": skirt}},
          {"name": "garment_clothing_top", "mesh": 2, "skin": 0, "extras": {"garment": top}}]
gltf = {
    "asset": {"version": "2.0", "generator": "anima-native fixture pose_shapes_glb.py"},
    "scene": 0, "scenes": [{"nodes": [0, first, first + 1, first + 2]}],
    "nodes": nodes, "meshes": meshes,
    "skins": [{"joints": list(range(len(JOINTS))), "inverseBindMatrices": binds, "skeleton": 0}],
    "materials": [{"name": "Skin", "pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.6, 0.5, 1], "metallicFactor": 0}},
                  {"name": "Silk", "doubleSided": True,
                   "pbrMetallicRoughness": {"baseColorFactor": [0.9, 0.9, 0.95, 1], "metallicFactor": 0}}],
    "buffers": [{"byteLength": offset}], "bufferViews": views, "accessors": accessors,
}
js = json.dumps(gltf, separators=(",", ":")).encode()
js += b" " * (-len(js) % 4)
body = b"".join(blobs)
with open(sys.argv[1], "wb") as f:
    f.write(b"glTF" + struct.pack("<II", 2, 28 + len(js) + len(body)))
    f.write(struct.pack("<I", len(js)) + b"JSON" + js + struct.pack("<I", len(body)) + b"BIN\0" + body)
print(f"{sys.argv[1]}: {[len(cylinder(*g)[0]) for g in ((0.15, 0.5, 25), (0.165, 0.5, 11), (0.17, 1.2, 7))]} vertices, {28 + len(js) + len(body)} bytes")
