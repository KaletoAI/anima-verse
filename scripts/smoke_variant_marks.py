#!/usr/bin/env python3
"""Smoke: which objects of a variant are not as the base has them, for the views of the Game-Admin, and the media of its own it still lacks (app/core/variant_marks.py, app/core/variant_media.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_marks.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 7 and § 8. No model, no job: what would start one is replaced and only noted.
a) EVERY KIND. Two states of a world made of units alone: of each kind four objects, "same" (value 1 in both), "own" (1 in the base, 2 here), "mine" (only here), "gone" (only in the base). Expected
   of each kind with rows of its own: own "own", mine "only_here", gone counted as 1 hidden, the scenery as the flight_path it was, same not named. What lies in a room (room_item) and the cache door_model say nothing. An object in
   something is put into the parent "same" of the kind above, which so becomes "part"; a room "own" of a hidden place is not counted beside the place, nor is the model of the room "gone".
b) IN A WORLD: the writes of World Dev from smoke_world_dev_variant.py. By hand from its list of last writes: own are the hill, table t1, the lamp on the map, the flight path, the one variant of the
   screen and of the sign (walk bounds and weather are values, no objects). Only here: sign on the wall, kiosk with its counter and its ground, a lamp in the hall and one in the shed, the light in the hall,
   the rule, the area, the kinds moss and grass, the light and the lamp on the map, the prop "New sign" with its variant. Part: P, its hall and shed, the mill, the props of screen and sign. Hidden: lamp l1.
c) THE ROUTE: no session 401, a player 403, an ordinary world 422 and nothing read there. After each write of another kind (rule, place, room, area, height, prop file, picture file, item, character) the
   very next answer has the mark, and taking the write back takes it away; asked twice in a row with the ETag: 304, without a body. The route is no coroutine: it runs in a worker thread.
d) TIME: 16 places with 4 rooms of 6 props each and 160 props with a model file: the answer is there within 3 s, and the time is printed.
e) MEDIA. The base has a stool "an oak stool" with a model, a sign OPEN, a cup "a blue cup" with a picture and a mesh, and pictures: of P by day, by night, from the front and from the back, of its hall by
   day. Untouched: no row. Then here: the stool is red, the sign says SHUT without having been built, the cup is red, P has other texts by day and for the building, the hall by day. Expected rows, with the jobs
   they cost: stool picture and model 2, sign model 0 (out of date), cup picture 1, P day 1, P front 1, hall day 1. Not the night of P, whose text is the base's; not its back, which is made to match the front; not
   the mesh of the cup, which is made from the picture. Each request makes exactly that medium by the existing route: the stool in variant 0 by its uid, never a new variant.
   The sign is built at once and its row is gone. With an own front, an own picture of the cup and an own model of the stool: left are day of P, day of the hall, the back of P (with the new front as its
   reference) and the mesh of the cup. A job that runs is said on its row. Media off: said, and the rows stay.
"""
import asyncio
import json
import os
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
    for name in PICTURES:
        worlds.put(root, f"world_gallery/P/{name}", f"the base's {name}")
    worlds.put(root, "world_gallery/P/gallery_meta.json", json.dumps({"image_types": PICTURES, "rooms": {"hall.png": HALL}}))
    place = world.get_location_by_id("P")
    place.update(description="a house", image_prompt_day="a house by day", image_prompt_building="a wooden house")
    next(r for r in place["rooms"] if r["id"] == HALL)["image_prompt_day"] = "a hall by day"
    assert worlds.save(place)
    return [worlds.write_export(root), cup]


def describe(root, cup):
    """Other texts than the base's, with its pictures and models."""
    from app.core import sign_props
    from app.models import inventory, world
    for prop, change in (("stool", {"description": "a red stool"}), ("neon", {"sign": {**sign_props.signs("neon")[0], "text": "SHUT"}})):
        path = root / f"props/{prop}/sidecar.json"
        said = json.loads(path.read_text())
        said["model_variants"][0].update(change)
        path.write_text(json.dumps(said))
    assert inventory.update_item(cup, {"image_prompt": "a red cup"})
    place = world.get_location_by_id("P")
    place.update(image_prompt_day="a house in the rain", image_prompt_building="a ruin")
    next(r for r in place["rooms"] if r["id"] == HALL)["image_prompt_day"] = "a dark hall"
    assert worlds.save(place)


def media(root, cup):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import item_images, item_mesh, props, task_queue, variant_media, world_ops
    from app.core.auth_dependency import require_admin
    from app.imagegen import base as imagegen
    from app.models import inventory, world
    from app.routes import inventory as inventory_routes, prop_variants, world as world_routes
    called = worlds.no_jobs()

    def found():
        return variant_media.rows()["rows"]

    def brief(rows):
        return sorted([row["kind"], row["id"].split("/")[-1] if row["kind"] == "room" else row["id"].split("/")[0], row["medium"], row["why"], row["jobs"], row["running"]] for row in rows)

    out = {"untouched": found()}
    entries = props._variant_list(props.read_sidecar("stool"))
    out["uid"] = entries[0]["uid"]
    describe(root, cup)
    rows = found()
    out["changed"] = brief(rows)

    asked_for = []
    props.trigger_generation = lambda prop, **how: asked_for.append(["prop", prop, {k: v for k, v in how.items() if k == "variant" or v and k != "tier"}]) or True

    async def picture(name, data):
        asked_for.append(["place", name, {k: v for k, v in data.items() if v and k != "_batch_track_id"}])
        return {}
    world_ops.generate_gallery_image_core = picture
    item_images.generate_item_image_sync = lambda ident, overrides=None, **more: asked_for.append(["item picture", ident, overrides]) or True
    item_mesh.start_generate = lambda ident, *args: asked_for.append(["item mesh", ident, list(args)]) or {"status": "queued"}
    app = FastAPI()
    for module in (prop_variants, world_routes, inventory_routes):
        app.include_router(module.router)
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}

    def make(rows):
        statuses = []
        with TestClient(app) as client:
            for row in rows:
                statuses.append(client.request(row["make"]["method"], row["make"]["path"], json=row["make"]["body"]).status_code)
            time.sleep(0.5)         # what is begun in the background
        done = sorted(asked_for, key=in_order)
        asked_for.clear()
        for task in list(task_queue.get_task_queue().list_tasks_of_type("image_gen")):
            task_queue.get_task_queue().track_finish(task["task_id"])
        return [sorted(statuses), done]

    out["made"] = make(rows)
    out["variants"] = len(props._variant_list(props.read_sidecar("stool")))
    out["after the sign"] = [row[1] for row in brief(found()) if row[0] == "prop_variant"]

    for name, kind in (("front2.png", "building-front"),):
        worlds.put(root, f"world_gallery/P/{name}", "a ruin")
        world.set_gallery_image_type("P", name, kind)
    worlds.put(root, f"items/{cup}/red.png", "a red cup")
    assert inventory.replace_item_image(cup, "red.png")
    worlds.give_model(root, "stool", "a red stool")
    task = task_queue.get_task_queue().track_start("image_gen", "Location image", agent_name="Place", start_running=False)
    rows = found()
    out["later"] = brief(rows)
    task_queue.get_task_queue().track_finish(task)
    out["made later"] = make([row for row in rows if row["medium"] in ("building-back", "model")])
    out["on"] = variant_media.rows()["media_enabled"]
    imagegen.media_generation_enabled = lambda: False
    off = variant_media.rows()
    out["off"] = [off["media_enabled"], len(off["rows"])]
    out["jobs"] = called
    return out


ROLES = {**worlds.ROLES, **first.ROLES, **{f.__name__: f for f in (marked, ask, asked, big, timed, furnish, describe, views, media)}}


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


def main():
    with tempfile.TemporaryDirectory(prefix="variant-marks-") as name:
        folder = Path(name)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        print("a) every kind")
        every_kind()

        print("b) in a world")
        town = folder / "town"
        town.mkdir()
        run(town, "town")
        said = run(follower(town, "mine"), "marked")
        ids, marks = said["ids"], said["marks"]
        named = lambda kind, mark: sorted(ident for ident, one in marks.get(kind, {}).items() if one == mark)  # noqa: E731
        check("own", {kind: named(kind, OWN) for kind in marks if named(kind, OWN) and kind != "prop_variant"},
              {"height_area": [ids["hill"]], "placement": [f"P/{HALL}/t1"], "world_prop": [ids["lamp"]], "scenery": [ids["drone"]]})
        check("own variants", sorted(ident.split("/")[0] for ident in named("prop_variant", OWN)), sorted([ids["board"], ids["sign"]]))
        check("only here", {kind: len(named(kind, HERE)) for kind in marks if named(kind, HERE)},
              {"facade_sign": 1, "place": 1, "room": 2, "placement": 2, "room_light": 1, "rule": 1, "terrain_area": 1, "terrain_type": 2, "world_light": 1, "world_prop": 1, "prop": 1, "prop_variant": 1})
        check("part", {kind: named(kind, PART) for kind in marks if named(kind, PART)},
              {"place": sorted(["P", ids["mill"]]), "room": sorted([f"P/{HALL}", f"P/{SHED}"]), "prop": sorted([ids["board"], ids["sign"]])})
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
        lacks = lambda *what, running=False: [*what[:3], "missing", what[3], running]  # noqa: E731
        check("untouched", said["untouched"], [])
        check("what is missing", said["changed"], sorted([lacks("prop_variant", "stool", "picture and model", 2), ["prop_variant", "neon", "model", "out of date", 0, False],
              lacks("item", cup, "picture", 1), lacks("place", "P", "day", 1), lacks("place", "P", "building-front", 1), lacks("room", HALL, "day", 1)]))
        check("each request makes that one", said["made"], [[200] * 5 + [202], sorted([
            ["prop", "stool", {"variant": 0, "view": "front", "variant_uid": said["uid"]}], ["place", "P", {"prompt_type": "day"}], ["place", "P", {"prompt_type": "building-front"}],
            ["place", "P", {"prompt_type": "day", "room_id": HALL}], ["item picture", cup, {}]], key=in_order)])
        check("no new variant", said["variants"], 1)
        check("the sign is built at once", said["after the sign"], ["stool"])
        check("with some of its own", said["later"], sorted([lacks("place", "P", "day", 1, running=True), lacks("place", "P", "building-back", 1, running=True),
              lacks("room", HALL, "day", 1, running=True), lacks("item", cup, "model", 1)]))
        check("the back goes by the new front", said["made later"], [[200, 200], sorted([
            ["place", "P", {"prompt_type": "building-back", "front_reference": "front2.png"}], ["item mesh", cup, [None, None, ""]]], key=in_order)])
        check("media off is said", (said["on"], said["off"]), (True, [False, 4]))
        check("no job", said["jobs"], [])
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
