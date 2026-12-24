"""Smoke: a piece cut by ``wrap`` (skirt, strapless top / dress) is sewn at its two side seams and nowhere else
(``garment_template_build._weld_side_seams``; Tilda's wool skirt 2026-12-24: "the waistband lost a vertex in the seam
merge").

Usage:
    ./.venv/bin/python scripts/smoke_wrap_side_seams.py

Needs Blender (``blender`` on PATH), no server, no world. Two panels of rows x cols = 3 x 41 vertices round the z axis:
the front from pi to 2 pi, the back from 0 to pi, a column every pi / 40 — ``wrap``'s own layout. Row r at z = -0.03 r.

By hand: 2 * 3 * 41 = 246 vertices; per row 2 side seams, each one copy too many -> 6 welds -> 240 vertices, 80 per row
(a closed ring), whatever the radius.
[a] radius 100 mm: a column step is 2 * 100 * sin(pi / 80) = 7.85 mm, far over the 4 mm weld distance.
[b] radius 45 mm (a hollow back close to the waist's centre): 3.53 mm, UNDER the weld distance -> still 240 vertices, and
    every construction id or its twin is there.
[c] the back panel 1 mm out of the seam (radius 100 / 101 mm): the copies lie 1 mm apart -> welded all the same, 240.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INNER = r'''
import json, math, sys
root, out = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [root, root + "/app/blender/scripts"]
import bpy
import garment_template_build as b
R, C = 3, 41
res = {}
for name, rf, rb in (("a", 0.1, 0.1), ("b", 0.045, 0.045), ("c", 0.1, 0.101)):
    verts, faces = [], []
    for p, (a0, rad) in enumerate(((math.pi, rf), (0.0, rb))):
        for r in range(R):
            for c in range(C):
                a = a0 + math.pi * c / (C - 1)
                verts.append((rad * math.cos(a), rad * math.sin(a), -0.03 * r))
        faces += [(i, i + 1, i + C + 1, i + C) for r in range(R - 1) for c in range(C - 1)
                  for i in (p * R * C + r * C + c,)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    b._WRAP_GRID.update(rows=R, cols=C)
    b._stamp_wrap_uv_layers(me, [1] * len(faces), (), merge_count=len(verts))
    cid = {d.value for d in me.attributes["uv_cid"].data}
    edges = {}
    for f in me.polygons:
        for k in f.edge_keys:
            edges[k] = edges.get(k, 0) + 1
    res[name] = {"verts": len(me.vertices), "faces": len(me.polygons),
                 "lost": [c for c in range(len(verts)) if c not in cid and b._wrap_twin(c) not in cid],
                 "open": sum(1 for n in edges.values() if n == 1)}
open(out, "w").write(json.dumps(res))
'''

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILS.append(name)


tmp = Path(tempfile.mkdtemp(prefix="smoke_wrap_seams_"))
try:
    (tmp / "inner.py").write_text(INNER)
    run = subprocess.run(["blender", "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(tmp / "inner.py"),
                          "--", str(ROOT), str(tmp / "out.json")], capture_output=True, text=True, timeout=180)
    check("Blender ran", run.returncode == 0, (run.stdout + run.stderr)[-800:] if run.returncode else "")
    got = json.loads((tmp / "out.json").read_text()) if (tmp / "out.json").is_file() else {}
    for key, what in (("a", "wide"), ("b", "columns 3.5 mm apart"), ("c", "copies 1 mm apart")):
        g = got.get(key) or {}
        # 2 panels x 2 face rows x 40 quads; open edges = the top and the hem ring, 80 each
        check(f"[{key}] {what}: 240 vertices, 160 faces, no id lost, only top and hem open",
              g == {"verts": 240, "faces": 160, "lost": [], "open": 160}, str(g))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
if FAILS:
    print(f"{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1)
print("ALL PASS")
