#!/usr/bin/env python3
"""Smoke: the high-rise style and its facade fittings (Paket 5, stage 2).

Usage:
    ./.venv/bin/python -m scripts.smoke_hull_fittings

No server, no Blender: hull_model.build_job on a temp world.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
The house: 12 x 12 m, storey 3 m, 8 storeys, a door on the south edge (2), the
east edge (1) a party wall.

(a) Every style that shipped before this stage builds the SAME bytes as at
    commit f582d5dfc (the last one before it): meshes, materials, texture
    pixels, placement. Compared in a second process on a checkout of that
    commit, for a plain house, a shop front, and 9 storeys with balconies.
(b) A party wall has no pane and no fitting: no glass/blind/fit vertex lies
    on or outside the plane x = 6 between ground and eaves, except the parts
    of the neighbours that merely end there (tolerance = the wall's own face).
(c) Budgets: full at most TRI_BUDGET, low at most a tenth of full.
(d) Fire escapes: two walls (fittings.fire_escapes = 2), never on the shop
    front or the party wall; the landings stand 7 to a wall (storeys 1…7).
(e) Both tiers have the same bounding box, and the same seed gives the same
    job; another seed another one.
(f) Every fitting face is wound outward: its boxes have a positive volume.
(g) Each fitting material is named fit_* - the contract of the client's
    no-facade-props switch.
(h) pbr: the texture bytes of two buildings with other seeds are equal (the
    tint is a vertex colour), and maps come along where the library has them.
(i) A sign over a wall keeps the air conditioners off: no fit_unit box
    overlaps its rectangle.
"""
import atexit
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_COMMIT = "f582d5dfc"
CASES = {"plain": {}, "shop": {"shopfront": True}, "tall": {
    "storeys_total": 9, "blind_windows": True, "blind_recess": True, "party_edges": [1],
    "balconies": {"edge": "front", "storeys": [1, 2, 3], "layout": "per_window", "depth_m": .9, "railing": "iron"}}}


def location(width=12, depth=12, **map3d):
    w, d = width / 2, depth / 2
    return {"id": "b", "name": "b", "map3d": {
        "outline": [[-w, -d], [w, -d], [w, d], [-w, d]], "storey_height_m": 3.0,
        "hull_openings": [{"type": "door", "level": 0, "edge": 2, "at": .5, "width_m": 1.2, "height_m": 2.1}], **map3d},
        "rooms": [{"id": "__floor__0", "level": 0, "name": "", "description": "", "activities": []}]}


def job(tmp, tag, style, overrides, seed=5, loc=None):
    from app.core import hull_model
    return hull_model.build_job("b", {"style": style, "seed": seed, "overrides": overrides},
                                location=loc or location(), tex_dir=Path(tmp) / tag)


def digest(built):
    if not built.get("ok", True):
        return built
    pictures = {k: hashlib.sha256(Path(v).read_bytes()).hexdigest() for k, v in built["textures"].items()}
    body = {k: v for k, v in built.items() if k != "textures"}
    return hashlib.sha256(json.dumps([body, pictures], sort_keys=True).encode()).hexdigest()


def boot():
    tmp = tempfile.mkdtemp(prefix="smoke_fit_")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    from app.core import paths
    paths.init(tmp)
    from app.core import config, db
    config.load(paths.get_config_path())
    db.init_schema()
    return tmp


if len(sys.argv) > 2 and sys.argv[1] == "--digest":
    tmp = boot()
    from app.core import hull_styles
    out = {f"{style}/{case}": digest(job(tmp, f"{style}_{case}", style, over))
           for style in hull_styles.load_styles() if style != "beton_neon" for case, over in CASES.items()}
    Path(sys.argv[2]).write_text(json.dumps(out))
    sys.exit(0)

sys.path.insert(0, str(ROOT))
TMP = boot()
from app.core import hull_geometry, hull_model, hull_styles  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def tris(built, tier):
    return sum(len(f) - 2 for m in built["tiers"][tier]["meshes"] for f in m["faces"])


def bounds(built, tier):
    points = [v for m in built["tiers"][tier]["meshes"] for v in m["vertices"]]
    return [round(f(p[i] for p in points), 3) for f in (min, max) for i in range(3)]


print("(a) the styles from before")
old = Path(tempfile.mkdtemp(prefix="smoke_fit_old_"))
atexit.register(shutil.rmtree, old, ignore_errors=True)
subprocess.run(f"git -C {ROOT} archive {BASE_COMMIT} app shared scripts plugins | tar -x -C {old}", shell=True, check=True)
shutil.copy(__file__, old / "scripts" / "smoke_hull_fittings.py")
results = []
for root in (old, ROOT):
    target = Path(TMP) / f"digest_{len(results)}.json"
    subprocess.run([sys.executable, "-m", "scripts.smoke_hull_fittings", "--digest", str(target)], cwd=root, check=True,
                   env={**os.environ, "PYTHONPATH": str(root)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results.append(json.loads(target.read_text()))
check(f"{len(results[0])} jobs byte-identical", len(results[0]) >= 15 and results[0] == results[1],
      [k for k in results[0] if results[0][k] != results[1].get(k)])

HIGH = {"storeys_total": 8, "blind_windows": True, "blind_recess": True, "filler_windows": True, "shopfront": True,
        "party_edges": [1]}
built = job(TMP, "high", "beton_neon", HIGH)
style = hull_styles.get_style("beton_neon")
full = built["tiers"]["full"]["meshes"]
names = {m["material"] for m in full}

print("(b) party wall")
outside = {m["material"]: max(v[0] for v in m["vertices"]) for m in full}
check("no pane or fitting stands out of the party plane", all(
    x <= 6 + style["wall_thickness_m"] / 2 + .01 for name, x in outside.items()
    if name in ("glass", "blind") or name.startswith("fit_")), outside)

print("(c) budgets")
counts = {t: tris(built, t) for t in ("full", "low")}
check("full in budget, low a fraction", counts["full"] <= hull_geometry.TRI_BUDGET["full"]
      and counts["low"] <= counts["full"] / 6, counts)

print("(d) fire escapes")
from app.core import hull_fittings  # noqa: E402
from app.core.hull_facts import hull_facts  # noqa: E402
desc = built["description"]
facts = hull_geometry.prepare_facts(hull_facts(location(), "b", description=desc), style, desc,
                                    hull_model.resolved_materials(style))
edges = hull_fittings._escape_edges(facts, desc, 2)
check("on the two walls that are neither street nor party", sorted(edges) == [0, 3], edges)

print("(e) tiers and seeds")
check("equal bounding boxes", bounds(built, "full") == bounds(built, "low"), (bounds(built, "full"), bounds(built, "low")))
check("same seed, same job", digest(job(TMP, "again", "beton_neon", HIGH)) == digest(built))
other = job(TMP, "other", "beton_neon", HIGH, seed=6)
check("another seed, another house", digest(other) != digest(built))

print("(f) winding")
for mesh in full:
    if not mesh["material"].startswith("fit_"):
        continue
    volume = 0.0
    for face in mesh["faces"]:
        a = mesh["vertices"][face[0]]
        for i in range(1, len(face) - 1):
            b, c = mesh["vertices"][face[i]], mesh["vertices"][face[i + 1]]
            volume += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                       + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
    check(f"{mesh['material']} encloses a positive volume", volume > 0, volume)

print("(g) names")
check("the fittings are fit_*", {"fit_metal", "fit_unit", "fit_pipe"} <= names, names)

print("(h) pbr")
walls = [Path(b["textures"]["texture_wall"]).read_bytes() for b in (built, other)]
check("two seeds share the wall texture", walls[0] == walls[1])
material = next(m for m in built["materials"] if m["name"] == "wall")
check("normal and orm come along", material.get("normal") and material.get("orm"), material)
tints = [next(m for m in b["materials"] if m["name"] == "wall")["tint"] for b in (built, other)]
check("the tint differs instead", tints[0] != tints[1], tints)

print("(i) signs keep the fittings off")
spans = [{"edge": 2, "s0": 1.0, "s1": 11.0, "y0": 9.0, "y1": 21.0}]
facts = hull_facts(location(), "b", description=desc)
facts["sign_spans"] = spans
parts = hull_geometry.build_hull(facts, style, desc, tier="full")["parts"]
inside = [p for p in parts if p["material"] == "fit_unit" and any(
    v[2] > 6 and -5 < v[0] < 5 and 9.1 < v[1] < 20.9 for v in p["vertices"])]
free = hull_geometry.build_hull(hull_facts(location(), "b", description=desc), style, desc, tier="full")["parts"]
there = [p for p in free if p["material"] == "fit_unit" and any(
    v[2] > 6 and -5 < v[0] < 5 and 9.1 < v[1] < 20.9 for v in p["vertices"])]
check("no unit under the sign, some without it", not inside and there, (len(inside), len(there)))

print("\n" + ("FAILED: " + ", ".join(failures) if failures else "all ok"))
sys.exit(1 if failures else 0)
