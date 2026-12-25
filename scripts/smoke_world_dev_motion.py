#!/usr/bin/env python3
"""Smoke: screens and holograms (Paket 6 stage 2) — build, payload, World Dev tools, undo.

Usage:
    ./.venv/bin/python scripts/smoke_world_dev_motion.py

A temp world, no server, no LLM, no Blender; the one picture "made from a prompt" comes from a stub.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
(a) Screen [2, 1] on a wall, frames red and blue: 2 x 1 x 0.12 m, both tiers in that box. One frame is 512 x 256 px, the
    atlas 512 x 512; the panel's UVs run 0…1 across and 0…1/2 down (the first picture). A frame that is all one colour
    has that colour as its mean: #ff0000, #0000ff. Mounted on the floor it is higher by the legs (12 % … the sign's
    STAND_SHARE of the height): height = 1 + STAND_SHARE.
    The panel faces +z: its triangle normals agree with +z.
(b) Light: 4 points in front of the panel, colour of the first picture, intensity 2 + 1.5 * sqrt(2) = 4.1, range
    3 + 2 * 2 = 7.
(c) Ticker: a second material whose strip repeats after run_m = strip width * (0.18 * h) / 64 px.
(d) Refusals name the value: 0 and 9 frames, mode "spin", interval 0.5, scroll without mode scroll, a letter without
    strokes, a ticker without text, {image} of a file that is not there, unknown key.
(e) Hologram of the glyph fish [2, 1]: inside 2 x 1 m, standing on y = 0, one material "holo" that blends; of a library
    screen or an unknown prop: refused; of a box prop 1 x 2 x 1 turned by 90 degrees about x (lies: 1 x 1 x 2) fitted
    into [2, 2]: the widest ground side is 2 -> scale 1 -> 1 wide, 1 high, 2 deep.
(f) A prop without motion sends no "motion" key: the world-props rows of a plain sign equal those of commit dad94bf4d's
    shape (no new key). The screen's row carries motion with frames, colours and seed; the light keeps its place.
(g) World Dev, media off: create, find_props and map_region name mode and frames, attach a wall screen refused only for
    its wall, a prompt frame refused. update_screen swaps the frames, the placement keeps its id. Undo of turn 2 -> the
    old frames with the old light; undo of the run -> no screen left. A foreign change is left alone.
(h) A gallery picture (left half green, right half black, 400 x 200) on a [2, 1] screen: copied into the prop; the
    gallery file deleted, the rebuild still works; the export names it.
(i) Media on: a prompt frame waits with a drawn frame, then shows the (stub) white picture: colour #ffffff. The undo of
    an update made after it still works.
(j) read_manual{motion} < 16 000 characters, names every mode, glitch and direction.
(k) The prop editor's routes: a plain prop answers the two default specs, nothing built; PUT builds a screen, a light set
    by hand survives the next PUT; 10 seconds pictures of 200 s, variant 1 and an unknown kind are 400 / 404 and change
    nothing; a prompt frame counts as waiting, making it fills it; with nothing missing the picture route is a 400.
"""
import atexit
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_wd_motion_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP)
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import glb_mesh, motion_props, props, sign_mesh, sign_props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402
from app.models import world_props  # noqa: E402
from app.models.world import get_gallery_dir  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def refused(label, fn, needle):
    try:
        fn()
        check(label, False, "accepted")
    except ValueError as exc:
        check(label, needle in str(exc), str(exc))


def near(a, b, eps=1e-3):
    return bool(np.all(np.abs(np.asarray(a, float) - np.asarray(b, float)) <= eps))


def parse(blob):
    size = struct.unpack("<I", blob[12:16])[0]
    return json.loads(blob[20:20 + size]), blob[28 + size:]


def part(blob, material):
    doc, data = parse(blob)
    prim = next(p for p in doc["meshes"][0]["primitives"] if doc["materials"][p["material"]]["name"] == material)

    def read(index, dtype, width):
        acc = doc["accessors"][index]
        return np.frombuffer(data, dtype, acc["count"] * width, doc["bufferViews"][acc["bufferView"]]["byteOffset"]).reshape(-1, width)
    return (read(prim["attributes"]["POSITION"], "<f4", 3), read(prim["attributes"]["TEXCOORD_0"], "<f4", 2)
            if "TEXCOORD_0" in prim["attributes"] else None, read(prim["indices"], "<u4", 1).reshape(-1, 3))


def picture(blob, index=0):
    doc, data = parse(blob)
    view = doc["bufferViews"][doc["images"][index]["bufferView"]]
    return Image.open(io.BytesIO(data[view["byteOffset"]:view["byteOffset"] + view["byteLength"]]))


def bounds(blob):
    p, _f = glb_mesh.world_triangles(blob)
    return p.min(0), p.max(0)


def plain(colour):
    return {"text": " ", "glyphs": ["circle"], "colors": [colour], "back_color": colour}


def screen(**over):
    return motion_props.check_screen({"size_m": [2, 1], "frames": [plain("#ff0000"), plain("#0000ff")], **over})


def ids(tag):
    return [p["id"] for p in props.list_props(read_only=True) if tag in (p.get("tags") or [])]


print("(a) screen geometry")
built = motion_props.build("probe", "screen", screen())
check("2 x 1 x 0.12 m", built["dims"] == {"width_m": 2, "height_m": 1, "depth_m": .12}, built["dims"])
lo, hi = bounds(built["full"])
check("the model fills that box", near(lo, (-1, 0, -.06)) and near(hi, (1, 1, .06)), (lo, hi))
check("atlas of two pictures in one column", picture(built["full"]).size == (512, 512), picture(built["full"]).size)
p, uv, f = part(built["full"], "screen_panel")
check("the UVs cover the first picture", near(uv.min(0), (0, 0)) and near(uv.max(0), (1, .5)), uv)
top = p[:, 1].argmax()
check("the picture stands upright", uv[top][1] == 0 and uv[p[:, 0].argmin()][0] == 0, (p, uv))
normal = np.cross(p[f[:, 1]] - p[f[:, 0]], p[f[:, 2]] - p[f[:, 0]])
check("the panel faces +z", bool((normal[:, 2] > 0).all()), normal)
check("mean colours", built["motion"]["colors"] == ["#ff0000", "#0000ff"], built["motion"]["colors"])
standing = motion_props.build("probe", "screen", screen(mount="floor"))
check("legs add to the height", near(standing["dims"]["height_m"], 1 + sign_mesh.STAND_SHARE), standing["dims"])
check("the same spec gives the same bytes", motion_props.build("probe", "screen", screen())["full"] == built["full"])

print("(b) light")
light = built["light"]
check("colour, intensity, range", (light["color"], light["intensity"], light["range_m"]) == ("#ff0000", 4.1, 7), light)
check("the store takes it", props.sanitize_light(light) is not None and len(light["points"]) == 4)

print("(c) ticker")
tick = motion_props.build("probe", "screen", screen(mode="ticker", ticker={"text": "NEWS 24", "speed_mps": 1}))
strip = picture(tick["full"], 1)
check("run_m is the strip's length", near(tick["motion"]["run_m"], strip.size[0] * .18 / 64), (tick["motion"], strip.size))
check("speed", tick["motion"]["speed_mps"] == 1 and part(tick["full"], "screen_ticker")[0][:, 1].max() < .3)
run_up = motion_props.build("probe", "screen", screen(mode="scroll", scroll={"dir": "up", "speed_mps": .5}))["motion"]
check("scroll up runs over the height", (run_up["run_m"], run_up["dir"], run_up["speed_mps"]) == (1, "up", .5), run_up)

print("(d) refusals")
for label, over, needle in (
        ("no frame", {"frames": []}, "1…8"), ("nine frames", {"frames": [plain("#ffffff")] * 9}, "1…8"),
        ("mode", {"mode": "spin"}, "mode"), ("interval", {"interval_s": .5}, "interval_s"),
        ("scroll without its mode", {"scroll": {"dir": "up"}}, "scroll"), ("letter", {"frames": [{"text": "漢"}]}, "漢"),
        ("ticker text", {"mode": "ticker"}, "ticker"), ("key", {"speed": 1}, "speed"), ("size", {"size_m": [2, 21]}, "size_m"),
        ("picture", {"frames": [{"image": {"location_id": "nowhere", "file": "x.png"}}]}, "x.png"),
        ("stored path", {"frames": [{"prompt": "a", "stored": "../../x.webp"}]}, "stored")):
    refused(label, lambda o=over: screen(**o), needle)

print("(e) hologram")
fish = motion_props.build("probe", "hologram", motion_props.check_hologram({"source": {"glyph": "fish"}, "size_m": [2, 1]}))
for tier in ("full", "low"):
    lo, hi = bounds(fish[tier])
    check(f"{tier}: inside 2 x 1 m, on the floor", hi[0] - lo[0] <= 2 and hi[1] - lo[1] <= 1 and near(lo[1], 0), (lo, hi))
check("both tiers in one box", near(bounds(fish["full"]), bounds(fish["low"])))
material = parse(fish["full"])[0]["materials"][0]
check("one blending material", (material["name"], material["alphaMode"]) == ("holo", "BLEND"), material)
mesh = sign_mesh._Mesh()
mesh.box("neon_back", (-.5, 0, -.5), (.5, 2, .5))
from app.core import motion_mesh  # noqa: E402

box = motion_mesh._pack("box", motion_mesh._solids(mesh, {"back_color": "#808080", "colors": ["#000000"]}), [])
crate = props.create_prop(name="Crate", category="outdoor", width_m=1, depth_m=1, height_m=2, mount="floor")["id"]
props.save_sign(crate, 0, {}, {"full": box, "low": box, "dims": {"width_m": 1, "height_m": 2, "depth_m": 1}}, None, "x", key="note")
source = {"glb": (box, {"x": 90, "y": 0, "z": 0})}
shape = motion_mesh.build_hologram(motion_props.check_hologram({"source": {"prop_id": crate}, "size_m": [2, 2]}),
                                   {"full": source["glb"], "low": source["glb"]})
check("a turned library prop keeps its shape", near(list(shape["dims"].values()), (1, 1, 2)), shape["dims"])

print("(f) payload")
sign_props.create("Bar", [sign_props.check_spec({"text": "BAR"})])
bar = ids("sign")[0]
world_props.save_world_prop({"prop_id": bar, "x": 0, "z": 0, "yaw_deg": 0})
row = world_props.payload_rows()[0]
check("a sign has no motion key", "motion" not in row and set(row) == {
    "id", "prop_id", "name", "x", "z", "yaw_deg", "offset_y", "max_m", "measure", "fix_euler", "variants", "light"}, sorted(row))
motion_props.create("Board", "screen", screen(), prop_id="board")
world_props.save_world_prop({"prop_id": "board", "x": 5, "z": 0, "yaw_deg": 0})
row = next(r for r in world_props.payload_rows() if r["prop_id"] == "board")
check("the screen's motion", row.get("motion") == props._variant_list(props.read_sidecar("board"))[0]["motion"]
      and row["motion"]["frames"] == 2 and row["light"]["color"] == "#ff0000", row)
refused("no hologram of a screen", lambda: motion_props.check_hologram({"source": {"prop_id": "board"}, "size_m": [1, 1]}), "screen")
refused("no hologram of nothing", lambda: motion_props.check_hologram({"source": {"prop_id": "gone"}, "size_m": [1, 1]}), "gone")
props.delete_prop("board")
props.delete_prop(bar)
for entry in world_props.list_world_props():
    world_props.delete_world_prop(entry["id"])


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


print("(g) World Dev, media off")
run = wr.create_run("motion", "m", "p", "u", 60, 300000, media_enabled=False)
BOARD = {"name": "Noodle board", "size_m": [2, 1], "frames": [{"text": "RAMEN"}, {"glyphs": ["bowl"]}], "interval_s": 5}
res = call(run, 1, "create_screen", BOARD)
pid = (ids("screen") or [""])[0]
check("created", res.ok and pid, res.line)
line = call(run, 1, "find_props", {"query": "noodle"}).line
check("find_props names it", 'screen slideshow 2 frames every 5 s: "RAMEN", bowl' in line and "no mesh yet" not in line, line)
put = call(run, 1, "place_world_prop", {"prop_id": pid, "x": 5, "z": 5})
line = call(run, 1, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10}).line
check("map_region shows it", put.ok and '"RAMEN"' in line, line)
res = call(run, 1, "create_screen", {**BOARD, "frames": [{"prompt": "a bowl of soup"}]})
check("a prompt needs media", not res.ok and "media" in res.line and len(ids("screen")) == 1, res.line)
res = call(run, 1, "create_hologram", {"name": "Koi", "source": {"glyph": "fish"}, "size_m": [2, 2], "mode": "bob"})
koi = (ids("hologram") or [""])[0]
check("hologram", res.ok and koi and 'hologram glyph "fish"' in res.line, res.line)
before = props.variant_light(pid, 0)
placement = [r["id"] for r in world_props.list_world_props()]
res = call(run, 2, "update_screen", {"prop_id": pid, "frames": [plain("#00ff00")], "mode": "flicker"})
check("frames swapped", res.ok and len(motion_props.of_prop(pid)[1]["frames"]) == 1
      and props.variant_light(pid, 0)["color"] == "#00ff00" and [r["id"] for r in world_props.list_world_props()] == placement, res.line)
check("nothing to change", "nothing to change" in call(run, 2, "update_screen", {"prop_id": pid, "mode": "flicker"}).line)
check("no screen refused", not call(run, 2, "update_screen", {"prop_id": koi, "mode": "cut"}).ok)
res = call(run, 2, "update_hologram", {"prop_id": koi, "color": "#ff2fa8"})
check("hologram recoloured", res.ok and motion_props.of_prop(koi)[1]["color"] == "#ff2fa8", res.line)
report = wu.undo(run, turn=2)
spec = motion_props.of_prop(pid)[1]
check("turn 2 undone", [f.get("text") for f in spec["frames"]] == ["RAMEN", ""] and spec["mode"] == "slideshow"
      and props.variant_light(pid, 0) == before and motion_props.of_prop(koi)[1]["color"] == "#38e8ff", report)
report = wu.undo(run)
check("run undone, nothing left", not ids("screen") and not ids("hologram") and not world_props.list_world_props(), report)
wr.set_status(run, "rolled_back")

print("(g) foreign change, (h) gallery picture, (i) picture from a prompt")
run = wr.create_run("motion 2", "m", "p", "u", 60, 300000, media_enabled=True)
res = call(run, 1, "create_location", {"data": {"name": "Square", "rooms": [{"name": "Main"}]}, "x": 50, "z": 50})
from app.models.world import list_locations  # noqa: E402

loc = list_locations()[0]["id"]
folder = get_gallery_dir(loc)
folder.mkdir(parents=True, exist_ok=True)
half = Image.new("RGB", (400, 200), "#000000")
half.paste("#00ff00", (0, 0, 200, 200))
half.save(folder / "ad.png")
res = call(run, 1, "create_screen", {"name": "Ad", "size_m": [2, 1], "frames": [{"image": {"location_id": loc, "file": "ad.png"}}]})
ad = ids("screen")[0]
stored = motion_props.of_prop(ad)[1]["frames"][0].get("stored", "")
check("copied into the prop", res.ok and (props.prop_dir(ad) / "pictures" / stored).is_file(), res.line)
shown = np.asarray(picture(props.model_path(ad).read_bytes()).convert("RGB")).astype(int)
check("green left, black right", shown[128, 60][1] > 230 and shown[128, 450].max() < 20, (shown[128, 60], shown[128, 450]))
(folder / "ad.png").unlink()
res = call(run, 1, "update_screen", {"prop_id": ad, "glitch": "rare"})
check("rebuilt without the gallery file", res.ok, res.line)
check("the export takes it along", stored in [f.name for f in props.export_files(ad)])

motion_props._render = lambda prop_id, prompt, size: (lambda b: (Image.new("RGB", (64, 32), "#ffffff").save(b, "PNG"), b.getvalue())[1])(io.BytesIO())
import app.imagegen.base as base  # noqa: E402

base.media_generation_enabled = lambda: True
res = call(run, 1, "create_screen", {"name": "Glow", "size_m": [2, 1], "frames": [{"prompt": "white light"}]})
glow = next(i for i in ids("screen") if i != ad)
check("being made", res.ok and "being made" in res.line, res.line)
for _ in range(100):
    if not props.is_pending(glow):
        break
    time.sleep(.05)
frame = motion_props.of_prop(glow)[1]["frames"][0]
check("the picture landed", bool(frame.get("stored")) and props.variant_light(glow, 0)["color"] == "#ffffff", frame)
res = call(run, 2, "update_screen", {"prop_id": glow, "frames": [{"prompt": "white light"}, {"prompt": "more light"}]})
for _ in range(100):
    if not props.is_pending(glow):
        break
    time.sleep(.05)
check("a known prompt keeps its picture", res.ok and motion_props.of_prop(glow)[1]["frames"][0] == frame
      and not motion_props.lacking(glow), res.line)
report = wu.undo(run, turn=2)
check("the undo ignores the landed picture", motion_props.of_prop(glow)[1]["frames"] == [frame], report)
call(run, 3, "update_screen", {"prop_id": ad, "glitch": "often"})
motion_props.store(ad, "screen", {**motion_props.of_prop(ad)[1], "glitch": "none"})
report = wu.undo(run, turn=3)
check("a foreign change is left alone", motion_props.of_prop(ad)[1]["glitch"] == "none", report)

print("(j) manual")
text = wt_read.render_manual("motion")
check("below 16 000 characters", len(text) < 16000, len(text))
absent = [w for w in (*motion_props.SCREEN_MODES, *motion_props.HOLO_MODES, *motion_props.GLITCHES, *motion_props.TRANSITIONS)
          if f"`{w}`" not in text] + [d for d in motion_props.SCROLL_DIRS if d not in text]
check("names every mode, glitch and direction", not absent, absent)

print("(k) admin routes")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.routes import prop_variants  # noqa: E402

api = FastAPI()
api.include_router(prop_variants.router)
api.dependency_overrides[require_admin] = lambda: {"username": "demo", "role": "admin"}
web = TestClient(api)
board = props.create_prop(name="Plain board", source="upload", width_m=1, depth_m=1, height_m=1)["id"]
url = f"/world/props/{board}/variants/0/motion"
got = web.get(url).json()
check("a plain prop: defaults of both kinds, nothing built", got["built"] == "" and got["screen"]["mode"] == "slideshow"
      and got["hologram"]["mode"] == "turn" and got["waiting"] == 0, got)
wanted = {**got["screen"], "interval_s": 10, "size_m": [3, 1.5]}
answer = web.put(url, json={"kind": "screen", "spec": wanted})
check("PUT builds the screen", answer.status_code == 200 and web.get(url).json()["built"] == "screen"
      and motion_props.of_prop(board)[1]["interval_s"] == 10, answer.text)
props.set_variant_light(board, 0, {**props.variant_light(board, 0), "intensity": 1.25})
web.put(url, json={"kind": "screen", "spec": {**wanted, "glitch": "rare"}})
check("a light set by hand survives", props.variant_light(board, 0)["intensity"] == 1.25, props.variant_light(board, 0))
before = motion_props.of_prop(board)
answer = web.put(url, json={"kind": "screen", "spec": {**wanted, "interval_s": 200}})
check("a bad value is a 400", answer.status_code == 400 and "interval_s" in answer.text, answer.text)
answer = web.put(url, json={"kind": "wave", "spec": wanted})
check("an unknown kind is a 400", answer.status_code == 400 and "kind" in answer.text, answer.text)
check("no such variant: 404", web.put(url.replace("/0/", "/9/"), json={"kind": "screen", "spec": wanted}).status_code == 404)
check("nothing changed", motion_props.of_prop(board) == before)
check("no picture missing: 400", web.post(url + "/pictures").status_code == 400)
web.put(url, json={"kind": "screen", "spec": {**wanted, "frames": [{"prompt": "a red lantern"}]}})
check("a prompt waits", web.get(url).json()["waiting"] == 1, web.get(url).json())
answer = web.post(url + "/pictures")
for _ in range(100):
    if not web.get(url).json()["waiting"]:
        break
    time.sleep(.05)
check("the picture route makes it", answer.json() == {"status": "generating"} and web.get(url).json()["waiting"] == 0, answer.text)
answer = web.put(url, json={"kind": "hologram", "spec": got["hologram"]})
check("the same prop as a hologram: one kind only", answer.status_code == 200
      and motion_props.of_prop(board)[0] == "hologram" and web.get(url).json()["built"] == "hologram", answer.text)
answer = web.put(url, json={"kind": "effect", "spec": {"effect": "lanterns", "length_m": 5}})
got = web.get(url).json()
check("… as a string of lanterns, with its parts", answer.status_code == 200 and got["built"] == "effect" and got["effect"]["length_m"] == 5
      and {"name": "effect_1", "glows": True} in got["parts"] and got["effects"][0] == "steam", (answer.text, got["parts"]))

print("smoke_world_dev_motion:", "PASS" if not failures else f"FAIL {failures}")
sys.exit(bool(failures))
