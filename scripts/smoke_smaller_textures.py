#!/usr/bin/env python3
"""Smoke: opaque textures of props, places and doors are delivered as JPEG, the far tier of a figure with 1024/512 textures.

Usage: ./.venv/bin/python scripts/smoke_smaller_textures.py

Temporary storage only; no Blender, server, network or GPU. Derived by hand from the rules in
``app/core/glb_textures.py``, ``model_texture_copies.py`` and ``glb_delivery.py``:

[1] A prop GLB with seven 256 x 256 noise PNGs and one 8 x 8 one. JPEG are afterwards exactly
      0 base colour RGBA of an OPAQUE material (glTF ignores its alpha there), 2 its roughness/metal map.
    Byte for byte the same stay 1 the normal map, 3 the base colour of a MASK material, 4 the base colour of the material
    ``slot_glass`` (the glass look makes an opaque material transparent, then its alpha counts), 5 one image used by an
    OPAQUE and by a BLEND material, 6 a texture of a material extension, 7 the 8 x 8 picture (under 64 KiB: nothing to
    gain). Every other bufferView keeps its bytes, and the JSON differs only in two mimeTypes and the
    offsets. The colours under alpha 0 stay: channel means within 2 of 255.
    A second run finds nothing left (None); a glass name given by the caller protects image 0 as well (only 2 changes).
[2] The far tier: 4096 x 2048 colour -> factor 1024/4096 -> 1024 x 512; 2048 x 2048 roughness/metal -> 512 x 512; a normal
    map 2048 x 2048 -> 1024 x 1024; a MASK colour 2048 x 2048 -> 1024 x 1024 and still RGBA; 512 x 512 colour: unchanged.
[3] The pass over the library: the source file, the author revision and the document stay; before the pass version = source
    sha16, afterwards the sha16 of the copy; the route answers the copy inline and immutable under the new version, the
    original as a download, and the old version is no longer immutable; the export set names the original. The scene
    fingerprint moves for the converted prop and stays for another one. A second pass converts nothing and tells nobody.
    One pass tells the clients once, however many props it converted (2 here).
[4] Nothing is converted for a prop a job works on, with "Re-encode textures automatically" off, nor in the first 300 s;
    what a variant only carries is. An unreadable GLB is tried once and delivered as it is, an unexpected error in one file
    or one sidecar and an OSError leave the others their copies. A replaced model is delivered as itself until the next
    pass; copies nobody has any more go after a day.
    "wood" named as a slot after the conversion: the next pass makes another copy whose picture still is a PNG with alpha
    (its only other picture becomes JPEG), and the address moves.
[5] A far figure model (``model3d/low``, ``model3d/assembled/low``): the first request serves the stored file, later ones
    the copy; the stored file stays; ``model3d/x.glb`` and the ``low`` directory of anything else are left alone.
    An embedded picture nobody can read: one try, a .skip mark, delivered as stored.
[6] With meshopt (a stand-in that writes b"opt" + input): a far figure's first answer is the stored file and the next one
    opt(far copy), nothing in between; one that already has opt(stored) keeps it until then. The meshopt copy of a prop is
    made from its JPEG copy, and only then is the address immutable.
[7] Building, room and door: the same rules, the version moves, the route's answer is the copy, the scene fingerprint
    moves for the place that has the model and not for another place; a door's copy moves every place.
[8] The daily sweep takes folders of other versions and stage files older than a day, nothing else.
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PIL import Image

FAILED = []


def check(name, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        FAILED.append(name)


def picture(size, mode, seed, fmt="PNG"):
    width, height = size
    rng = np.random.default_rng(seed)
    # Coarse noise over fine noise: no PNG gets small, a JPEG does.
    data = rng.integers(60, 200, (height, width, len(mode)), dtype=np.uint8)
    if mode == "RGBA":
        data[..., 3] = np.where(np.arange(width) % 2, 255, 0)
    out = io.BytesIO()
    Image.fromarray(data, mode).save(out, fmt, compress_level=1)
    return out.getvalue()


def glb(images, materials, seed=0):
    """One triangle per material; the images come first in the BIN, the geometry behind them."""
    from app.core.glb_mesh import pack_glb
    binary, views = bytearray(), []

    def view(data):
        binary.extend(b"\0" * (-len(binary) % 4))
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
        binary.extend(data)
        return len(views) - 1

    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "images": [{"name": f"i{i}", "mimeType": "image/png", "bufferView": view(data)} for i, data in enumerate(images)],
            "textures": [{"source": i} for i in range(len(images))], "materials": materials}
    positions = view(np.array([[seed, 0, 0], [seed + 1, 0, 0], [seed, 1, 0]], "<f4").tobytes())
    uvs = view(np.array([[0, 0], [1, 0], [0, 1]], "<f4").tobytes())
    index = view(np.array([0, 1, 2], "<u4").tobytes())
    gltf["accessors"] = [
        {"bufferView": positions, "componentType": 5126, "count": 3, "type": "VEC3", "min": [seed, 0, 0], "max": [seed + 1, 1, 0]},
        {"bufferView": uvs, "componentType": 5126, "count": 3, "type": "VEC2"},
        {"bufferView": index, "componentType": 5125, "count": 3, "type": "SCALAR"}]
    gltf["meshes"] = [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": m}
                                      for m in range(len(materials))]}]
    gltf["bufferViews"], gltf["buffers"] = views, [{"byteLength": len(binary)}]
    return pack_glb(gltf, bytes(binary))


def colour(index, **more):
    return {"pbrMetallicRoughness": {"baseColorTexture": {"index": index}}, **more}


def views_of(data):
    from app.core.model_validate import parse_glb
    parsed = parse_glb(data)
    gltf = parsed["gltf"]
    return gltf, [bytes(parsed["bin"][v["byteOffset"]:v["byteOffset"] + v["byteLength"]]) for v in gltf["bufferViews"]]


def prop_glb(seed=0):
    images = [picture((256, 256), "RGBA" if i in (0, 3, 4, 5) else "RGB", seed * 100 + i) for i in range(7)] + [picture((8, 8), "RGB", 9)]
    wood = colour(0, name="wood", normalTexture={"index": 1})
    wood["pbrMetallicRoughness"]["metallicRoughnessTexture"] = {"index": 2}
    return glb(images, [wood, colour(3, name="leaf", alphaMode="MASK"), colour(4, name="slot_glass"), colour(5, name="a"),
                        colour(5, name="b", alphaMode="BLEND"),
                        {"name": "coat", "extensions": {"KHR_materials_clearcoat": {"clearcoatTexture": {"index": 6}}}},
                        colour(7, name="flat")], seed)


def simple(seed):
    return glb([picture((256, 256), "RGB", 1000 + seed)], [colour(0, name="wood")], seed)


def section_convert():
    from app.core import glb_textures
    source = prop_glb()
    made = glb_textures.as_jpeg(source, quality=85)
    before, old = views_of(source)
    after, new = views_of(made)
    check("[1] JPEG are images 0 and 2", [i for i, image in enumerate(after["images"]) if image["mimeType"] == "image/jpeg"], [0, 2])
    check("[1] every other view keeps its bytes", [i for i, (a, b) in enumerate(zip(old, new)) if a != b], [0, 2])
    for doc in (before, after):
        for part in doc["bufferViews"]:
            part.pop("byteOffset"), part.pop("byteLength")
        for image in doc["images"]:
            image.pop("mimeType")
        doc.pop("buffers")
    check("[1] the JSON is else the same", before == after)
    a = np.asarray(Image.open(io.BytesIO(old[0])), float)[..., :3]
    b = np.asarray(Image.open(io.BytesIO(new[0])), float)
    check("[1] the size stays, the alpha goes", b.shape, (256, 256, 3))
    check("[1] the colours under alpha 0 stay", bool(np.abs(a.mean((0, 1)) - b.mean((0, 1))).max() < 2))
    check("[1] smaller", len(made) < len(source))
    check("[1] nothing left to do", glb_textures.as_jpeg(made, quality=85), None)
    kept, _ = views_of(glb_textures.as_jpeg(source, quality=85, glass=("wood",)))
    check("[1] a glass name keeps the alpha", [i for i, image in enumerate(kept["images"]) if image["mimeType"] == "image/jpeg"], [2])
    try:
        glb_textures.as_jpeg(b"no model", quality=85)
        check("[1] an unreadable file is a ValueError", False)
    except ValueError:
        check("[1] an unreadable file is a ValueError", True)


def far_glb():
    images = [picture((4096, 2048), "RGB", 1), picture((2048, 2048), "RGB", 2), picture((2048, 2048), "RGB", 3),
              picture((2048, 2048), "RGBA", 4), picture((512, 512), "RGB", 5)]
    body = colour(0, name="skin", normalTexture={"index": 2})
    body["pbrMetallicRoughness"]["metallicRoughnessTexture"] = {"index": 1}
    return glb(images, [body, colour(3, name="hair", alphaMode="MASK"), colour(4, name="eye")])


def section_far(source):
    from app.core import glb_textures
    made = glb_textures.for_distance(source, quality=85)
    _, old = views_of(source)
    gltf, new = views_of(made)
    pictures = [Image.open(io.BytesIO(data)) for data in new[:5]]
    check("[2] sizes", [p.size for p in pictures], [(1024, 512), (512, 512), (1024, 1024), (1024, 1024), (512, 512)])
    check("[2] the hair keeps its alpha", (pictures[3].mode, gltf["images"][3]["mimeType"]), ("RGBA", "image/png"))
    check("[2] a small one and the geometry stay", old[4:] == new[4:])
    check("[2] nothing left to do", glb_textures.for_distance(made, quality=85), None)


def request(version=""):
    from starlette.requests import Request
    return Request({"type": "http", "headers": [], "query_string": f"v={version}".encode()})


def section_library(root, stack):
    from app.blender import refine, runner
    from app.core import config, db, glb_delivery, http_files, model_texture_copies as copies, props, scene_recipe, sync_topics
    from app.core.model_store import write_sidecar
    db.init_schema()
    stack.enter_context(patch.object(runner, "is_available", return_value=False))
    stack.enter_context(patch.object(runner, "status", return_value={"usable": False}))
    stack.enter_context(patch.object(runner, "run", side_effect=AssertionError("unexpected Blender call")))
    stack.enter_context(patch.object(refine, "auto_lod_enabled", return_value=False))
    settings = {"image_generation.blender_meshopt_delivery": False}
    real = config.get
    stack.enter_context(patch.object(config, "get", side_effect=lambda key, *a: settings[key] if key in settings else real(key, *a)))

    def prop(name, data):
        pid = props.create_prop(name=name, width_m=1, height_m=1, depth_m=1)["id"]
        gallery = props.model_gallery(pid, 0)
        gallery.dir.mkdir(parents=True, exist_ok=True)
        target = gallery.new_path()
        target.write_bytes(data)
        write_sidecar(target, {"format": "glb", "tier": "full"})
        gallery.select(target.name, "full")
        return pid, target

    def sha16(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]

    told = []
    stack.enter_context(patch.object(sync_topics, "notify", side_effect=lambda topic, **kw: told.append(topic)))
    chair, chair_file = prop("Chair", simple(1))
    table, _ = prop("Table", simple(2))
    flat, _ = prop("Flat", glb([picture((8, 8), "RGB", 3)], [colour(0, name="wood")], 3))
    source = chair_file.read_bytes()
    first = props.model_version(chair)
    check("[3] before: the version of the stored file", first, sha16(chair_file))
    revision = props._author_revision(chair, props.read_sidecar(chair))
    stored = {p: p.stat().st_mtime_ns for p in chair_file.parent.iterdir()}
    chair_sig, flat_sig = scene_recipe._prop_dir_sig(chair), scene_recipe._prop_dir_sig(flat)
    library = scene_recipe._library_prop_sigs()
    check("[3] one signature of a prop", library[chair], chair_sig)
    old_token = scene_recipe.prop_lib_token()

    copies._first_tick = None
    with patch.object(copies.time, "monotonic", return_value=1000.0):
        copies.tick()
    with patch.object(copies.time, "monotonic", return_value=1299.0):
        copies.tick()
    check("[4] nothing while the world is starting", props.model_version(chair), first)
    settings["image_generation.blender_auto_retexture"] = False
    copies.run_pass()
    check("[4] nothing with the re-encode off", props.model_version(chair), first)
    del settings["image_generation.blender_auto_retexture"]
    props._generating.add(f"{chair}|0|x|")
    with patch.object(props, "_variant_carried", return_value=True):
        copies.run_pass()
    check("[4] nothing for a busy prop, a copy for a carried one",
          (props.model_version(chair) == first, copies.token("prop", chair), copies.token("prop", table) != ""), (True, "", True))
    props._generating.clear()
    copies._index = None
    for made in copies._root().iterdir():
        made.unlink()

    told.clear()
    with patch.object(copies.time, "monotonic", return_value=1300.0):
        copies.tick()
    second = props.model_version(chair)
    sha = hashlib.sha256(source).hexdigest()
    copy = copies.copy_of(sha)
    check("[3] afterwards: the version of the copy", second, sha16(copy))
    check("[3] another address", second != first)
    check("[3] the clients are told once for two props", (told, len(copies._published().copies)), (["world"], 2))
    check("[3] the stored files stay", {p: p.stat().st_mtime_ns for p in chair_file.parent.iterdir()} == stored and chair_file.read_bytes() == source)
    check("[3] the author revision stays", props._author_revision(chair, props.read_sidecar(chair)), revision)
    check("[3] the export takes the original", chair_file in props.export_files(chair) and copy not in props.export_files(chair))
    check("[3] the converted prop moves the scene, another does not",
          (scene_recipe._prop_dir_sig(chair) != chair_sig, scene_recipe._prop_dir_sig(flat) == flat_sig,
           scene_recipe.prop_lib_token() != old_token), (True, True, True))
    check("[3] still one signature of a prop", scene_recipe._library_prop_sigs()[chair], scene_recipe._prop_dir_sig(chair))
    answer = http_files.glb_file_response(chair_file, request(second), cache_control="public, max-age=3600")
    check("[3] the route answers the copy, for good", (Path(answer.path), "immutable" in answer.headers["cache-control"]), (copy, True))
    check("[3] under the stored name", chair_file.name in answer.headers["content-disposition"])
    answer = http_files.glb_file_response(chair_file, request(first), cache_control="public, max-age=3600")
    check("[3] the old address is no longer for good", "immutable" in answer.headers["cache-control"], False)
    answer = http_files.glb_file_response(chair_file, request(second), disposition="attachment")
    check("[3] a download is the original", Path(answer.path), chair_file)
    told.clear()
    with patch.object(copies.glb_textures, "as_jpeg", side_effect=AssertionError("converted twice")):
        copies.run_pass()
    check("[3] a second pass does nothing", (told, props.model_version(chair)), ([], second))
    copies._index = None
    check("[3] a restart knows the copies", props.model_version(chair), second)

    with patch.object(copies.glb_textures, "as_jpeg", side_effect=AssertionError("asked")):
        settings["image_generation.blender_auto_retexture"] = False
        copies.run_pass()
        del settings["image_generation.blender_auto_retexture"]
    bad, bad_file = prop("Bad", b"no model")
    tried = []
    convert = copies.glb_textures.as_jpeg
    with patch.object(copies.glb_textures, "as_jpeg", side_effect=lambda *a, **kw: tried.append(1) or convert(*a, **kw)):
        copies.run_pass()
        copies.run_pass()
    check("[4] an unreadable one is tried once and delivered", (len(tried), props.model_version(bad)), (1, sha16(bad_file)))
    chair_file.write_bytes(simple(7))
    check("[4] a replaced model is delivered as itself", props.model_version(chair), sha16(chair_file))
    copies.run_pass()
    check("[4] until the next pass", props.model_version(chair) not in (second, sha16(chair_file)))
    check("[4] a copy nobody has stays for a day", copy.is_file())
    os.utime(copy, (1, 1))
    copies.run_pass()
    check("[4] and goes then", copy.exists(), False)

    # A slot named after the conversion.
    alpha = glb([picture((256, 256), "RGBA", 50), picture((256, 256), "RGB", 51)], [colour(0, name="Wood"), colour(1, name="leg")], 9)
    pane, pane_file = prop("Pane", alpha)
    copies.run_pass()
    before = props.model_version(pane)

    def mimes():
        gltf, _ = views_of(copies.copy_of(hashlib.sha256(alpha).hexdigest()).read_bytes())
        return [image["mimeType"] for image in gltf["images"]]

    check("[4] no slot: both pictures are JPEG", mimes(), ["image/jpeg", "image/jpeg"])
    meta = props.read_sidecar(pane)
    meta[props.SLOTS_KEY], meta[props.SLOTS_AUTO_KEY] = [{"name": "wood", "kind": "material"}], False
    props._write_sidecar(pane, meta)
    copies.run_pass()
    check("[4] named as a slot: its picture keeps the alpha", mimes(), ["image/png", "image/jpeg"])
    check("[4] and the address moves", props.model_version(pane) not in (before, sha16(pane_file)))

    # One bad file, one bad sidecar and a full disk.
    trouble = [prop(name, simple(seed)) for name, seed in (("A one", 20), ("B two", 21), ("Z last", 22))]
    convert, read = copies._convert, copies._prop
    errors = {trouble[0][1]: RuntimeError("surprise"), trouble[1][1]: OSError("no space")}

    def broken(source, *args):
        if source in errors:
            raise errors[source]
        return convert(source, *args)

    def unreadable(pid):
        if pid == flat:
            raise RuntimeError("bad sidecar")
        return read(pid)

    with patch.object(copies, "_convert", side_effect=broken), patch.object(copies, "_prop", side_effect=unreadable):
        copies.run_pass()
    check("[4] errors leave the others alone", [copies.token("prop", pid) != "" for pid, _ in trouble], [False, False, True])
    copies.run_pass()
    check("[4] an OSError is tried again, another error is not", [copies.token("prop", pid) != "" for pid, _ in trouble], [False, True, True])
    section_places(sha16)
    section_meshopt_prop(settings, trouble[2])
    glb_delivery._hashes.clear()
    return settings


def section_places(sha16):
    from app.core import door_models, http_files, location_model3d as models, model_texture_copies as copies, scene_recipe
    from app.core.model_store import write_sidecar
    from app.models import world
    house = world.add_location(name="House", description="", rooms=[{"id": "hall", "name": "Hall"}])["id"]
    other = world.add_location(name="Other", description="", rooms=[])["id"]

    def model(room_id, seed):
        gallery = models._gallery(house, room_id)
        gallery.dir.mkdir(parents=True, exist_ok=True)
        target = gallery.new_path()
        target.write_bytes(simple(seed))
        write_sidecar(target, {"format": "glb", "tier": "full"})
        gallery.select(target.name, "full")
        return target

    def prints():
        return [scene_recipe._fingerprint_parts(world.get_location_by_id(ident), ident)[-2:] for ident in (house, other)]

    building, hall = model("", 30), model("hall", 31)
    before = prints()
    models._surface_building.add(f"{house}:hall")
    copies.run_pass()
    check("[7] the building has a copy, the busy room not yet",
          (models.model_version(house) != sha16(building), models.model_version(house, room_id="hall")), (True, sha16(hall)))
    models._surface_building.clear()
    copies.run_pass()
    version = models.model_version(house, room_id="hall")
    copy = copies.copy_of(hashlib.sha256(hall.read_bytes()).hexdigest())
    check("[7] now the room too", version, sha16(copy))
    answer = http_files.glb_file_response(hall, request(version))
    check("[7] the route answers the copy, for good", (Path(answer.path), "immutable" in answer.headers["cache-control"]), (copy, True))
    after = prints()
    check("[7] the scene of this place moves, the other's does not", (after[0][0] != before[0][0], after[1] == before[1]), (True, True))
    sig = "0123456789abcdef"
    door = door_models._root() / sig / "model.glb"
    door.parent.mkdir(parents=True)
    door.write_bytes(simple(32))
    door_models._pending.add((door_models._root(), sig))
    copies.run_pass()
    check("[7] nothing for a door being built", door_models.model_version(sig), sha16(door))
    door_models._pending.clear()
    copies.run_pass()
    last = prints()
    check("[7] a door has a copy and moves every scene",
          (door_models.model_version(sig) != sha16(door), last[0][1] != after[0][1], last[1][1] != after[1][1]), (True, True, True))


def stand_in(script, *, inputs, out_dir, **more):
    """The meshopt run: b"opt" + input."""
    assert script == "meshopt", script
    target = Path(out_dir) / "meshopt.glb"
    target.write_bytes(b"opt" + Path(inputs["model"]).read_bytes())
    return {"ok": True, "data": {}, "outputs": {"model": str(target)}}


def section_meshopt_prop(settings, prop):
    from app.blender import runner
    from app.core import glb_delivery, http_files, model_texture_copies as copies, props
    pid, stored = prop
    copy = copies.copy_of(hashlib.sha256(stored.read_bytes()).hexdigest())
    settings["image_generation.blender_meshopt_delivery"] = True
    with patch.object(runner, "status", return_value={"usable": True}), patch.object(runner, "run", side_effect=stand_in):
        version = props.model_version(pid)
        answer = http_files.glb_file_response(stored, request(version))
        check("[6] first the JPEG copy, not for good", (Path(answer.path), "immutable" in answer.headers["cache-control"]), (copy, False))
        glb_delivery._worker.submit(lambda: None).result(timeout=60)
        answer = http_files.glb_file_response(stored, request(version))
        check("[6] then its meshopt copy, for good", (Path(answer.path).read_bytes() == b"opt" + copy.read_bytes(),
                                                     "immutable" in answer.headers["cache-control"], props.model_version(pid) == version),
              (True, True, True))
    settings["image_generation.blender_meshopt_delivery"] = False


def section_figures(root, source, settings):
    from app.blender import runner
    from app.core import glb_delivery, glb_textures, model_texture_copies
    base = root / "world" / "characters" / "demo" / "model3d"
    for folder in (base / "low", base / "assembled" / "low", root / "world" / "other" / "low"):
        folder.mkdir(parents=True)
        (folder / "x.glb").write_bytes(source)
    (base / "x.glb").write_bytes(source)

    def drain():
        glb_delivery._worker.submit(lambda: None).result(timeout=60)

    for path in (base / "low" / "x.glb", base / "assembled" / "low" / "x.glb"):
        if path.parent.parent == base:
            check("[5] the first request serves the stored file", glb_delivery.delivery_path(path), path)
        drain()
        served = glb_delivery.delivery_path(path)
        check("[5] then the copy", served != path and served.stat().st_size < path.stat().st_size)
        check("[5] the stored file stays", path.read_bytes() == source)
        with path.open("rb") as opened:
            check("[5] the same for an opened file", glb_delivery.delivery_path(path, source=opened), served)
    _, views = views_of(served.read_bytes())
    check("[5] 1024 for the skin", Image.open(io.BytesIO(views[0])).size, (1024, 512))
    for path in (base / "x.glb", root / "world" / "other" / "low" / "x.glb"):
        drain()
        check("[5] everything else as stored", glb_delivery.delivery_path(path), path)
    marker = served.with_name(served.name + ".used")
    os.utime(marker, (1, 1))
    check("[5] the sweep takes an unused copy", (glb_delivery.sweep_cache(), served.exists()), (1, False))

    broken = base / "low" / "broken.glb"
    broken.write_bytes(glb([b"no picture at all"], [colour(0, name="skin")]))
    tries, shrink = [], glb_textures.for_distance
    with patch.object(glb_textures, "for_distance", side_effect=lambda *a, **kw: tries.append(1) or shrink(*a, **kw)):
        for _ in range(3):
            check("[5] an unreadable picture: as stored", glb_delivery.delivery_path(broken), broken)
            drain()
    check("[5] and tried once", (len(tries), len(list(glb_delivery._far_dir().glob("*.skip")))), (1, 1))

    settings["image_generation.blender_meshopt_delivery"] = True
    with patch.object(runner, "status", return_value={"usable": True}), patch.object(runner, "run", side_effect=stand_in):
        for name, ready in (("new", False), ("old", True)):
            figure = base / "low" / f"{name}.glb"
            figure.write_bytes(glb([picture((2048, 2048), "RGB", 60 + ready)], [colour(0, name="skin")], 5))
            sha = hashlib.sha256(figure.read_bytes()).hexdigest()
            first = figure
            if ready:
                first = glb_delivery._cache_dir() / f"{sha}.glb"
                first.parent.mkdir(parents=True, exist_ok=True)
                first.write_bytes(b"opt" + figure.read_bytes())
            check(f"[6] {name}: what there is while the far copy is made", glb_delivery.delivery_path(figure), first)
            drain()
            far = glb_delivery._far_dir() / f"{sha}.glb"
            check(f"[6] {name}: then the meshopt copy of the far copy",
                  glb_delivery.delivery_path(figure).read_bytes() == b"opt" + far.read_bytes())
            check(f"[6] {name}: nothing is made of the stored file", (glb_delivery._cache_dir() / f"{sha}.glb").exists(), ready)
    settings["image_generation.blender_meshopt_delivery"] = False

    current = glb_delivery._far_dir()
    textures = current.parent
    for name in ("far-0", "props-1", "models-0", "something"):
        (textures / name).mkdir()
        (textures / name / "x.glb").write_bytes(b"x")
    old_stage, new_stage = current / ".a.glb.1.tmp", current / ".a.glb.2.tmp"
    old_stage.write_bytes(b"x")
    new_stage.write_bytes(b"x")
    os.utime(old_stage, (1, 1))
    kept = {p.name for p in current.iterdir()} - {old_stage.name}
    check("[8] three folders and one stage file go", glb_delivery.sweep_cache(), 4)
    check("[8] the rest stays", ({p.name for p in textures.iterdir()}, {p.name for p in current.iterdir()}),
          ({current.name, model_texture_copies._root().name, "something"}, kept))


def main():
    with tempfile.TemporaryDirectory(prefix="smaller-textures-") as tmp, ExitStack() as stack:
        root = Path(tmp)
        os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(root / "world"), str(root / "instance")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        section_convert()
        far = far_glb()
        section_far(far)
        settings = section_library(root, stack)
        section_figures(root, far, settings)
    print(f"{len(FAILED)} failed" if FAILED else "all passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
