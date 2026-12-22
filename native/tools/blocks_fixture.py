#!/usr/bin/env python3
"""Write native/fixtures/blocks/: the quarter of `--check blocks`, by the server's own building writers.

Usage (from the repository root):
    ./.venv/bin/python native/tools/blocks_fixture.py

house_a = 12 x 10 m, 6 storeys, house_b = 10 x 10 m, 4 storeys, both beton_neon rough boxes whose wall wears the same
4 x 4 px texture with a normal map, plus one fit_metal box on the front (0.6 m out). Tiers full / low / far as published.
worldmap.json: three placements of A, one of B; terrain.json: their blockers, plus an L-shaped house as a barrier.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="blocks_fixture_")
os.environ.setdefault("STORAGE_DIR", TMP)
from app.core import paths  # noqa: E402

paths.init(TMP)
from PIL import Image  # noqa: E402

from app.core import building_far, building_mesh, hull_styles  # noqa: E402
from app.core.hull_mesh import PartBuilder  # noqa: E402

OUT = ROOT / "native" / "fixtures" / "blocks"
OUT.mkdir(parents=True, exist_ok=True)
wall, normal = Path(TMP) / "wall.png", Path(TMP) / "normal.png"
tile = Image.new("RGB", (4, 4), (120, 124, 130))
for k in range(4):
    tile.putpixel((k, k), (90, 92, 96))
tile.save(wall)
Image.new("RGB", (4, 4), (128, 128, 255)).save(normal)

sizes, urls = {}, {}
for name, w, d, storeys in (("a", 12, 10, 6), ("b", 10, 10, 4)):
    ring = [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]]
    parts, materials = building_mesh.rough_hull(ring, storeys, 3.0, hull_styles.get_style("beton_neon"), {}, 2)
    materials["wall"] = {**materials["wall"], "color": [1.0, 1.0, 1.0], "texture": str(wall), "normal": str(normal)}
    materials["fit_metal"] = {"color": [.2, .2, .22], "roughness": .6, "metallic": .8}
    unit = PartBuilder("unit", "fit_metal")
    unit.box((-3.5, 4.5, d / 2 + .3), (1, 1, .6))
    parts.append(unit.part())
    box = building_mesh.extents([p for part in parts for p in part["vertices"]])
    full = building_mesh.pack(parts + building_mesh.keepers(box, "wall"), materials, name="house")
    low = building_far.without_relief(full)
    sizes[name] = max(2 * box[0], 2 * box[1], box[3] - box[2])
    for tier, blob in (("full", full), ("low", low), ("far", building_far.far(low))):
        (OUT / f"house_{name}_{tier}.glb").write_bytes(blob)
        urls[f"/blocks/{name}?tier={tier}"] = f"house_{name}_{tier}.glb"

rows, boxes = [], []
for ident, name, x, storeys in (("a1", "a", 0, 6), ("a2", "a", 12, 6), ("a3", "a", 24, 6), ("b1", "b", 35, 4)):
    rows.append({"id": ident, "prop_id": "bld-" + name, "x": x, "z": 0, "yaw_deg": 0, "offset_y": 0, "ground_offset_m": -1,
                 "max_m": round(sizes[name], 3), "variants": {t: f"/blocks/{name}?tier={t}" for t in ("full", "low", "far")},
                 "building": {"kind": "hull", "storeys": storeys, "state": "rough"},
                 "window_glow": {"fraction": .4, "colors": ["#ffd9a0"], "strength": 1, "seed": 7, "cells": True}})
    boxes.append({"id": ident, "src": "world_prop", "x": x, "z": 0, "yaw_deg": 0,
                  "half_w": 6 if name == "a" else 5, "half_d": 5})
(OUT / "urls.json").write_text(json.dumps(urls, indent=1) + "\n")
(OUT / "worldmap.json").write_text(json.dumps({"locations": [], "world_props": rows, "world_props_sig": "blocks"}, indent=1) + "\n")
(OUT / "terrain.json").write_text(json.dumps({"areas": [], "types": {}, "blockers": {"boxes": boxes, "barriers": [
    {"id": "corner", "kind": "building", "inside_places": True,
     "polygon": [[42, -6], [58, -6], [58, 2], [50, 2], [50, 6], [42, 6]]}]}}, indent=1) + "\n")
print({p.name: p.stat().st_size for p in sorted(OUT.iterdir())})
