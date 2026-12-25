#!/usr/bin/env python3
"""One write for the placement of a model file: rotation, offset, width and walk height go together, and a room's walking
surface is baked at most once for it.

Usage:  PYTHONPATH=<tree> ./.venv/bin/python scripts/smoke_model_placement.py

Real routes over a temp world, no server, no Blender: the bake is a counter. EXPECTED, by hand. The lattice of a room is
cast on its active full model, turned by the rotation, at a step that depends on the width; nothing else is part of it:

  room, active full model   rotation + width + walk height in one body  -> 1 bake, one sidecar write
                            the same body again                          -> 0 (nothing changed)
                            walk height alone                           -> 0
                            width alone, rotation alone                 -> 1 each
                            width null                                  -> 1, the field is gone
  room, another stored file rotation + width                            -> 0 (nobody walks on it), only its sidecar changes
  building                  all five fields                             -> 0

Values: 370 deg is 10, -90 is 270, 12.34 is 12.3; a key that is not sent stays; walk height 0 is a value, null removes it;
a room's walk height ends at 50, a building's offset at 500, a width at 500. An unknown key, text, or an offset for a room
is a 400 and writes nothing. A preview with the same fields of a draft answers what the scene answers after the save, and
writes nothing.
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILED = 0


def check(label, got, want):
    global FAILED
    ok = got == want
    FAILED += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n       got  {got!r}\n       want {want!r}"))


PLACE = {
    "id": "aaaa0001", "name": "House", "description": "",
    "map3d": {"boundary": [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0]], "storey_height_m": 3.0},
    "rooms": [{"id": "hall", "name": "Hall", "description": "", "layout": {"x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 0}}],
}


async def main():
    with tempfile.TemporaryDirectory(prefix="model-placement-") as tmp:
        os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = f"{tmp}/world", f"{tmp}/instance"
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from app.core import db
        db.init_schema()
        from app.blender import refine, runner
        runner.is_available = refine.auto_lod_enabled = lambda: False
        from app.core import location_model3d as lm, model_surface
        from app.core.auth_dependency import get_current_user, require_admin
        from app.core.model_store import read_sidecar, write_sidecar
        from app.models import world
        from app.routes import play, world as world_routes
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient

        bakes = []
        model_surface.bake_surface = lambda src, rot, **kw: bakes.append((Path(src).name, dict(rot or {}), kw["target_m"]))
        writes = []

        def counted(path, meta):
            writes.append(Path(path).name)
            write_sidecar(path, meta)
        lm.write_sidecar = counted

        app = FastAPI()
        app.include_router(world_routes.router)
        app.include_router(play.router)
        app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
        app.dependency_overrides[require_admin] = lambda: {"id": 1, "role": "admin"}
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://smoke")

        world.upsert_location(PLACE, sync_world=True)

        def stored(room, active):
            gallery = lm._gallery(PLACE["id"], room)
            gallery.dir.mkdir(parents=True, exist_ok=True)
            path = gallery.new_path()
            path.write_bytes(f"{room} {active}".encode())
            write_sidecar(path, {"format": "glb", "tier": "full"})
            if active:
                gallery.select(path.name, "full")
            return path
        house, hall = stored("", True), stored("hall", True)
        time.sleep(1.1)                      # a file name carries the second it was made in
        spare = stored("hall", False)

        async def place(room, body):
            """The answer, the number of bakes and the number of sidecar writes it led to."""
            bakes.clear()
            writes.clear()
            url = f"/world/locations/{PLACE['id']}" + (f"/rooms/{room}" if room else "") + "/model3d/placement"
            answer = await client.post(url, json=body)
            for _ in range(200):
                if not lm._surface_building:
                    break
                await asyncio.sleep(0.02)
            return answer, len(bakes), len(writes)

        def placed(path):
            meta = read_sidecar(path)
            return {k: meta[k] for k in ("rotation", "offset_x", "offset_y", "offset_z", "width_m", "walk_y") if k in meta}

        print("[1] a room: one write, at most one bake")
        whole = {"file": hall.name, "rotation": {"x": 370, "y": -90, "z": 12.34}, "width_m": 6, "walk_y": 0.4}
        answer, baked, written = await place("hall", whole)
        check("answer", answer.status_code, 200)
        check("one bake, one write", (baked, written), (1, 1))
        turned = {"x": 10, "y": 270, "z": 12.3}
        check("cast with the new rotation and width", bakes, [(hall.name, turned, 6.0)])
        check("the answer says so", (answer.json() if answer.status_code == 200 else {}).get("surface_requested"), True)
        check("stored", placed(hall), {"rotation": turned, "width_m": 6.0, "walk_y": 0.4})
        answer, baked, _ = await place("hall", whole)
        check("the same again", (answer.status_code, baked), (200, 0))
        for body, want in (({"walk_y": 0}, 0), ({"width_m": 8}, 1), ({"rotation": {"x": 0, "y": 0, "z": 0}}, 1), ({"width_m": None}, 1)):
            answer, baked, _ = await place("hall", body)
            check(f"{json.dumps(body)} alone", (answer.status_code, baked, (answer.json() if answer.status_code == 200 else {}).get("surface_requested")),
                  (200, want, bool(want)))
        check("a field that is not sent stays, walk height 0 is a value", placed(hall), {"rotation": {"x": 0, "y": 0, "z": 0}, "walk_y": 0.0})
        await place("hall", {"walk_y": None})
        check("null takes the walk height away", placed(hall), {"rotation": {"x": 0, "y": 0, "z": 0}})
        await place("hall", {"walk_y": 80})
        check("the highest floor", placed(hall).get("walk_y"), 50.0)

        print("[2] a file nobody walks on, and a building")
        before = placed(hall)
        answer, baked, _ = await place("hall", {"file": spare.name, "rotation": {"y": 90}, "width_m": 5})
        check("another stored file", (answer.status_code, baked, placed(spare), placed(hall) == before),
              (200, 0, {"rotation": {"x": 0, "y": 90, "z": 0}, "width_m": 5.0}, True))
        answer, baked, written = await place("", {"file": house.name, "rotation": {"y": 90}, "offset_x": 1.5, "offset_y": -900,
                                                  "offset_z": 0, "width_m": 700, "walk_y": 2})
        check("the building", (answer.status_code, baked, written), (200, 0, 1))
        check("stored", placed(house), {"rotation": {"x": 0, "y": 90, "z": 0}, "offset_x": 1.5, "offset_y": -500.0, "offset_z": 0.0,
                                        "width_m": 500.0, "walk_y": 2.0})

        print("[3] refused")
        for room, path, body, code in (("hall", hall, {"offset_x": 1}, 400), ("hall", hall, {"wide": 1}, 400), ("hall", hall, {"width_m": "wide"}, 400),
                                       ("hall", hall, {"walk_y": 1, "width_m": float("1e999")}, 400), ("hall", hall, {"rotation": 90}, 400),
                                       ("hall", hall, {"rotation": {"w": 1}}, 400), ("hall", hall, {}, 400), ("hall", hall, [1], 400),
                                       ("hall", hall, {"file": "room_other.glb", "width_m": 3}, 404), ("attic", hall, {"width_m": 3}, 404)):
            before = placed(path)
            bakes.clear()
            url = f"/world/locations/{PLACE['id']}/rooms/{room}/model3d/placement"
            answer = await client.post(url, content=json.dumps(body), headers={"Content-Type": "application/json"})
            check(f"{room} {json.dumps(body)}", (answer.status_code, placed(path) == before, bakes), (code, True, []))
        gone = [(await client.post(f"/world/locations/{PLACE['id']}{path}", json={})).status_code
                for path in ("/model3d/rotation", "/model3d/offset", "/model3d/width", "/rooms/hall/model3d/rotation",
                             "/rooms/hall/model3d/width", "/rooms/hall/model3d/walk_y")]
        check("the routes per field are gone", set(gone) <= {404, 405}, True)

        print("[4] the preview of a draft")
        draft = {"": {"rotation": {"x": 0, "y": 180, "z": 0}, "offset_x": 2, "width_m": 9, "walk_y": 1},
                 "hall": {"rotation": {"x": 0, "y": 45, "z": 0}, "width_m": 3, "walk_y": 0.5}}
        body = {"id": PLACE["id"], "map3d": PLACE["map3d"], "rooms": PLACE["rooms"]}

        async def models(more):
            answer = await client.post("/play/scene-preview", json={**body, **more})
            return answer.status_code, {m["role"]: {k: v for k, v in m.items() if k != "surface"} for m in (answer.json().get("models") or [])}
        now = await models({})
        files = placed(house), placed(hall)
        seen = await models({"model_placements": draft})
        check("both models are placed anew", (seen[0], sorted(seen[1]), seen[1] != now[1]), (200, ["building", "room"], True))
        check("nothing is written", (placed(house), placed(hall)), files)
        check("a wrong value", (await models({"model_placements": {"hall": {"width_m": "wide"}}}))[0], 400)
        for room, fields in draft.items():
            await place(room, fields)
        check("as after the save", (await models({}))[1], seen[1])
        await client.aclose()

    print("FAILED: %d" % FAILED if FAILED else "all checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
