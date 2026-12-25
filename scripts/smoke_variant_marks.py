#!/usr/bin/env python3
"""Smoke: which objects of a variant are not as the base has them, for the views of the Game-Admin, and the media of its own it still lacks (app/core/variant_marks.py, app/core/variant_media.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_marks.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 7 and § 8. No model, no job: what would start one is replaced and only noted.
a) EVERY KIND. Two states of a world made of units alone: of each kind four objects, "same" (value 1 in both), "own" (1 in the base, 2 here), "mine" (only here), "gone" (only in the base). Expected
   of each kind with rows of its own: own "own", mine "only_here", gone counted as 1 hidden, the scenery as the flight_path it was, same not named. What lies in a room (room_item) and the cache door_model say nothing. An object in
   something is put into the parent "same" of the kind above, which so becomes "part"; a room "own" of a hidden place is not counted beside the place, nor is the model of the room "gone".
b) IN A WORLD: the writes of World Dev from smoke_world_dev_variant.py. By hand from its list of last writes: own are the hill, table t1, the lamp on the map, the flight path, the one variant of
   the sign (the screen says OPEN again, built anew: as it was; walk bounds and weather are values, no objects). Only here: sign on the wall, kiosk with its counter and its ground, a lamp in the hall and one in the shed, the light in the hall,
   the rule, the area, the kinds moss and grass, the light and the lamp on the map, the prop "New sign" with its variant. Part: P, its hall and shed, the mill, the prop of the sign. Hidden: lamp l1.
c) THE ROUTE: no session 401, a player 403, an ordinary world 422 and nothing read there. After each write of another kind (rule, place, room, area, height, prop file, picture file, item, character) the
   very next answer has the mark, and taking the write back takes it away; asked twice in a row with the ETag: 304, without a body. The route is no coroutine: it runs in a worker thread.
d) TIME: 16 places with 4 rooms of 6 props each and 160 props with a model file: the answer is there within 3 s, and the time is printed.
e) MEDIA. The base has a stool "an oak stool" with a model, an oak built by the server (generator tree), a crate with an uploaded model, a sign OPEN, a cup "a blue cup" with a picture and a mesh, pictures of P by day,
   by night, from the front and from the back and of its hall by day, and 3D models of P, its hall and its shed. Untouched: no row. Then other words for stool, oak, crate and cup, SHUT on the sign without building it,
   and other texts for P by day, the building of P, the hall by day and the shed. Expected, with the jobs: stool picture and model 2, sign 0 (out of date), cup picture 1, P day 1, P front 1, hall day 1, shed front 1 (the
   base has none, but a model), and the 3D models of P and of the shed 1 each, which wait for their picture: nine. None for the oak and the crate, whose words make no model; none for the night and the back of P, nor for the
   mesh of the cup, which follow their pictures; none for the model of R, which has a front of its own and no model in the base. Each request makes exactly that medium by the existing route, never a new variant; the front in place of the base's (the pictures by day are
   no backgrounds here, so there is nothing to replace).
   What runs is known by the thing itself, not by its name: asked by its job without a comparison (a job that is none: 422), other tasks for "Place" and "Cup" count for nothing. The same request again: 409, nothing begun;
   without ``once``, as the dialogs send it, it begins. Requests for the sign with the uid of another variant: 409. With an own front of P and of its hall, a picture of the cup and a model of the stool: left are day of P,
   day of the hall, front and model of the shed, and from the new pictures the back of P, the models of P and of the hall and the mesh of the cup. With an own back the model takes both views; with an own model its row is
   gone. Media off: said, and the six rows stay. What Improvements renders in the task of its step counts too, while it renders and no longer; when the database of the queue is locked, it renders without
   that note.
f) IN THE PAGES: a request is a save unless variantMarks.ts lists it. Every request of the pages with a word like check, preview, suggest or detect in its path is listed there, except the two that write; saves are not listed.
   And no line "hidden here" counts a kind that has no marks (room_item, door_model). What is sent with fetch says that it wrote, but for the catalogs of the marketplace and the picture of a profile, whose
   second request says it. The German of the three sentences with "hidden" says "ausgeblendet".
g) SEEN. The base shows of P one picture by day and one from the front (its model was made from it), of the hall one by day; the ground shows the front, which is a background as well: at night, without a picture of the night, P shows either. Then other texts for all three here. An own picture of each: made by the
   requests of "Own media" (the render is a constant), and in another variant uploaded and given its type. Both times: what shows P, the hall and the ground takes the own one, the stable pick and 20 random ones alike;
   no picture is listed any more; the 3D model is made from the own front, by its row and by Improvements. Given back to the base in a sync: the three of the base are seen again, nothing of them is own.
   Made and then changed in the base as well: a conflict of that picture, and the own one stays. Uploaded and then deleted, or given another type: the base's is seen again at once. With the text of the base an own picture is seen beside the
   base's, as in any world. An ordinary world: shown side by side, and nothing is asked.
   Moved to Q, which has a front of the base and other words for its building: P, hall and ground show the base's again, the ground of Q the own front alone. Moved back: a move takes a picture out of the backgrounds and its room,
   so only the front, which has its type, is the own one again; by night P then has the base's picture by day alone, for its front is put aside.
   What was put aside is noted in the place: neither the answers for players and admins nor an exported place name it, and a save of the page keeps it.
   By hand: day.png switched off and front.png without a type stay so when an own picture of their kind comes and goes; with every background switched off nothing comes back.
   Beside an uploaded picture by day the base changes the file of its own: no conflict, and with the uploaded one deleted the new file is seen. The base has day2.png instead of day.png by then: that one is. A view of the building is
   a conflict there, for it lost its type here. A sync that gives own pictures back, undone: the files, their types and rooms, the backgrounds and what was put aside are as before it. A room picture of the skill that describes rooms
   is settled too. The start of a server, which moves pictures nothing names to a backup, leaves the front that was put aside. A run of World Dev that made the picture by day of P, discarded: the base's is seen, everything as before.
"""
import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_routes as routes  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402
import smoke_world_dev_variant as first  # noqa: E402

check, HALL, SHED = worlds.check, worlds.HALL, worlds.SHED
URL = "/admin/variant/marks"
OWN, HERE, PART = "own", "only_here", "part"


def in_order(one):
    return json.dumps(one, sort_keys=True)


# --- inside a world ----------------------------------------------------------------------------------------------------

def marked(root):
    """The marks after the writes, with the ids by name."""
    from app.core import variant_marks
    first.writes(root)
    return {**variant_marks.marks(), "ids": first.ids()}


def ask(root):
    from app.core import variant_marks
    return variant_marks.marks()


async def _asked(root):
    import inspect
    from app.core.db import transaction
    from app.models import character, inventory, rules, terrain, world
    from app.routes import variant as route
    anonymous, player, admin = routes.clients()
    out = {"who": [(await c.get(URL)).status_code for c in (anonymous, player, admin)], "coroutine": inspect.iscoroutinefunction(route.get_marks), "steps": []}
    if out["who"][-1] != 200:
        out["said"] = [(await admin.get(URL)).json(), (await admin.get("/admin/variant/media")).status_code]
        return out

    def place(change):
        def write(back):
            one = world.get_location_by_id("P")
            change(one, back)
            assert worlds.save(one)
        return write

    def rename_hall(one, back):
        next(r for r in one["rooms"] if r["id"] == HALL)["name"] = "Hall" if back else "Ours"

    def area(back):
        terrain.delete_area("a1") if back else worlds.area("a1")

    def height(back):
        with transaction() as conn:
            conn.execute("DELETE FROM height_areas WHERE id='h1'") if back else conn.execute(
                "INSERT INTO height_areas (id, polygon, height_m, falloff_m, meta, created_at, updated_at) VALUES ('h1', '[[0,0],[9,0],[9,9]]', 2, 1, '{}', '', '')")

    def person(back):
        if back:
            with transaction() as conn:
                conn.execute("DELETE FROM characters WHERE name='demo-new'")
        else:
            assert character.save_character_profile("demo-new", {"name": "demo-new", "age": 30, "template": "human-default"}, create_new=True)

    key = inventory.get_item("item_key")
    steps = [("rule", "r1", OWN, lambda back: rules.update_rule("r1", {"text": "be kind" if back else "be quick"})),
             ("place", "P", OWN, place(lambda one, back: one.update(name="Place" if back else "Ours"))),
             ("room", f"P/{HALL}", OWN, place(rename_hall)),
             ("terrain_area", "a1", HERE, area), ("height_area", "h1", HERE, height),
             ("prop", "table", PART, lambda back: worlds.give_model(root, "table", "table" if back else "ours")),
             ("gallery_image", "P/1.png", OWN, lambda back: worlds.put(root, "world_gallery/P/1.png", "picture one" if back else "ours")),
             ("item", "item_key", OWN, lambda back: inventory.update_item("item_key", {"name": key["name"] if back else "Ours"})),
             ("character", "demo-new", HERE, person)]
    before = await admin.get(URL)
    out["first"] = before.json()["marks"]
    tag = before.headers["etag"]
    for kind, ident, expected, write in steps:
        said = []
        for back in (False, True):
            write(back)
            answer = await admin.get(URL, headers={"If-None-Match": tag})
            again = await admin.get(URL, headers={"If-None-Match": answer.headers["etag"]})
            said.append([answer.status_code, answer.json()["marks"].get(kind, {}).get(ident) if answer.status_code == 200 else None, again.status_code, len(again.content)])
            tag = answer.headers["etag"]
        out["steps"].append([kind, ident, expected, said])
    return out


def asked(root):
    return asyncio.run(_asked(root))


def big(root):
    from app.core import build_export, props
    for n in range(160):
        props.create_prop(name=f"Thing {n}", prop_id=f"thing{n}", width_m=1.0, depth_m=1.0, height_m=1.0)
        worlds.put(root, f"props/thing{n}/model.glb", worlds.glb(f"thing {n}") * 400)
    for i in range(16):
        assert worlds.save({"id": f"B{i}", "name": f"House {i}", "pos_x": 1000.0 + 50 * i, "pos_z": 900.0, "rooms": [
            {"id": f"B{i}-{r}", "name": f"Room {r}", "layout": {"x": 7 * r, "y": 0, "w": 6, "d": 4, "props": [
                worlds.placed(f"q{i}-{r}-{p}", f"thing{(i * 24 + r * 6 + p) % 160}", (0.5 + 0.8 * p, 2)) for p in range(6)]}} for r in range(4)]})
    return build_export.write_export()["number"]


def timed(root):
    from app.core import variant_marks
    from app.models import world
    place = world.get_location_by_id("B3")
    place["name"] = "Ours"
    assert worlds.save(place)
    out = []
    for _ in range(3):
        start = time.perf_counter()
        found = variant_marks.marks()
        out.append(round(time.perf_counter() - start, 2))
    return [out, found["marks"]]


def views(root):
    """What the browser smoke looks at: every view of the Game-Admin has something of its own and something hidden."""
    from app.models import character, scenery, terrain, world_lights
    from app.core import viaduct
    first.writes(root)
    via = scenery.save_scenery({"kind": "viaduct", "label": "High line", "spec": {"path": [[0, 50], [200, 50]], "deck_height_m": 6, "width_m": 5, "pillar_spacing_m": 20, "pillar_size_m": 1,
                                                                                  "style": sorted(viaduct.STYLES)[0]}})["id"]
    scenery.save_scenery({"kind": "train_line", "spec": {"viaduct_id": via, "interval_s": 60, "length_cars": 2, "speed_mps": 15, "direction": "forward"}})
    one = first.ids()
    assert terrain.delete_area(one["area"]) and world_lights.delete_world_light(one["light"])
    assert character.save_character_profile("demo-new", {"name": "demo-new", "age": 30, "template": "human-default"}, create_new=True)
    return one


PICTURES = {"day.png": "day", "night.png": "night", "front.png": "building-front", "back.png": "building-back", "hall.png": "day"}


def say(root, prop, **change):
    """Another word about the one variant of a prop, with its model as it is."""
    path = root / f"props/{prop}/sidecar.json"
    said = json.loads(path.read_text())
    said["model_variants"][0].update(change)
    path.write_text(json.dumps(said))


def furnish(root):
    from app.core import props
    from app.models import inventory, world
    worlds.make_base(root)
    worlds.make_sign(root)
    props.create_prop(name="Stool", prop_id="stool", width_m=0.4, depth_m=0.4, height_m=0.5, description="an oak stool")
    worlds.give_model(root, "stool", "an oak stool")
    cup = inventory.add_item("Cup")["id"]
    assert inventory.update_item(cup, {"image_prompt": "a blue cup"})
    worlds.put(root, f"items/{cup}/cup.png", "a blue cup")
    assert inventory.replace_item_image(cup, "cup.png")
    worlds.put(root, f"items/{cup}/model.glb", worlds.glb("a blue cup"))
    for name, text in (("oak", "an old oak"), ("crate", "a wooden crate")):
        props.create_prop(name=name.title(), prop_id=name, width_m=1.0, depth_m=1.0, height_m=1.0, description=text)
        worlds.give_model(root, name, text)
    say(root, "oak", generator="tree")
    worlds.put(root, "props/crate/model.json", json.dumps({"source": "upload"}))
    for subject in ("building", f"room_{HALL}", f"room_{SHED}"):
        worlds.put(root, f"locations/P/model3d/{subject}.glb", worlds.glb(subject), 1_700_000_000)
        worlds.put(root, f"locations/P/model3d/{subject}.json", json.dumps({"source": "generated"}))
    for name in PICTURES:
        worlds.put(root, f"world_gallery/P/{name}", f"the base's {name}")
    worlds.put(root, "world_gallery/P/gallery_meta.json", json.dumps({"image_types": PICTURES, "rooms": {"hall.png": HALL}}))
    place = world.get_location_by_id("P")
    place.update(description="a house", image_prompt_day="a house by day", image_prompt_building="a wooden house")
    rooms = {r["id"]: r for r in place["rooms"]}
    rooms[HALL].update(description="a hall", image_prompt_day="a hall by day")
    rooms[SHED]["description"] = "a shed"
    assert worlds.save(place)
    return [worlds.write_export(root), cup]


def describe(root, cup):
    """Other texts than the base's, with its pictures and models."""
    from app.core import sign_props
    from app.models import inventory, world
    say(root, "stool", description="a red stool")
    say(root, "oak", description="a young oak")
    say(root, "crate", description="a painted crate")
    say(root, "neon", sign={**sign_props.signs("neon")[0], "text": "SHUT"})
    assert inventory.update_item(cup, {"image_prompt": "a red cup"})
    place = world.get_location_by_id("P")
    place.update(image_prompt_day="a house in the rain", image_prompt_building="a ruin")
    rooms = {r["id"]: r for r in place["rooms"]}
    rooms[HALL]["image_prompt_day"] = "a dark hall"
    rooms[SHED]["description"] = "a burnt shed"
    assert worlds.save(place)
    worlds.put(root, "world_gallery/R/ridge.png", "our ridge")
    world.set_gallery_image_type("R", "ridge.png", "building-front")


SEEN = {"day.png": ("day", ""), "front.png": ("building-front", ""), "hall.png": ("day", HALL)}


def pictured(root):
    from app.models import world
    worlds.make_base(root)
    for name in SEEN:
        worlds.put(root, f"world_gallery/P/{name}", f"the base's {name}")
    worlds.put(root, "world_gallery/P/gallery_meta.json", json.dumps({"image_types": {name: kind for name, (kind, _) in SEEN.items()}, "rooms": {"hall.png": HALL}}))
    worlds.put(root, "locations/P/model3d/building.glb", worlds.glb("building"), 1_700_000_000)
    worlds.put(root, "locations/P/model3d/building.json", json.dumps({"source": "generated", "source_image": "front.png"}))
    place = world.get_location_by_id("P")
    place.update(description="a house", image_prompt_day="a house by day", image_prompt_building="a wooden house", background_images=["day.png", "front.png", "hall.png"])
    next(r for r in place["rooms"] if r["id"] == HALL).update(description="a hall", image_prompt_day="a hall by day")
    assert worlds.save(place)
    return worlds.write_export(root)


def in_q(root):
    """Q has a picture from the front as well."""
    worlds.put(root, "world_gallery/Q/q.png", "the base's q.png")
    worlds.put(root, "world_gallery/Q/gallery_meta.json", json.dumps({"image_types": {"q.png": "building-front"}}))
    return worlds.write_export(root)


def other_day(root):
    worlds.put(root, "world_gallery/P/day.png", "the base's new day.png")
    return worlds.write_export(root)


def picks(where="P"):
    """What is seen of P, its hall and its ground: the stable pick, and the set of 20 random ones."""
    from types import SimpleNamespace
    from app.models import world
    world.game_time = lambda: SimpleNamespace(is_day=lambda: True)

    def said(**more):
        path = world.get_background_path(where, **more)
        return path.read_text() if path else None
    out = {name: [said(room=room, stable=True), sorted({said(room=room) for _ in range(20)})] for name, room in (("place", ""), ("hall", HALL), ("ground", "__ground__"))}
    world.game_time = lambda: SimpleNamespace(is_day=lambda: False)
    return {**out, "at night": [said(stable=True), sorted({said() for _ in range(20)})]}


def own_picture(how, name):
    """An own picture beside this one of the base -> its name."""
    from types import SimpleNamespace
    from app.core import location_gallery, variant_media
    from app.imagegen import routing, service
    kind, room = SEEN[name]
    if how == "make":
        about = ["room", f"P/{HALL}"] if room else ["place", "P"]
        row = next(row for row in variant_media.rows()["rows"] if [row["kind"], row["id"]] == about and row["medium"] == kind)
        backend = SimpleNamespace(name="none", api_type="none", model="")
        service.get_image_service = lambda: SimpleNamespace(enabled=True, pool=None)
        routing.run_routed = lambda *a, **k: ({"images": [f"own {name}".encode()], "backend": backend, "full_prompt": "a prompt", "params": {}, "warnings": []}, None)
        return asyncio.run(location_gallery.generate_gallery_image_core("P", row["make"]["body"]))["image"]
    time.sleep(1.1)         # an uploaded picture is named by the second
    mine = location_gallery.save_uploaded_background("P", "x.png", f"own {name}".encode(), room)["image"]
    location_gallery.assign_gallery_image_type("P", mine, kind)
    return mine


def tell(texts=True):
    from app.models import world
    place = world.get_location_by_id("P")
    if texts:
        place.update(image_prompt_day="a house in the rain", image_prompt_building="a ruin")
        next(r for r in place["rooms"] if r["id"] == HALL)["image_prompt_day"] = "a dark hall"
    assert worlds.save(place)


def deviations():
    """What the lists name of pictures and of the place itself."""
    from app.core import variant_page, variant_sync
    lists = variant_page.to_decide(variant_sync.compare())
    return {change: [row for row in rows if row["kind"] in ("gallery_image", "place")] for change, rows in lists.items()}


def seen(root, how):
    from app.core import variant_media, variant_sync
    from app.core.improvements.types import subjects
    from app.core.variant_decide import parse
    calls = worlds.no_jobs() if how == "upload" else []
    out = {"before": picks()}
    tell()
    mine = {name: own_picture(how, name) for name in SEEN}
    out["seen"], out["listed"] = picks(), [[row["kind"], row["medium"], (row["make"] or {}).get("body", {}).get("source_image")] for row in variant_media.rows()["rows"]]
    out["front"], out["source"] = mine["front.png"], subjects.building_source_image("P")
    out["in place"] = [mine[name] == name for name in SEEN]
    lists = deviations()
    rows = [(change, row) for change in ("own", "only_here") for row in lists[change] if row["kind"] == "gallery_image" and row["id"].split("/")[1] in mine.values()]
    variant_sync.sync(parse([{"change": change, "kind": row["kind"], "id": row["id"], "take": "base", "mark": row["mark"]} for change, row in rows]))
    out["given back"] = [len(rows), picks()]
    left = deviations()
    out["left"] = [[change, row["kind"], row["fields"]] for change in ("conflict", "own", "only_here") for row in left[change]]
    return [out, calls]


def deleted(root):
    from app.core import location_gallery
    tell(texts=False)
    beside = own_picture("upload", "day.png")
    out = {"same text": picks()["place"]}
    location_gallery.delete_gallery_image("P", beside)
    tell()
    for name in SEEN:
        location_gallery.delete_gallery_image("P", own_picture("upload", name))
    out["deleted"] = picks()
    moved = own_picture("upload", "day.png")
    out["day"] = picks()["place"]
    location_gallery.assign_gallery_image_type("P", moved, "night")
    out["night"] = picks()["place"]
    location_gallery.assign_gallery_image_room("P", own_picture("upload", "day.png"), SHED)
    out["shed"] = picks()["place"]
    return out


def exactly():
    """Everything that says what is seen of P."""
    from app.core.paths import get_storage_dir
    from app.models import world
    place = world.get_location_by_id("P")
    folder = get_storage_dir() / "world_gallery/P"
    return {**{path.name: json.loads(path.read_text()) if path.suffix == ".json" else path.read_text() for path in sorted(folder.iterdir())},
            **{key: place.get(key) for key in ("background_images", "pictures_aside")}}


def moved(root):
    from app.models import world
    tell()
    quarry = world.get_location_by_id("Q")
    assert worlds.save({**quarry, "image_prompt_building": "a flooded quarry"})
    ground_of_q = lambda: picks("Q")["ground"]  # noqa: E731
    out = {"q": [ground_of_q()]}
    there = {name: world.move_gallery_image("P", "Q", own_picture("upload", name)) for name in SEEN}
    out["away"] = picks()
    out["q"].append(ground_of_q())
    for name in there.values():
        assert world.move_gallery_image("Q", "P", name)
    out["back"] = picks()
    out["q"].append(ground_of_q())
    return out


def by_hand(root):
    from app.core import location_gallery
    from app.models import world
    tell()
    out = {}
    assert not world.toggle_background_image("P", "day.png")
    location_gallery.assign_gallery_image_type("P", "front.png", "")
    for name in ("day.png", "front.png"):
        location_gallery.delete_gallery_image("P", own_picture("upload", name))
    out["the base's off"] = [exactly()["background_images"], exactly()["gallery_meta.json"]["image_types"]]
    mine = own_picture("upload", "hall.png")
    location_gallery.clear_location_backgrounds("P")
    location_gallery.delete_gallery_image("P", mine)
    out["all off"] = exactly()["background_images"]
    return out


def one_by_one(root):
    """The own pictures of the hall and of P by day go, in this order; the own front is still seen."""
    from app.core import location_gallery
    tell()
    before, mine = exactly()["background_images"], {name: own_picture("upload", name) for name in SEEN}
    for name in ("hall.png", "day.png"):
        location_gallery.delete_gallery_image("P", mine[name])
    return [[one for one in names if one in ("day.png", "hall.png")] for names in (before, exactly()["background_images"])]


def handed_out(root):
    import io
    import zipfile
    from app.core import content_io, worldmap_payload
    from app.models import world
    tell()
    own_picture("upload", "day.png")
    noted = lambda: [mark["name"] for mark in world.get_location_by_id("P").get("pictures_aside") or []]  # noqa: E731
    out = {"noted": noted()}
    said = [json.dumps(worldmap_payload.build_locations_payload("", is_admin=admin)) for admin in (False, True)]
    with zipfile.ZipFile(io.BytesIO(content_io.export_location_to_zip("P"))) as pack:
        said.append(pack.read("db/location.json").decode())
    out["said"], out["names the place"] = ["pictures_aside" in one for one in said], all('"P"' in one for one in said)
    asyncio.run(_saved_again(worldmap_payload.build_locations_payload("", is_admin=True)["locations"]))
    out["after a save"] = noted()
    return out


async def _saved_again(places):
    """The page sends a place back as it got it."""
    from app.routes import world as routes_of_the_world

    class Sent:
        headers = {}

        async def json(self):
            return next(place for place in places if place["id"] == "P")
    await routes_of_the_world.create_location_route(Sent())


def other_front(root):
    worlds.put(root, "world_gallery/P/front.png", "the base's new front.png")
    return worlds.write_export(root)


def own_front(root):
    tell()
    return own_picture("upload", "front.png")


def started(root):
    """What a start of the server does to the galleries."""
    from app.models import world
    before = exactly()
    world.cleanup_orphan_backgrounds()
    world.move_orphan_gallery_files()
    return exactly() == before


def two_days(root, step):
    """An own picture by day of P; the base changes the file of its own one, and later has another picture instead."""
    from app.core import location_gallery, variant_sync, variant_undo
    from app.core.variant_decide import parse
    if step == "own":
        tell()
        return own_picture("upload", "day.png")
    if step == "undone":
        before = exactly()
        variant_sync.sync()
        variant_undo.undo()
        return exactly() == before
    if step == "conflicts":
        variant_sync.sync()
        return [[row["id"] for row in deviations()["conflict"]], picks()["place"]]
    if step == "keep":
        variant_sync.sync(parse([{"change": "conflict", "kind": row["kind"], "id": row["id"], "take": "variant", "mark": row["mark"]} for row in deviations()["conflict"]]))
        return [[row["id"] for row in deviations()["conflict"]], picks()["place"]]
    location_gallery.delete_gallery_image("P", step)
    return picks()["place"]


def new_day(root):
    from app.core import location_gallery
    from app.models import world
    location_gallery.delete_gallery_image("P", "day.png")
    worlds.put(root, "world_gallery/P/day2.png", "the base's day2.png")
    location_gallery.assign_gallery_image_type("P", "day2.png", "day")
    world.toggle_background_image("P", "day2.png")
    return worlds.write_export(root)


def described(root):
    """The room picture of the skill that describes a room, in the hall and without a type; the base has one like that as well."""
    import threading
    from types import SimpleNamespace
    from app.core import location_gallery
    from app.imagegen import routing, service
    from app.skills.describe_room_skill import DescribeRoomSkill
    service.get_image_service = lambda: SimpleNamespace(enabled=True, pool=None)
    routing.run_routed = lambda *a, **k: (([b"own hall.png"], SimpleNamespace(name="none", api_type="none", model=""), "a prompt"), None)
    routing.route_meta = lambda *a: {}
    before = set(exactly()["prompts.json"]) if "prompts.json" in exactly() else set()
    tell()
    DescribeRoomSkill._trigger_room_image("P", HALL)
    for thread in threading.enumerate():
        if thread.name.endswith("(_generate)"):
            thread.join(30)
    out = [picks()["hall"]]
    for name in set(exactly()["prompts.json"]) - before:
        location_gallery.delete_gallery_image("P", name)
    return [*out, picks()["hall"]]


def plain_hall(root):
    from app.core import location_gallery
    location_gallery.assign_gallery_image_type("P", "hall.png", "")
    return worlds.write_export(root)


def undone(root, how):
    """Own pictures given back in a sync, and that sync undone: what is different."""
    from app.core import variant_sync, variant_undo
    from app.core.variant_decide import parse
    tell()
    mine = [own_picture(how, name) for name in SEEN]
    before, shown = exactly(), picks()
    rows = [(change, row) for change in ("own", "only_here") for row in deviations()[change] if row["kind"] == "gallery_image" and row["id"].split("/")[1] in mine]
    variant_sync.sync(parse([{"change": change, "kind": row["kind"], "id": row["id"], "take": "base", "mark": row["mark"]} for change, row in rows]))
    back = picks()
    variant_undo.undo()
    after = exactly()
    return [back, {key: [before.get(key), after.get(key)] for key in {*before, *after} if before.get(key) != after.get(key)}, picks() == shown]


def dev_run(root):
    """A run of World Dev that gives P another text and makes its pictures anew, and is discarded: [the discard, what is seen before it and after it, what is different]."""
    from types import SimpleNamespace
    from app.core import task_queue, world_dev_media as media, world_dev_runs as runs
    from app.imagegen import routing, service
    service.get_image_service = lambda: SimpleNamespace(enabled=True, pool=None)
    routing.run_routed = lambda *a, **k: ({"images": [b"own picture"], "backend": SimpleNamespace(name="none", api_type="none", model=""), "full_prompt": "a prompt", "params": {}, "warnings": []}, None)
    media.route_check = lambda *a, **k: None
    media.PRODUCERS["location_mesh"] = lambda *a: ("", [])
    queue = task_queue.get_task_queue()
    queue._started = True
    queue.submit = lambda task, payload=None, *a, **k: (media.run_lane(payload or {}) if task == media.TASK_TYPE else None) or "fake"
    before, was = exactly(), picks()
    patch = {"image_prompt_day": "a house in the rain", "image_prompt_building": "a ruin"}
    manager = worlds.dev_manager([f'<tool name="update_location">{json.dumps({"id": "P", "patch": patch})}</tool>', "Done."])

    async def play():
        run = await manager.start("a task", "a model", "a provider", "u1", media_enabled=True)
        for _ in range(3000):
            if runs.get_run(run)["status"] != "running" and not manager.is_busy(run):
                break
            await asyncio.sleep(0.02)
        between = picks()
        steps = [[row["kind"], [[step["id"], step["status"], step.get("note")] for step in row["steps"]]] for row in runs.media_rows(run)]
        return steps, between, await manager.discard(run)
    steps, between, complete = asyncio.run(play())
    after = exactly()
    return {"steps": steps, "between": between, "complete": complete, "was": was == picks(), "different": {key: [before.get(key), after.get(key)] for key in {*before, *after} if before.get(key) != after.get(key)}}


def made_day(root):
    tell()
    return own_picture("make", "day.png")


def after_that(root):
    from app.core import variant_sync
    variant_sync.sync()
    return [[row["id"] for row in deviations()["conflict"]], picks()["place"]]


def side_by_side(root):
    from app.core import variant_base
    asked = []
    for name in ("object_base", "object_now"):
        setattr(variant_base, name, lambda *a: asked.append(a))
    tell()
    own_picture("upload", "day.png")
    return [picks()["place"], asked]


def media(root, cup):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import (
        item_images, item_mesh, location_gallery, location_model3d, props, task_queue, variant_base, variant_media)
    from app.core.auth_dependency import require_admin
    from app.imagegen import base as imagegen
    from app.models import inventory, world
    from app.routes import inventory as inventory_routes, prop_variants, variant as variant_routes, world as world_routes
    called, queue = worlds.no_jobs(), task_queue.get_task_queue()

    def found():
        return variant_media.rows()["rows"]

    def named(row):
        return [row["kind"], row["id"].split("/")[-1] if row["kind"] == "room" else row["id"].split("/")[0], row["medium"]]

    def brief(rows):
        return sorted([*named(row), row["why"], row["jobs"], row["running"]] for row in rows)

    def runs(rows):
        return sorted(named(row) for row in rows if row["running"])

    out = {"untouched": found()}
    out["uid"] = props._variant_list(props.read_sidecar("stool"))[0]["uid"]
    describe(root, cup)
    rows = found()
    out["changed"] = brief(rows)
    out["first the picture"] = sorted(named(row) for row in rows if not row["make"])

    asked_for = []
    props.trigger_generation = lambda prop, **how: asked_for.append(["prop", prop, {k: v for k, v in how.items() if k == "variant" or v and k != "tier"}]) or True

    async def picture(name, data):
        asked_for.append(["place", name, {k: v for k, v in data.items() if v and k not in ("_batch_track_id", "once")}])
        return {}
    location_gallery.generate_gallery_image_core = picture
    item_images.generate_item_image_sync = lambda ident, overrides=None, **more: asked_for.append(["item picture", ident, overrides]) or True
    item_mesh._generate_worker = lambda ident, image, *more: asked_for.append(["item mesh", ident, Path(image).name])
    location_model3d._run = lambda place, source, backend, room, *more: asked_for.append(["place model", place, room, source, more[-1]])
    app = FastAPI()
    for module in (prop_variants, world_routes, inventory_routes, variant_routes):
        app.include_router(module.router)
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}

    def ask(requests):
        """[statuses, what was begun]"""
        statuses = []
        with TestClient(app) as client:
            for how in requests:
                statuses.append(client.request(how["method"], how["path"], json=how["body"]).status_code)
            time.sleep(0.5)         # what is begun in the background
        done = sorted(asked_for, key=in_order)
        asked_for.clear()
        return [sorted(statuses), done]

    def make(rows):
        return ask([row["make"] for row in rows if row["make"]])

    def finish():
        for task in list(queue.list_tasks_of_type("image_gen")):
            queue.track_finish(task["task_id"])

    def asked_running(rows):
        """What the page asks while something runs, and how many comparisons that takes."""
        compared, real = [], variant_base.base_and_now
        variant_base.base_and_now = lambda *a, **k: compared.append(1) or real(*a, **k)
        try:
            with TestClient(app) as client:
                said = client.get("/admin/variant/media/running", params={"job": [str(row.get("job")) for row in rows]})
            if said.status_code != 200:
                return said.status_code
            jobs = said.json()["running"]
            return [said.json()["media_enabled"], sorted(named(row) for row in rows if row["job"] in jobs), len(compared)]
        finally:
            variant_base.base_and_now = real

    out["made"] = make(rows)
    out["variants"] = len(props._variant_list(props.read_sidecar("stool")))
    out["after the sign"] = [row[1] for row in brief(found()) if row[0] == "prop_variant"]
    out["running"], out["asked"] = runs(found()), asked_running(rows)
    pictures = [row for row in rows if row["make"] and row["make"]["path"].endswith(("/gallery", "/generate-image"))]
    out["twice"] = make(pictures)
    out["on purpose"] = ask([{**row["make"], "body": {k: v for k, v in row["make"]["body"].items() if k != "once"}} for row in pictures])
    finish()
    with TestClient(app) as client:
        out["no job"] = [client.get("/admin/variant/media/running", params={"job": job}).status_code for job in ("", "x", "[]", '["gallery"]', '["model", "P", ""]', '["prop", "none", "none"]')]
    neon = next(row for row in rows if row["id"].startswith("neon"))["make"]
    other = [{"method": method, "path": f"/world/props/{prop}/variants/0/{path}?variant_uid=other", "body": body} for method, prop, path, body in (
        ("PUT", "neon", "sign", neon["body"]), ("PUT", "neon", "motion", {"kind": "screen", "spec": {}}), ("POST", "neon", "motion/pictures", {}), ("POST", "neon", "house/build", {}))]
    out["another variant"] = ask(other)
    # of the same names, for other media
    for name in ("Place", "Cup"):
        queue.track_start("image_gen", "Something else", agent_name=name)
    out["others"] = runs(found())
    finish()

    for name, kind, room in (("front2.png", "building-front", ""), ("hallfront.png", "building-front", HALL)):
        worlds.put(root, f"world_gallery/P/{name}", name)
        if room:
            world.set_gallery_image_room("P", name, room)
        location_gallery.assign_gallery_image_type("P", name, kind)
    worlds.put(root, f"items/{cup}/red.png", "a red cup")
    assert inventory.replace_item_image(cup, "red.png")
    worlds.give_model(root, "stool", "a red stool")
    rows = found()
    out["later"] = brief(rows)
    now = [row for row in rows if row["medium"] in ("building-back", "model", "3D model")]
    out["made later"] = make(now)
    out["running later"] = runs(found())
    out["twice later"] = make(now)
    finish()
    worlds.put(root, "world_gallery/P/back2.png", "back")
    location_gallery.assign_gallery_image_type("P", "back2.png", "building-back")
    out["with its back"] = [row["make"]["body"].get("view_images") for row in found() if named(row) == ["place", "P", "3D model"]]
    worlds.put(root, "locations/P/model3d/building_1700000100.glb", worlds.glb("our building"), int(time.time()) + 5)
    out["with its model"] = [named(row) for row in found() if named(row) == ["place", "P", "3D model"]]
    out["on"] = variant_media.rows()["media_enabled"]
    imagegen.media_generation_enabled = lambda: False
    off = variant_media.rows()
    out["off"] = [off["media_enabled"], len(off["rows"])]
    out["jobs"] = called
    return out


def by_the_queue(root, cup):
    """Improvements renders the picture of the cup in the task of its step: [while it renders, asked for a second time meanwhile, afterwards, whether it renders a second time while the database of the queue takes no note, the state of that task]."""
    import threading
    from app.core import item_images, task_queue
    from app.imagegen import routing
    from app.models import inventory
    queue, renders, go_on = task_queue.get_task_queue(), threading.Event(), threading.Event()

    def render(*args, **more):
        renders.set()
        assert go_on.wait(30)
        return ([], None), None         # no picture came: nothing is stored
    routing.run_routed = render
    queue.register_handler("improvement_step", lambda payload: item_images.generate_item_image_sync(cup, raise_errors=True, track=False))
    queue.start()
    step = queue.submit("improvement_step", {"improvement_id": "i1", "candidate_key": f"item:{cup}"}, max_retries=0)
    making = lambda: queue.is_making(("item image", cup))  # noqa: E731
    assert renders.wait(30)
    out = [making(), item_images.start_task(inventory.get_item(cup), alone=True)]
    go_on.set()

    def ended(task):
        for _ in range(300):
            if queue.task_status(task) in ("completed", "failed"):
                break
            time.sleep(0.02)
        return queue.task_status(task)
    ended(step)
    out.append(making())

    def locked(*args):
        raise sqlite3.OperationalError("database is locked")
    queue.now_making = locked
    renders.clear()
    step = queue.submit("improvement_step", {"improvement_id": "i1", "candidate_key": f"item:{cup}"}, max_retries=0)
    return [*out, renders.wait(30), ended(step)]


ROLES = {**worlds.ROLES, **first.ROLES, **{f.__name__: f for f in (marked, ask, asked, big, timed, furnish, describe, views, media, by_the_queue, pictured, other_day, seen, deleted, moved, by_hand, handed_out, one_by_one, two_days, new_day, other_front, own_front, started, in_q, described, plain_hall, undone, dev_run, made_day, after_that, side_by_side)}}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args, **more):
    return worlds.run(root, role, *args, script=__file__, **more)


def follower(base, name):
    root = worlds.new_variant(base.parent, base, name, json.loads((base / "build_export/world.json").read_text())["id"])
    run(root, "fill")
    return root


def every_kind():
    from app.core import variant_base, variant_marks, variant_units as vu
    kinds = sorted({*(record.kind for record in vu.RECORDS.values()), *vu.PARENTS, "prop", "ui_file", "door_model", "file", "character"})
    base, now = {}, {}

    def inside(kind):
        """The parts of the ids in front: each time the object "same" of the kind above."""
        return (*inside(vu.PARENTS[kind]), "same") if kind in vu.PARENTS else ()

    for kind in kinds:
        for name, sides in (("same", (1, 1)), ("own", (1, 2)), ("mine", (None, 2)), ("gone", (1, None))):
            for units, value in zip((base, now), sides):
                if value is not None:
                    ident = vu.object_id(*inside(kind), name)
                    units.update({(kind, ident, vu.PRESENT): True, (kind, ident, "zz_value"): value})
    base[("room", "gone/own", vu.PRESENT)] = True
    base[("scenery", "gone", "kind")] = "flight_path"
    kept, variant_base.base_and_now = variant_base.base_and_now, lambda: (base, now)
    try:
        said = variant_marks.marks()
    finally:
        variant_base.base_and_now = kept
    silent, above = {"room_item", "door_model"}, set(vu.PARENTS.values())
    for kind in kinds:
        front = inside(kind)
        expected = {} if kind in silent else {vu.object_id(*front, "own"): OWN, vu.object_id(*front, "mine"): HERE, **({vu.object_id(*front, "same"): PART} if kind in above else {})}
        check(f"a) {kind}", (said["marks"].get(kind, {}), said["hidden"].get("flight_path" if kind == "scenery" else kind, 0)), (expected, 0 if kind in silent or kind == "place_model" else 1))
    print(f"         {len(kinds)} kinds")


#: Requests whose path is put together elsewhere: as which path they go out.
GOES_OUT_AS = {"${URL}/preview": "/admin/variant/preview", "${URL}/sync": "/admin/variant/sync", "${imgUrl(f)}/detect-characters": "/characters/x/images/y.png/detect-characters",
               "${imgUrl(f)}/suggest-animate-prompt": "/characters/x/images/y.png/suggest-animate-prompt", "${path}/check-placement": "/world/props/x/check-placement",
               "${path}/validate": "/world/props/x/validate", "${path}/propose": "/world/locations/x/hull/propose", "${path}/suggest": "/characters/x/figure/template/y/suggest",
               "${path}/preview": "/characters/x/figure/template/y/preview"}
SOUNDS_LIKE_A_QUESTION = re.compile("validate|check|preview|propose|suggest|detect|estimate|describe|resolve|classif|compose|inspect|enhance|assist|sync|status|prepare")
#: ... but it writes: the suggested mounts are stored with the props, the state of a take with the clip library.
WRITES = {"/world/props/mount-classify", "/assets/clip-catalog/x/status"}
SAVES = ("/world/locations/x", "/world/props/x/bulk", "/world/props/x/variants/0/generate", "/world/scenery", "/world/surface-textures/x/meta", "/rules/x", "/poses", "/characters/create",
         "/inventory/items/x/generate-image", "/characters/x/profile", "/characters/x/figure/template/y/real-drape", "/characters/x/base-body/postprocess", "/quests/import", "/assets/clips-inbox/import", "/world-dev/free/x/discard")


def in_the_pages():
    """What the pages send, and which kinds their lines about hidden objects count."""
    from app.core import variant_units as vu
    source = {path: path.read_text() for folder in ("frontend/src", "packages/player-ui/src") for path in sorted((ROOT / folder).rglob("*.ts*"))}
    marks = source[ROOT / "frontend/src/lib/variantMarks.ts"]
    listed = re.search(r"const NO_SAVE = \[\n(.*?)\n\]", marks, re.DOTALL)
    no_save = [re.compile(line.strip()[1:-2].replace("\\/", "/")) for line in listed.group(1).splitlines()] if listed else []
    asks = lambda path: any(one.search(path) for one in no_save)  # noqa: E731
    seen, wrong = 0, []
    for path, text in source.items():
        for quote, said in re.findall(r"\bapi(?:Post|PostForm|Put|Patch)\s*(?:<(?:[^()]|\([^)]*\))*?>)?\(\s*([`'])(.*?)\1", text):
            said = re.sub(r"(\?.*|\$\{(inLang|qs|q)\}.*)$", "", said)
            if not SOUNDS_LIKE_A_QUESTION.search(said):
                continue
            seen += 1
            goes = re.sub(r"\$\{[^}]*\}", "x", said) if said.startswith("/") else GOES_OUT_AS.get(said, "")
            if asks(goes) == (goes in WRITES):
                wrong.append(f"{path.name}: {said}")
    check(f"each of {seen} requests that sound like a question is listed as one, or known to write", (wrong, seen > 30), ([], True))
    check("a save is none", [path for path in SAVES if asks(path)], [])
    quiet = [path.name for path, text in source.items() for said in re.findall(r"\bfetch\(([^;]*?method: '(?:POST|PUT|PATCH|DELETE)'[^;]*?)\)\n", text) if "announceWrite" not in text
             and not re.match(r"\s*['`]/api/content/", said) and path.name not in ("api.ts", "FieldImage.tsx")]
    check("an upload or a stream sent by hand says that it wrote", quiet, [])
    check("the lights of the map as well", re.findall(r"kinds=\{\['world_light'\]\}|markOf\(marks, 'world_light', row\.id\)", source[ROOT / "frontend/src/tabs/world/LightEditors.tsx"]),
          ["kinds={['world_light']}", "markOf(marks, 'world_light', row.id)"])
    german = json.loads((ROOT / "shared/languages/de.json").read_text())["translations"]
    page = "".join(text for path, text in source.items() if path.parent.name == "variant" or path.name.startswith(("VariantMark", "variantMarks")))
    said = [german.get(key, "") for key in dict.fromkeys(re.findall(r"'([^'\n]*[Hh]idden[^'\n]*)'", page)) if key != "hidden"]
    check("in German hidden is one word", (len(said), [one for one in said if "ausgeblendet" not in one]), (3, []))
    counted = {kind for text in source.values() for kinds in re.findall(r"(?:kinds=\{|HIDDEN_KINDS = )\[(.*?)\]", text) for kind in re.findall(r"'(\w+)'", kinds)}
    known = {*(record.kind for record in vu.RECORDS.values()), *vu.PARENTS, "prop", "character", "viaduct", "train_line", "flight_path"} - {"room_item", "door_model", "scenery"}
    check("no line counts a kind that has no marks", (sorted(counted - known), len(counted) > 10), ([], True))


def main():
    with tempfile.TemporaryDirectory(prefix="variant-marks-") as name:
        folder = Path(name)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        print("a) every kind")
        every_kind()

        print("f) in the pages")
        in_the_pages()

        print("b) in a world")
        town = folder / "town"
        town.mkdir()
        run(town, "town")
        said = run(follower(town, "mine"), "marked")
        ids, marks = said["ids"], said["marks"]
        named = lambda kind, mark: sorted(ident for ident, one in marks.get(kind, {}).items() if one == mark)  # noqa: E731
        check("own", {kind: named(kind, OWN) for kind in marks if named(kind, OWN) and kind != "prop_variant"},
              {"height_area": [ids["hill"]], "placement": [f"P/{HALL}/t1"], "world_prop": [ids["lamp"]], "scenery": [ids["drone"]]})
        check("own variants", sorted(ident.split("/")[0] for ident in named("prop_variant", OWN)), [ids["sign"]])
        check("only here", {kind: len(named(kind, HERE)) for kind in marks if named(kind, HERE)},
              {"facade_sign": 1, "place": 1, "room": 2, "placement": 2, "room_light": 1, "rule": 1, "terrain_area": 1, "terrain_type": 2, "world_light": 1, "world_prop": 1, "prop": 1, "prop_variant": 1})
        check("part", {kind: named(kind, PART) for kind in marks if named(kind, PART)},
              {"place": sorted(["P", ids["mill"]]), "room": sorted([f"P/{HALL}", f"P/{SHED}"]), "prop": [ids["sign"]]})
        check("hidden", said["hidden"], {"placement": 1})

        print("c) the route")
        base = folder / "base"
        base.mkdir()
        run(base, "make_base")
        said = run(base, "asked", noisy=True)
        check("an ordinary world refuses", (said["who"], said["said"]), ([401, 403, 422], [{"detail": "This world is no variant."}, 422]))
        said = run(follower(base, "asks"), "asked", noisy=True)
        check("who may", (said["who"], said["coroutine"]), ([401, 403, 200], False))
        check("a fresh variant has none", said["first"], {})
        for kind, ident, expected, answers in said["steps"]:
            check(f"{kind} {ident}: at once, and gone at once", answers, [[200, expected, 304, 0], [200, None, 304, 0]])

        print("d) time")
        run(base, "big")
        seconds, marks = run(follower(base, "wide"), "timed")
        check("the one mark", marks, {"place": {"B3": OWN}})
        check(f"within 3 s: {seconds}", max(seconds) < 3, True)
        print(f"         {seconds} s")

        print("e) media")
        shop = folder / "shop"
        shop.mkdir()
        _, cup = run(shop, "furnish")
        said = run(follower(shop, "ours"), "media", cup)
        lacks = lambda *what: [*what[:3], "missing", what[3], False]  # noqa: E731
        stool, neon = ["prop_variant", "stool", "picture and model"], ["prop_variant", "neon", "model"]
        pictures = [["place", "P", "day"], ["place", "P", "building-front"], ["room", HALL, "day"], ["room", SHED, "building-front"], ["item", cup, "picture"]]
        check("untouched", said["untouched"], [])
        check("what is missing", said["changed"], sorted([lacks(*stool, 2), [*neon, "out of date", 0, False], *(lacks(*one, 1) for one in pictures),
              lacks("place", "P", "3D model", 1), lacks("room", SHED, "3D model", 1)]))
        check("a model is made from its picture", said["first the picture"], [["place", "P", "3D model"], ["room", SHED, "3D model"]])
        begun = sorted([["place", "P", {"prompt_type": "day"}], ["place", "P", {"prompt_type": "building-front", "reference_image": "front.png", "replace_source": True}],
                        ["place", "P", {"prompt_type": "day", "room_id": HALL}],
                        ["place", "P", {"prompt_type": "building-front", "room_id": SHED}], ["item picture", cup, {}]], key=in_order)
        check("each request makes that one", said["made"], [[200] * 6 + [202], sorted([["prop", "stool", {"variant": 0, "view": "front", "variant_uid": said["uid"]}], *begun], key=in_order)])
        check("no new variant", said["variants"], 1)
        check("the sign is built at once", said["after the sign"], ["stool"])
        check("what runs is said", said["running"], sorted(pictures))
        check("asking what runs compares nothing", said["asked"], [True, sorted(pictures), 0])
        check("what is no job is said", said["no job"], [422] * 5 + [200])
        check("a second time is refused", said["twice"], [[409] * 5, []])
        check("the dialogs start as many as they like", said["on purpose"], [[200] * 4 + [202], begun])
        check("the place in the prop is another variant's", said["another variant"], [[409] * 4, []])
        check("what else runs for them does not count", said["others"], [])
        later = [["place", "P", "building-back"], ["place", "P", "3D model"], ["room", HALL, "3D model"], ["item", cup, "model"]]
        check("with some of its own", said["later"], sorted(lacks(*one, 1) for one in (*later, ["place", "P", "day"], ["room", HALL, "day"], ["room", SHED, "building-front"], ["room", SHED, "3D model"])))
        check("from the new pictures", said["made later"], [[200] * 4, sorted([
            ["place", "P", {"prompt_type": "building-back", "front_reference": "front2.png", "reference_image": "back.png", "replace_source": True}], ["item mesh", cup, "red.png"],
            ["place model", "P", "", "front2.png", None], ["place model", "P", HALL, "hallfront.png", None]], key=in_order)])
        check("these run", said["running later"], sorted(later))
        check("nor a second time of these", said["twice later"], [[409] * 4, []])
        check("a picture Improvements renders is being made as well", run(follower(shop, "idle"), "by_the_queue", cup), [True, "", False, True, "completed"])
        check("with the back it has", said["with its back"], [{"back": "back2.png"}])
        check("gone with a model of its own", said["with its model"], [])
        check("media off is said", (said["on"], said["off"]), (True, [False, 6]))
        check("no job", said["jobs"], [])

        print("g) seen")
        town = folder / "pictures"
        town.mkdir()
        run(town, "pictured")
        both = lambda say: {"place": [say("day.png"), [say("day.png")]], "hall": [say("hall.png"), [say("hall.png")]], "ground": [say("front.png"), [say("front.png")]],
                             "at night": [say("day.png"), [say("day.png"), say("front.png")]]}  # noqa: E731
        theirs, ours = both(lambda name: f"the base's {name}"), both(lambda name: f"own {name}")
        for how in ("make", "upload"):
            said, calls = run(follower(town, how), "seen", how)
            check(f"{how}: at first the base's", said["before"], theirs)
            check(f"{how}: the own ones are seen, and nothing else", said["seen"], ours)
            check(f"{how}: only the 3D model is listed, made from the own front", said["listed"], [["place", "3D model", said["front"]]])
            check(f"{how}: by Improvements as well", said["source"], said["front"])
            check(f"{how}: {'in place of' if how == 'make' else 'beside'} the base's", said["in place"], [how == "make"] * 3)
            check(f"{how}: given back, the base's are seen", said["given back"], [3, theirs])
            check(f"{how}: only the texts are own", said["left"], [["own", "place", ["image_prompt_building", "image_prompt_day"]]])
            check(f"{how}: no job", calls, [])
        said = run(follower(town, "deletes"), "deleted")
        check("with the text of the base both are seen", said["same text"][1], ["own day.png", "the base's day.png"])
        check("deleted: the base's at once", said["deleted"], theirs)
        check("another type, another room: the base's by day at once", (said["day"], said["night"], said["shed"]), (ours["place"], theirs["place"], theirs["place"]))
        both_ways = follower(town, "both-ways")
        ordinary = worlds.copy_world(town, "ordinary")
        for how in ("make", "upload"):
            check(f"{how}: given back and undone, all is as before", run(follower(town, f"undone-{how}"), "undone", how), [theirs, {}, True])
        said = run(follower(town, "dev"), "dev_run")
        check("World Dev makes the picture by day of P: its own one is seen", (said["steps"][0][1][0][:2], said["between"]["place"]), (["day:", "done"], ["own picture", ["own picture"]]))
        check("the run discarded: as before", (said["was"], {key: value for key, value in said["different"].items() if key != "gallery_meta.json"}), (True, {}))
        check("... and the types and rooms", *([{key: value for key, value in one.items() if value} for one in said["different"].get("gallery_meta.json", [{}, {}])]))
        alone = worlds.copy_world(town, "dev-ordinary")
        check("what is skipped is what an ordinary world skips as well: the note that a text changed", [[row["keys"] for row in one["complete"]["skipped"]] for one in (said, run(alone, "dev_run"))], [[["prompt_changed"]]] * 2)
        said = run(follower(town, "hands"), "by_hand")
        check("what was taken out by hand stays out", said["the base's off"], [["front.png", "hall.png"], {"day.png": "day", "hall.png": "day"}])
        check("all switched off: all stays off", said["all off"], [])
        said = run(follower(town, "single"), "one_by_one")
        check("one after the other: each in the place it has in the base", said[1], said[0])
        said = run(follower(town, "out"), "handed_out")
        check("what was put aside is noted, and leaves the world in no answer and no pack", (said["noted"], said["names the place"], said["said"]), (["day.png"], True, [False] * 3))
        check("... and a save of the page keeps it", said["after a save"], ["day.png"])
        quarry = worlds.copy_world(town, "quarry")
        run(quarry, "in_q")
        said = run(follower(quarry, "moves"), "moved")
        check("moved to Q: the base's of P are seen", said["away"], theirs)
        check("moved back: the front is the own one; those by day are no backgrounds any more", said["back"],
              {**theirs, "ground": ours["ground"], "at night": [theirs["place"][0], [theirs["place"][0]]]})
        check("the ground of Q meanwhile", said["q"], [["the base's q.png", ["the base's q.png"]], ["own front.png", ["own front.png"]], ["the base's q.png", ["the base's q.png"]]])
        plain = worlds.copy_world(town, "plain")
        run(plain, "plain_hall")
        check("the picture of a described room as well, and gone the base's", run(follower(plain, "describes"), "described"), [ours["hall"], theirs["hall"]])
        days = worlds.copy_world(town, "days")
        follows = follower(days, "follows")
        mine = run(follows, "two_days", "own")
        run(days, "other_day")
        check("the undo of a sync leaves it as it was", run(follows, "two_days", "undone"), True)
        check("the base changes its picture beside an uploaded one: no conflict", run(follows, "two_days", "conflicts"), [[], ours["place"]])
        changed = worlds.copy_world(follows, "changed")
        check("gone: the new one of the base", run(changed, "two_days", mine), ["the base's new day.png", ["the base's new day.png"]])
        views = follower(days, "views")
        run(views, "own_front")
        check("a start of the server takes nothing away that is put aside", run(views, "started"), True)
        run(days, "other_front")
        check("a view of the building beside an uploaded one lost its type, so there it is a conflict", run(views, "two_days", "conflicts")[0], ["P/front.png"])
        run(days, "new_day")
        run(follows, "two_days", "conflicts")
        check("another picture in the base: kept", run(follows, "two_days", "keep"), [[], ours["place"]])
        check("gone: the one the base has now", run(follows, "two_days", mine), ["the base's day2.png", ["the base's day2.png"]])
        check("made", run(both_ways, "made_day"), "day.png")
        run(town, "other_day")
        check("changed in the base as well: a conflict, the own one stays", run(both_ways, "after_that"), [["P/day.png"], ours["place"]])
        check("an ordinary world", run(ordinary, "side_by_side"), [["own day.png", ["own day.png", "the base's day.png"]], []])
    print(f"{len(worlds.FAILURES)} failures" + "".join(f"\n  {label}" for label in worlds.FAILURES))
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        root, role, *args = sys.argv[2:]
        from app.core import paths
        paths.init(Path(root))
        worlds.open_world(Path(root))
        print("=> " + json.dumps(ROLES[role](Path(root), *args), default=str), flush=True)
        os._exit(0)
    sys.exit(main())
