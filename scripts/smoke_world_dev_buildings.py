#!/usr/bin/env python3
"""Smoke: backdrop buildings and stacks (Paket 5, stage 3), through World Dev.

Usage:
    ./.venv/bin/python scripts/smoke_world_dev_buildings.py

A temp world, no server, no LLM, no Blender, media OFF; every call goes through
world_dev.registry.run_tool as the agent loop calls it.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
(a) footprint [12, 10] at (20, -54), yaw 90: the width lies along z, so the
    outline is x 15…25, z -60…-48; the blocker box keeps the half sizes 6 x 5.
(b) 12 m wide neighbours at x 0 and 12 share the face x = 6: no warning. At
    x 11 the second reaches from 5: 1 m overlap, a warning.
(c) The same building twice is one library prop.
(d) The rough box: 12 storeys x 3 m = 36, roof slab 0.25, parapet 1.05, skirt
    1.0 below the ground: 38.3 m high, sunk by -1. Windows every 2.6 m on the
    wall length less 0.6 m: 12 m -> int(11.4 / 2.6) = 4, 10 m -> int(9.4 / 2.6)
    = 3; 12 storeys x (4 + 3 + 4 + 3) = 168. The door (middle of the front)
    takes the two at +-1.3 m of the ground storey (closer than 1.3 / 2 + 0.75
    = 1.4 m): 166 panes = 332 triangles.
(e) The full hull's OUTER wall face meets the footprint, x = +-6: on the free
    side with its facade, on the party wall (edge 1) with the plan line itself.
(f) container20 is 6.06 x 2.44 m, 2.59 m high: 3 x 2 x 3 with 0.1 m gaps are
    3 * 6.06 + 0.2 = 18.38 by 2 * 2.44 + 0.1 = 4.98 m, 7.77 m high.
(g) A band 3 x 1 x 0.12 m on edge 2 (front, z = -10 + 5): its centre 0.06 m
    before the wall, z = -4.94. The wall runs from the facade's plan line
    (-6 + 0.34) to the party wall's (6): its middle is x = 0.17. On a stack whose front carries a walkway it
    hangs on the railing, 1 m further out (plus 0.06 m frame).
(h) Four 20 m long buildings around a 20 x 20 m yard whose corners touch are a
    closed wall: check_enclosure from the middle says sealed.
(i) Refusals write nothing; undo of a turn and of the run restore everything;
    unused models are swept when the run ends.
(j) promote_building: a place at the same spot, one room of the plan line's
    size, the same style, storeys, party walls and sign; undo brings the
    building back.
(l) The far picture: walls, roof and door of the rough box in one material, the
    same 332 glass triangles with the same cells in the other, no image, the same
    38.3 m box. The mid tier of a hull with maps keeps colour textures only.
    Its windows keep their light: the same seed, and every upper window of the
    place's hull carries the cell the building's window had there (the plan
    snaps to 5 cm, so "there" is within 0.1 m).
(m) A stack's line names the box WITH walkways and stairs: container20 1 x 2 x 3
    (6.06 x 4.98 m), front 1 m + 0.72 m of flights, back 1 m; without walkways the
    ladder ends 0.18 m off the +x end. A turned building prints no 6e-16.
(k) A save that does not name ``building`` (map editor) keeps the signs.
"""
import atexit
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_wd_buildings_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP)
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import building_props as bp  # noqa: E402
from app.core import hull_styles, props, walk_blockers  # noqa: E402
from app.core import world_dev_media  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.models import world, world_props  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def near(a, b, tol=0.011):
    return abs(a - b) <= tol


rid = wr.create_run("t", "m", "p", "u", 60, 300000, media_enabled=False)


def call(turn, tool, **args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def rows():
    return {r["id"]: r for r in world_props.list_world_props()}


def last():
    return list(rows().values())[-1]


def glb(prop_id, tier="full"):
    path = next(f for f in props.model_gallery(prop_id, 0).files() if props.read_model_sidecar(f).get("tier") == tier)
    raw = path.read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20:20 + size])


def triangles(doc, material):
    index = next(i for i, m in enumerate(doc["materials"]) if m["name"] == material)
    return sum(doc["accessors"][p["indices"]]["count"] // 3 for m in doc["meshes"] for p in m["primitives"]
               if p["material"] == index)


HOUSE = {"footprint": [12, 10], "storeys": 12, "style": "beton_neon"}
call(1, "create_sign", name="Ramen", text="RAMEN", size_m=[3, 1], colors=["#ff2fa8"])
band = next(p["id"] for p in props.list_props(read_only=True))

print("(a) one building")
got = call(2, "place_building", x=20, z=-54, yaw=90, **HOUSE)
check("place_building is accepted", got.ok, got.line)
turned = last()
ring = bp.world_ring(bp.record(turned["prop_id"])["spec"], turned["x"], turned["z"], turned["yaw_deg"])
check("outline x 15…25, z -60…-48", near(min(p[0] for p in ring), 15) and near(max(p[0] for p in ring), 25)
      and near(min(p[1] for p in ring), -60) and near(max(p[1] for p in ring), -48), ring)
box = next(b for b in walk_blockers.snapshot()["boxes"] if b["id"] == turned["id"])
check("it blocks with the walls' box", (box["half_w"], box["half_d"], box["yaw_deg"]) == (6.0, 5.0, 90.0), box)
check("the line names the rough state", "rough box" in got.line, got.line)

print("(b)(c) neighbours, sharing")
first = call(2, "place_building", x=0, z=-10, party_edges=[1], seed=1, **HOUSE)
second = call(2, "place_building", x=12, z=-10, party_edges=[1], seed=1, **HOUSE)
ids = list(rows())
check("touching walls are no overlap", first.ok and second.ok and "overlaps" not in second.line, second.line)
check("the same building is one prop", rows()[ids[-1]]["prop_id"] == rows()[ids[-2]]["prop_id"])
moved = call(2, "update_building", id=ids[-1], patch={"x": 11})
check("one metre into the neighbour warns", moved.ok and "overlaps building" in moved.line, moved.line)
call(2, "delete_building", id=ids[-1])

print("(d) the rough box")
entry = props.variant_dims(props.read_sidecar(turned["prop_id"]))
payload = {r["id"]: r for r in world_props.payload_rows()}[turned["id"]]
check("12 x 10 x 38.3 m, sunk by 1 m", near(entry["width_m"], 12, .1) and near(entry["depth_m"], 10, .1)
      and near(entry["height_m"], 38.3) and near(payload["ground_offset_m"], -1), (entry, payload))
doc = glb(turned["prop_id"])
check("166 window panes", triangles(doc, "glass") == 332, triangles(doc, "glass"))
check("the panes carry window cells", all("TEXCOORD_1" in p["attributes"] for m in doc["meshes"] for p in m["primitives"]
                                         if doc["materials"][p["material"]]["name"] == "glass"))
check("the payload names building and lit windows", payload["building"] == {"kind": "hull", "storeys": 12, "state": "rough"}
      and payload["window_glow"]["cells"] is True, payload)

print("(l) the far picture")
far = glb(turned["prop_id"], "far")
check("published beside full and low", set(payload["variants"]) == {"full", "low", "far"}, payload["variants"])
check("two untextured materials", [m["name"] for m in far["materials"]] == ["facade", "glass"] and not far.get("images"), far["materials"])
check("every window, with its cells", triangles(far, "glass") == 332 and "TEXCOORD_1" in far["meshes"][1]["primitives"][0]["attributes"])
bounds = [far["accessors"][m["primitives"][0]["attributes"]["POSITION"]] for m in far["meshes"]]
check("the same height", near(max(b["max"][1] for b in bounds) - min(b["min"][1] for b in bounds), 38.3))
from PIL import Image  # noqa: E402
from app.core import building_far, building_mesh  # noqa: E402
red, flat = TMP / "red.png", TMP / "flat.png"
Image.new("RGB", (2, 2), (255, 0, 0)).save(red)
Image.new("RGB", (2, 2), (128, 128, 255)).save(flat)
from app.core.hull_mesh import PartBuilder  # noqa: E402
block = PartBuilder("w", "wall")
block.box((0, 1, 0), (2, 2, 2))
full = building_mesh.pack([block.part()], {"wall": {"color": [1, 1, 1], "texture": str(red), "normal": str(flat), "orm": str(flat)}})


def parsed(blob):
    return json.loads(blob[20:20 + struct.unpack_from("<I", blob, 12)[0]])


low = building_far.without_relief(full)
check("the mid tier keeps the colour texture only", len(parsed(full)["images"]) == 3 and len(parsed(low)["images"]) == 1
      and "normalTexture" not in parsed(low)["materials"][0], parsed(low)["materials"])
from app.core.glb_mesh import _parse, _vertex_colors  # noqa: E402
one = _parse(building_far.far(low), "far")
colours = _vertex_colors(one, one["gltf"]["meshes"][0]["primitives"][0], 24)
check("a red texture becomes red vertices", near(colours[:, 0].min(), 1) and near(colours[:, 1].max(), 0), colours[:2])
check("eight light patterns at most", len({bp.glow_of(bp.record(turned["prop_id"])["spec"], None, f"wp_{i:08x}")["seed"] for i in range(300)}) == 8)

print("(e) the full hull's job")
job = bp.full_job(bp.record(rows()[ids[-2]]["prop_id"])["spec"], TMP / "tex")
wall = [v for m in job["tiers"]["full"]["meshes"] if m["material"] == "wall" and "keeper" not in m["name"] for v in m["vertices"]]
check("the outer wall faces meet the footprint", near(max(v[0] for v in wall), 6, .02) and near(min(v[0] for v in wall), -6, .02),
      (min(v[0] for v in wall), max(v[0] for v in wall)))
for tier, part in job["tiers"].items():
    points = [v for m in part["meshes"] for v in m["vertices"]]
    size = [max(v[k] for v in points) - min(v[k] for v in points) for k in range(3)]
    check(f"tier {tier} fills the shared box", near(size[0], 2 * job["box"][0]) and near(size[1], 2 * job["box"][1])
          and near(size[2], job["box"][3] - job["box"][2]), (size, job["box"]))

print("(f)(g) a stack, signs")
got = call(3, "place_stack", x=60, z=0, module="container20", columns=3, rows=2, levels=3, walkways=True, stairs=True,
           signs=[{"prop_id": band, "edge": 2, "at": 0.5, "storey": 1}])
stack = last()
box = next(b for b in walk_blockers.snapshot()["boxes"] if b["id"] == stack["id"])
check("18.38 x 4.98 m, complete at once", got.ok and near(box["half_w"], 9.19) and near(box["half_d"], 2.49)
      and "rough" not in got.line, (got.line, box))
check("walkways and stairs are fit_* parts",
      {"fit_metal", "fit_grating"} <= {m["name"] for m in glb(stack["prop_id"])["materials"]})
sign = next(r for r in world_props.payload_rows() if r.get("attached") and near(r["x"], 60, .05))
check("its sign hangs on the railing", near(sign["z"], 2.49 + 1 + .06 + .06), sign)
house = ids[-2]
got = call(3, "update_building", id=house, patch={"signs": [{"prop_id": band, "edge": 2, "at": 0.5, "storey": 1}]})
sign = next(r for r in world_props.payload_rows() if r.get("attached") and near(r["x"], .17, .05))
check("a sign on the front wall", got.ok and near(sign["z"], -4.94, .02) and sign["base"] == [0.0, -10.0], (got.line, sign))
check("the hull keeps the sign's wall clear", bool(bp.record(rows()[house]["prop_id"])["spec"].get("clear")))
text = call(3, "map_region", min_x=-30, min_z=-70, max_x=80, max_z=30).line
check("map_region: outline, storeys, style, state, sign", all(w in text for w in (
    f"building {house}", "beton_neon · 12 storeys", "outline bbox", "rough box", f"sign on {house}", "stack of container20")), text)
overview = call(3, "world_overview").line
check("world_overview counts them", "backdrop buildings: 3, 2 still a rough box" in overview and "2 signs" in overview, overview[-400:])
check("find_props does not offer them", "bld-" not in call(3, "find_props", query="building").line)

print("(h) a closed yard")
for x, z, w, d in ((200, 185, 40, 10), (200, 215, 40, 10), (185, 200, 10, 20), (215, 200, 10, 20)):
    call(4, "place_building", x=x, z=z, footprint=[w, d], storeys=5, style="beton_neon")
text = call(4, "check_enclosure", **{"from": [200, 200]}).line
check("four buildings enclose the yard", "sealed" in text.lower() or "closed" in text.lower(), text)
corner = call(4, "place_building", x=300, z=0, storeys=4, style="beton_neon",
              polygon=[[-8, -6], [8, -6], [8, 2], [0, 2], [0, 6], [-8, 6]])
ident = last()["id"]
snap = walk_blockers.snapshot()
check("a corner house blocks as a polygon, not as a box", corner.ok and any(b["id"] == ident and len(b["polygon"]) == 6
      for b in snap["barriers"]) and not any(b["id"] == ident for b in snap["boxes"]), snap["barriers"])

overview = call(4, "world_overview").line
check("world_overview counts the corner house as blocking", "8 world props (8 blocking)" in overview,
      [l for l in overview.splitlines() if "world props" in l])

print("(i) refusals")
before = rows()
good = {"x": 0, "z": 60, **HOUSE}
for label, tool, args, word in (
        ("footprint too small", "place_building", {**good, "footprint": [2, 10]}, "footprint"),
        ("31 storeys", "place_building", {**good, "storeys": 31}, "1…30"),
        ("unknown style", "place_building", {**good, "style": "nope"}, "beton_neon"),
        ("foreign roof", "place_building", {**good, "roof_form": "gable"}, "flat"),
        ("party edge 4", "place_building", {**good, "party_edges": [4]}, "0…3"),
        ("all party edges", "place_building", {**good, "party_edges": [0, 1, 2, 3]}, "every edge"),
        ("crossing polygon", "place_building", {"x": 0, "z": 60, "storeys": 3, "style": "beton_neon",
                                                "polygon": [[-5, -5], [5, 5], [5, -5], [-5, 5]]}, "cross"),
        ("unknown key", "place_building", {**good, "height": 3}, "height"),
        ("glow over 1", "place_building", {**good, "window_glow": {"fraction": 2}}, "fraction"),
        ("sign over the wall's end", "place_building", {**good, "signs": [{"prop_id": band, "edge": 2, "at": 0, "storey": 1}]}, ""),
        ("unknown module", "place_stack", {"x": 0, "z": 60, "module": "van", "columns": 1, "rows": 1, "levels": 1}, "capsule"),
        ("nine columns", "place_stack", {"x": 0, "z": 60, "module": "capsule", "columns": 9, "rows": 1, "levels": 1}, "1…8"),
        ("the prop tool on a building", "update_world_prop", {"id": house, "patch": {"x": 1}}, "update_building"),
        ("its model as a prop", "place_world_prop", {"prop_id": rows()[house]["prop_id"], "x": 0, "z": 60}, "place_building"),
        ("the building tool on a prop", "delete_building", {"id": "wp_none"}, "map_region"),
        ("a stack becomes no place", "promote_building", {"building_id": stack["id"], "name": "S"}, "floor plan")):
    got = call(5, tool, **args)
    check(label, not got.ok and word in got.line, got.line)
check("nothing was written", rows() == before)

print("(j) promote")
got = call(6, "promote_building", building_id=house, name="Noodle House")
place = next((l for l in world.list_locations() if l["name"] == "Noodle House"), None)
check("the building became a place", got.ok and place and house not in rows(), got.line)
if place:
    m3 = place["map3d"]
    over = m3["hull_description"]["overrides"]
    room = next(r for r in place["rooms"] if r["name"] == "Ground floor")
    outer = 6 - max(p[0] for p in bp._wall_ring({"outline": bp.rectangle(12, 10)}, hull_styles.get_style("beton_neon")))
    check("same spot, style, storeys, party wall and sign", (place["pos_x"], place["pos_z"]) == (0, -10)
          and m3["hull_description"]["style"] == "beton_neon" and over["storeys_total"] == 12 and over["party_edges"] == [1]
          and m3["facade_signs"][0]["prop_id"] == band, m3)
    check("the room ends at the plan line", near(room["layout"]["w"], 12 - outer), room["layout"])
    from app.core import hull_model  # noqa: E402

    def windows(job):
        """[(centre, cell)] of every lit-able window of the full tier."""
        out = []
        for mesh in job["tiers"]["full"]["meshes"]:
            for face, uv in zip(mesh["faces"], mesh.get("uvs2") or []):
                if int(uv[0][0] * 256) != 255:
                    points = [mesh["vertices"][i] for i in face]
                    out.append(([sum(p[k] for p in points) / len(points) for k in range(3)], int(uv[0][0] * 256)))
        return out
    old = before[house]
    old_spec = bp.record(old["prop_id"])["spec"]
    check("the place keeps the light pattern's seed", m3["window_glow"]["seed"]
          == bp.glow_of(old_spec, old["building"].get("window_glow"), house)["seed"], m3.get("window_glow"))
    was = [w for w in windows(bp.full_job(old_spec, TMP / "t1")) if w[0][2] > 3]
    now = windows(hull_model.build_job(place["id"], m3["hull_description"], tex_dir=TMP / "t2"))
    lost = [w for w in was if not any(c == w[1] and max(abs(p[k] - w[0][k]) for k in range(3)) < .1 for p, c in now)]
    check("every upper window keeps its cell", len(was) > 100 and not lost, (len(was), lost[:4]))
two = call(6, "promote_building", building_id=ident, name="Corner")
check("a corner house keeps its shape", two.ok and len(next(l for l in world.list_locations() if l["name"] == "Corner")
                                                         ["map3d"]["outline"]) == 6, two.line)
wu.undo(rid, turn=6)
check("undo brings both buildings back", rows() == before and not world.list_locations())

print("(k) the map editor's write")
row = {k: v for k, v in rows()[house].items() if k != "building"}
world_props.save_world_prop({**row, "x": 1}, must_exist=True)
check("a save without 'building' keeps the signs", rows()[house]["building"] == before[house]["building"])
world_props.save_world_props_bulk([{**row, "x": 0}], [])
check("the bulk save too", rows()[house] == before[house], rows()[house])
state = bp.save({"spec": {k: v for k, v in bp.record(rows()[house]["prop_id"])["spec"].items() if k != "clear"},
                 "x": 0, "z": -10, "yaw_deg": 0, "blocks": None, "signs": before[house]["building"]["signs"],
                 "window_glow": None}, house)
check("the dialog's save of an unchanged building changes nothing", state == before[house], state)

print("(m) what hangs over a stack")
from app.core import stack_mesh  # noqa: E402
for walkways, stairs, want in ((True, True, (-3.03, -3.49, 3.03, 4.21)), (True, False, (-3.03, -3.49, 3.03, 3.49)),
                               (False, True, (-3.03, -2.49, 3.21, 2.49)), (False, False, None)):
    spec = bp.check_stack({"module": "container20", "columns": 1, "rows": 2, "levels": 3, "walkways": walkways, "stairs": stairs})
    reach = stack_mesh.reach(spec)
    points = [p for part in stack_mesh.build_parts(spec, full=True) if part["material"] in ("fit_grating", "fit_metal")
              for p in part["vertices"]]
    check(f"walkways {walkways}, stairs {stairs}", reach is None and want is None or all(
        near(a, b, .002) for a, b in zip(reach, want)) and all(
        reach[0] - .02 <= p[0] <= reach[2] + .02 and reach[1] - .001 <= p[2] <= reach[3] + .001 for p in points), reach)
boxes = {"module": "container20", "columns": 1, "rows": 1, "levels": 2, "walkways": True, "stairs": True}
got = call(4, "place_stack", x=400, z=0, yaw=180, **boxes)
check("its line names the reach, turned with it", "with walkways and stairs bbox" in got.line and "-2.94" in got.line, got.line)
got = call(4, "place_building", x=400, z=-7, yaw=180, footprint=[12, 10], storeys=3, style="beton_neon")
check("a house in the stairs is warned about", "run into it" in got.line, got.line)
check("no rounding noise in a turned outline", "e-1" not in got.line and "e-1" not in call(
    4, "map_region", min_x=380, min_z=-20, max_x=420, max_z=20).line, got.line)

print("undo of the run")
skipped = [s for turn in (4, 3, 2, 1) for s in wu.undo(rid, turn=turn)["skipped"]]
check("nothing was skipped", not skipped, skipped)
check("no building, no sign left", not rows(), rows())
world_dev_media.finish_closed_run(rid)
left = [p["id"] for p in props.list_props(read_only=True)]
check("the models went with the run", not left, left)

print("the manuals")
text = wt_read.render_manual("buildings")
check("buildings fits the budget and names the tools", len(text) < 16000 and all(
    t in text for t in ("place_building", "place_stack", "update_building", "delete_building", "promote_building")), len(text))
check("layout still fits", len(wt_read.render_manual("layout")) < 16000, len(wt_read.render_manual("layout")))

print("\n" + ("FAILED: " + ", ".join(failures) if failures else "all ok"))
sys.exit(1 if failures else 0)
