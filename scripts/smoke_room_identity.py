#!/usr/bin/env python3
"""A room is addressed together with its place, and a place save never writes what lies in the rooms.

Everything runs against a throwaway storage, through the real routes; no LLM is asked (the one text hop of the
description sync is replaced) and the furnishing uses a kit, which plans without one.

Expected, derived by hand from the rules "a room id is unique within its place only", "the items of a room belong to the
server" and "a save based on a version that has changed since is refused":

  [1] Houses A and B are seeded with the SAME room id "bedroom"; A's bedroom is 4 x 4 m and B's is 6 x 5 m.
  [2] Without location_id each room route of the furnishing and the sync answers 422; a place that does not exist or
      does not own the room is 404. Two kit jobs, one per bedroom, are open at the same time (200, 200) and a second
      one in the same bedroom is 409. Accepting B's furnishes B only: A is the same row as before, and A's job still
      waits for its review. The one kit prop (role bed, count 1 in the bedroom template) is placed once: B has 1 prop.
      The yard is addressed the same way: "__ground__" with location_id, its boundary missing -> 409, never B's yard.
  [3] The sync proposal for B is asked with B's description, "Apply" stores the text in B; A keeps its own.
  [4] Items: B's bedroom holds 2 mugs and 1 key. The editor loads, then the key is taken and a coin is laid down, then
      the editor saves its old list (description changed). The save is accepted (items are no part of what an editor
      edits) and the stored items are mug 2 + coin 1: the key stays gone, the coin stays. The same with a list whose
      items were emptied. A new room sent with items is stored without them.
  [5] The contract of the save: no base_revision -> 428 revision_required; no text -> 400; the revision of the version
      before another save -> 409 stale, nothing written; the current one -> 200, and the answer carries the next one.
      The message is a sentence in the language of the page. A position on the map, a taken item and a cleared
      "prompts changed" mark leave the revision alone.
  [6] What the editor writes at once (description, accepted furnishing, building kit) names the revision before and
      after, so the open editor can go on: before = what it had, after = what the list says now.
  [7] A copy: the ground and the corridor of storey 1 keep their reserved ids, their name and their description; the
      2 ordinary rooms get new ids (8 characters, none of the source's); the door of the hall leads to the copy's
      bedroom, "outside" stays "outside", the front door in the hull and the entry room follow too. The source is
      untouched. 2 + 2 = 4 rooms.
  [8] The room model and room recipe routes need the place as well: B's recipe is 6 m wide, A's 4 m. With one model
      file per bedroom, the model URL in the scene of A and the one in its meta both serve A's bytes, B's serve B's.
  [9] Jobs stored before this rule (plain room id) are given their place at boot, a second run changes nothing.
  [10] The admin page: new rooms get newId(), no save sends items, every room route of the two dialogs names the place.

Usage: ./.venv/bin/python scripts/smoke_room_identity.py
"""
import asyncio
import copy
import json
import os
import re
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
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n     got  {got!r}\n     want {want!r}"))


def bedroom(w, d, description):
    return {"id": "bedroom", "name": "Bedroom", "description": description, "room_type": "bedroom",
            "layout": {"x": 0.0, "y": 0.0, "w": w, "d": d, "level": 0,
                       "openings": [{"edge": 2, "at": 0.5, "width_m": 0.9, "height_m": 2.1, "type": "door"}]}}


SQUARE = [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0]]
YARD = {"id": "__ground__", "name": "", "description": "", "activities": []}
A, B, C = "aaaa0001", "bbbb0001", "cccc0001"
HOUSE_C = {
    "id": C, "name": "Inn", "description": "An inn", "entry_room": "hall",
    "map3d": {"boundary": SQUARE, "storey_height_m": 3.0,
              "outline": [[-4.0, -4.0], [4.0, -4.0], [4.0, 4.0], [-4.0, 4.0]],
              "hull_openings": [{"edge": 0, "at": 0.5, "width_m": 1.0, "height_m": 2.1, "type": "door", "to": "hall"}]},
    "rooms": [
        {"id": "hall", "name": "Hall", "description": "Stone floor",
         "layout": {"x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 0, "openings": [
             {"edge": "E", "at": 0.5, "width_m": 0.9, "height_m": 2.1, "type": "door", "to": "bedroom"},
             {"edge": "W", "at": 0.5, "width_m": 0.9, "height_m": 2.1, "type": "door", "to": "outside"}]}},
        {"id": "bedroom", "name": "Bedroom", "description": "Two beds",
         "layout": {"x": 4.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 1}},
        {"id": "__ground__", "name": "Inn yard", "description": "Mud", "activities": []},
        {"id": "__floor__1", "level": 1, "name": "Gallery", "description": "Creaking boards", "activities": []},
    ],
}


async def main():
    with tempfile.TemporaryDirectory(prefix="room-identity-") as tmp:
        os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = f"{tmp}/world", f"{tmp}/instance"
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from app.core import db
        db.init_schema()
        from app.core import location_model3d, props, room_description_sync, room_furnish
        from app.core.auth_dependency import get_current_user, require_admin
        from app.core.model_store import write_sidecar
        from app.blender import refine, runner
        # The models below are bytes: nothing may be built from them.
        runner.is_available = refine.auto_lod_enabled = lambda: False
        runner.status = lambda *a, **kw: {"usable": False, "enabled": False}
        from app.models import inventory, world
        from app.routes import play, world as world_routes
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient

        app = FastAPI()
        app.include_router(world_routes.router)
        app.include_router(play.router)
        app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
        app.dependency_overrides[require_admin] = lambda: {"id": 1, "role": "admin"}
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://smoke")
        asked = []

        def answer(task, system, user, label):
            asked.append(user)
            return "A bed stands here."
        room_description_sync._llm_text = answer      # the one text hop: no LLM is asked

        async def call(method, url, lid=None, body=None, lang="en"):
            return await client.request(method, url, params={"location_id": lid} if lid else None, json=body,
                                        headers={"Accept-Language": lang})

        async def loaded(lid):
            """The place as the editor loads it."""
            rows = (await client.get("/world/locations")).json()["locations"]
            return next(row for row in rows if row["id"] == lid)

        def stored(lid):
            return json.dumps(world.get_location_by_id(lid), sort_keys=True)

        def room(lid, rid="bedroom"):
            return world.get_room_by_id(world.get_location_by_id(lid), rid)

        def items(lid, rid="bedroom"):
            return sorted((e["item_id"], e["quantity"]) for e in (room(lid, rid) or {}).get("items") or [])

        async def reviewed(lid):
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                status = (await call("GET", "/world/rooms/bedroom/furnish", lid)).json()
                if status.get("state") in ("review_ready", "error") and not status.get("running"):
                    return status["state"]
                await asyncio.sleep(0.05)
            return "timeout"

        print("[1] seed")
        world.upsert_location({"id": A, "name": "House A", "description": "", "map3d": {"storey_height_m": 3.0},
                               "rooms": [bedroom(4.0, 4.0, "A cold attic"), dict(YARD)]}, sync_world=True)
        world.upsert_location({"id": B, "name": "House B", "description": "", "map3d": {"storey_height_m": 3.0},
                               "rooms": [bedroom(6.0, 5.0, "A warm cellar"), dict(YARD)]}, sync_world=True)
        check("the same room id in both", (room(A)["id"], room(B)["id"]), ("bedroom", "bedroom"))
        props.create_prop(name="bed", category="furniture", width_m=1.4, depth_m=2.0, height_m=0.6, mount="floor",
                          tags=["kit:rustic", "role:bed"])

        print("[2] furnish")
        kit = {"kit": "rustic", "room_type": "bedroom"}
        routes = [("GET", "furnish")] + [("POST", f"furnish/{verb}") for verb in (
            "start", "direct", "kit", "confirm", "accept", "discard", "reset", "retry", "continue")] + [
            ("POST", "description-sync"), ("PUT", "description")]
        codes = {}
        for method, route in routes:
            body = None if method == "GET" else {"kit": "nothing", "description": ""}
            codes[route] = (await call(method, f"/world/rooms/bedroom/{route}", None, body)).status_code
        check("every room route needs the place", codes, {route: 422 for _, route in routes})
        check("no job was opened", db.get_connection().execute("SELECT count(*) FROM room_furnish").fetchone()[0], 0)
        before_a, before_b = stored(A), stored(B)
        for lid in ("nowhere", C):
            check(f"a room of {lid}", (await call("POST", "/world/rooms/bedroom/furnish/kit", lid, kit)).status_code, 404)
        check("one job per bedroom", [(await call("POST", "/world/rooms/bedroom/furnish/kit", lid, kit)).status_code
                                      for lid in (A, B, B)], [200, 200, 409])
        check("both wait for a review", (await reviewed(A), await reviewed(B)), ("review_ready", "review_ready"))
        check("nothing is written yet", (stored(A) == before_a, stored(B) == before_b), (True, True))
        base_b = (await loaded(B)).get("revision")
        accepted = (await call("POST", "/world/rooms/bedroom/furnish/accept", B, {})).json()
        check("B is furnished", len((room(B)["layout"]).get("props") or []), 1)
        check("A is untouched", stored(A) == before_a, True)
        check("A's job still waits, B's is done",
              [(await call("GET", "/world/rooms/bedroom/furnish", lid)).status_code for lid in (A, B)], [200, 404])
        check("the status names the room", (await call("GET", "/world/rooms/bedroom/furnish", A)).json().get("room_id"), "bedroom")
        check("discard A's", (await call("POST", "/world/rooms/bedroom/furnish/discard", A)).status_code, 200)
        check("the yard has no boundary to furnish",
              (await call("POST", "/world/rooms/__ground__/furnish/start", A, {})).status_code, 409)

        print("[3] description sync")
        proposal = (await call("POST", "/world/rooms/bedroom/description-sync", B, {})).json()
        check("asked about B", ("A warm cellar" in "".join(asked), "A cold attic" in "".join(asked)), (True, False))
        check("B's inventory", proposal.get("inventory"), [{"name": "bed", "count": 1, "mount": "floor"}])
        before_sync = (await loaded(B)).get("revision")
        applied = (await call("PUT", "/world/rooms/bedroom/description", B, {"description": "A bed stands here."})).json()
        check("stored in B only", (room(A)["description"], room(B)["description"]), ("A cold attic", "A bed stands here."))

        print("[4] items")
        for name in ("mug", "key", "coin"):
            inventory.add_item(name, item_id=name)
        inventory.add_item_to_room(B, "bedroom", "mug", quantity=2)
        inventory.add_item_to_room(B, "bedroom", "key")
        check("two mugs and a key", items(B), [("key", 1), ("mug", 2)])
        editor = await loaded(B)
        inventory.remove_item_from_room(B, "bedroom", "key")
        inventory.add_item_to_room(B, "bedroom", "coin")
        old_rooms = copy.deepcopy(editor["rooms"])
        next(r for r in old_rooms if r["id"] == "bedroom")["description"] = "A bed and a rug."
        saved = await call("PUT", f"/world/locations/{B}", None, {"rooms": old_rooms, "base_revision": editor.get("revision")})
        check("the save of the old list", saved.status_code, 200)
        check("the text is stored", room(B)["description"], "A bed and a rug.")
        check("the key stays gone, the coin stays", items(B), [("coin", 1), ("mug", 2)])
        editor = await loaded(B)
        for r in editor["rooms"]:
            r["items"] = []
        editor["rooms"].append({"id": "newroom1", "name": "Den", "items": [{"item_id": "mug", "quantity": 9}]})
        saved = await call("PUT", f"/world/locations/{B}", None, {"rooms": editor["rooms"], "base_revision": editor.get("revision")})
        check("an emptied list empties nothing", (saved.status_code, items(B)), (200, [("coin", 1), ("mug", 2)]))
        check("a new room brings no items", (bool(room(B, "newroom1")), items(B, "newroom1")), (True, []))

        print("[5] the revision of a place")
        old = await loaded(B)
        first = await call("PUT", f"/world/locations/{B}", None, {"description": "one", "base_revision": old.get("revision")})
        now = await loaded(B)
        check("a save answers the next revision",
              (first.json().get("revision") == now.get("revision"), now.get("revision") != old.get("revision")), (True, True))
        before = stored(B)

        async def refused(body, lang="en"):
            answer = await call("PUT", f"/world/locations/{B}", None, body, lang)
            detail = answer.json().get("detail")
            return answer.status_code, detail.get("code") if isinstance(detail, dict) else None, detail
        check("without a revision", (await refused({"description": "two"}))[:2], (428, "revision_required"))
        check("no text", (await refused({"description": "two", "base_revision": 7}))[0], 400)
        check("a version that changed since",
              (await refused({"description": "two", "base_revision": old.get("revision")}))[:2], (409, "stale"))
        check("nothing is written", stored(B) == before, True)
        for lang, start in (("en", "This place was changed elsewhere"), ("de", "Dieser Ort wurde woanders geändert")):
            detail = (await refused({"description": "two", "base_revision": old.get("revision")}, lang))[2]
            check(f"the message in {lang}", str((detail or {}).get("message") if isinstance(detail, dict) else detail).startswith(start), True)
        check("an unknown place", (await call("PUT", "/world/locations/nowhere", None, {"base_revision": "x"})).status_code, 404)
        inventory.remove_item_from_room(B, "bedroom", "coin")
        with world.world_write_lock:
            place = world.get_location_by_id(B)
            place.update(pos_x=12.0, pos_z=-7.0, prompt_changed=True)
            place["rooms"][0]["prompt_changed"] = True
            world.upsert_location(place, sync_world=True)
        check("items, position and the mark are no edit",
              ((await loaded(B)).get("revision") == now.get("revision"), now.get("revision") is None), (True, False))
        check("a player's list carries no revision", "revision" in json.dumps(
            __import__("app.core.world_ops", fromlist=["x"]).build_locations_payload("", is_admin=False)), False)

        print("[6] what the editor writes at once")
        check("accept: before", (accepted.get("revision_before"), base_b is None), (base_b, False))
        check("accept: after", (accepted.get("revision"), before_sync is None), (before_sync, False))
        check("description: before", applied.get("revision_before"), before_sync)
        check("description: after is another one", applied.get("revision") not in (None, before_sync), True)
        base_a = (await loaded(A)).get("revision")
        for dry_run, after in ((True, None), (False, "now")):
            result = (await call("POST", f"/world/locations/{A}/furnish-kit", None, {"kit": "rustic", "dry_run": dry_run})).json()
            check(f"building kit, dry_run {dry_run}", (len(result["rooms"]), result.get("revision_before"), result.get("revision")),
                  (1, None if dry_run else base_a, (await loaded(A)).get("revision") if after else None))

        print("[7] copy")
        world.upsert_location(copy.deepcopy(HOUSE_C), sync_world=True)
        source, before = await loaded(C), stored(C)
        body = {k: source.get(k) for k in ("description", "rooms", "entry_room", "map3d")}
        made = await call("POST", "/world/locations", None, {**body, "name": "Inn (copy)", "create_new": True})
        check("the copy is made", made.status_code, 200)
        twin = world.resolve_location("Inn (copy)") or {"rooms": []}
        by_name = {r["name"]: r for r in twin["rooms"]}
        check("four rooms", sorted(by_name), ["Bedroom", "Gallery", "Hall", "Inn yard"])
        check("the reserved ones stay reserved",
              [(by_name.get(n) or {}).get("id") for n in ("Inn yard", "Gallery")], ["__ground__", "__floor__1"])
        check("with their texts", [(by_name.get(n) or {}).get("description") for n in ("Inn yard", "Gallery")], ["Mud", "Creaking boards"])
        ids = [str((by_name.get(n) or {}).get("id") or "") for n in ("Hall", "Bedroom")]
        check("new random ids", [bool(re.fullmatch(r"[0-9a-f]{8}", i)) for i in ids] + [len(set(ids))], [True, True, 2])
        doors = ((by_name.get("Hall") or {}).get("layout") or {}).get("openings") or []
        check("the doors follow", [d.get("to") for d in doors], [ids[1], "outside"])
        check("the front door in the hull too",
              [d.get("to") for d in (twin.get("map3d") or {}).get("hull_openings") or []], [ids[0]])
        check("the entry room too", twin.get("entry_room"), ids[0])
        check("the source is untouched", stored(C) == before, True)

        print("[8] room model and recipe")
        for path in ("model", "model/meta", "recipe"):
            check(f"{path} needs the place", (await call("GET", f"/play/rooms/bedroom/{path}")).status_code, 422)

        async def width(lid):
            outline = (await call("GET", "/play/rooms/bedroom/recipe", lid)).json().get("outline") or [[0, 0]]
            return round(max(p[0] for p in outline) - min(p[0] for p in outline), 2)
        check("each place's own room", (await width(A), await width(B)), (4.0, 6.0))
        for lid in (A, B):
            gallery = location_model3d._gallery(lid, "bedroom")
            gallery.dir.mkdir(parents=True, exist_ok=True)
            target = gallery.new_path()
            target.write_bytes(f"model of {lid}".encode())
            write_sidecar(target, {"format": "glb", "tier": "full"})
            gallery.select(target.name, "full")
        served = []
        for lid in (A, B):
            scene = (await call("GET", f"/play/locations/{lid}/scene")).json()
            url = next((m["variants"]["full"] for m in scene.get("models") or [] if m["role"] == "room"), "/none")
            meta = (await call("GET", "/play/rooms/bedroom/model/meta", lid)).json()
            served += [(await client.get(u)).content.decode() for u in (url, meta.get("url") or "/none")]
        check("the URLs of scene and meta name the place", served, [f"model of {lid}" for lid in (A, A, B, B)])

        print("[9] jobs from before")
        with db.transaction() as conn:
            conn.execute("DELETE FROM room_furnish")
            for rid, lid in (("bedroom", B), (f"__ground__@{A}", A)):
                conn.execute("INSERT INTO room_furnish (room_id, location_id, state, created_at, updated_at) "
                             "VALUES (?, ?, 'error', 'x', 'x')", (rid, lid))
        rekey = getattr(room_furnish, "key_jobs_by_place", lambda: None)
        check("one is given its place, then none", (rekey(), rekey()), (1, 0))
        check("their keys", sorted(r[0] for r in db.get_connection().execute("SELECT room_id FROM room_furnish")),
              [f"__ground__@{A}", f"bedroom@{B}"])
        await client.aclose()

    print("[10] the admin page")
    tabs = ROOT / "frontend/src/tabs"
    text = {name: (tabs / name).read_text(encoding="utf-8") for name in (
        "world/LocationEditor.tsx", "world/RoomEditor.tsx", "world/WorldTab.tsx", "world/FurnishDialog.tsx",
        "world/DescriptionSyncPanel.tsx", "world/boundaryApi.ts")}
    add = text["world/LocationEditor.tsx"].split("const addRoom")[1].split("}, [")[0]
    check("a new room gets a random id", ("newId()" in add, "toLowerCase" in add), (True, False))
    puts = {name: len(re.findall(r"apiPut(?:<[^(]*>)?\(\s*`/world/locations/", body)) for name, body in text.items()}
    check("the saves of a place", {k: v for k, v in puts.items() if v},
          {"world/LocationEditor.tsx": 1, "world/RoomEditor.tsx": 2, "world/boundaryApi.ts": 1})
    check("each names its base", {name: text[name].count("base_revision") for name, n in puts.items() if n},
          {"world/LocationEditor.tsx": 1, "world/RoomEditor.tsx": 2, "world/boundaryApi.ts": 1})
    check("and sends no items", {name: text[name].count("roomsToSave(") for name in ("world/LocationEditor.tsx", "world/RoomEditor.tsx")},
          {"world/LocationEditor.tsx": 1, "world/RoomEditor.tsx": 2})
    urls = [u for name in ("world/FurnishDialog.tsx", "world/DescriptionSyncPanel.tsx")
            for u in re.findall(r"`(/world/rooms/[^`]*)`", text[name])]
    check("the room routes name the place", (len(urls), all("location_id=" in u for u in urls)), (4, True))
    check("a copy sends the room ids", "delete rest.id" in text["world/WorldTab.tsx"], False)

    print("FAILED: %d" % FAILED if FAILED else "all checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
