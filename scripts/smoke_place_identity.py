#!/usr/bin/env python3
"""A place is created, copied and deleted by identity, never by its name.

Everything runs against a throwaway storage, through the real routes.

Expected, derived by hand from the rule "New and Copy only ever create, Delete
removes the one place it was opened on":

  [1] Three rows are seeded: Tavern (one room, one item, one plan), Mill A and
      Mill B (equal names, one gallery file each).
  [2] "New" with the free name "Harbour" -> 200, 3 + 1 = 4 places.
      "New" with "Tavern", " tAVERN " and "Harbour" (now taken) -> 409 each,
      still 4 places, and the stored Tavern is the same row as before.
      "Copy" (the long body: rooms without ids, prompts, map3d) with "Tavern"
      -> 409, 4 places, same row; with "Tavern (copy)" -> 200, 5 places; the
      same copy a second time -> 409, 5 places.
  [3] The refusal is a sentence in the language of the page: English with
      Accept-Language en, the German entry with de; both name the place as it
      is stored ("tavern" is refused because of "Tavern").
  [4] 8 equal requests at once -> exactly 1 x 200 and 7 x 409, 6 places.
  [5] The core writer keeps its behaviour for World Dev and the imports:
      create_new=True with a taken name makes a second place (7 places), and
      without create_new the name is an edit of the first match (still 7).
  [6] DELETE by the name "Mill" -> 404, 7 places. DELETE by Mill A's id -> 200,
      6 places; Mill B and its gallery file are still there, A's gallery is gone.
      A second DELETE of the same id -> 404.
  [7] The admin page asks for exactly that: two POSTs of WorldTab, both with
      create_new: true; the editor deletes by location.id; the list drops no row.

Usage: ./.venv/bin/python scripts/smoke_place_identity.py
"""
import asyncio
import copy
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILED = 0


def check(label, got, want):
    global FAILED
    ok = got == want
    FAILED += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n     got  {got!r}\n     want {want!r}"))


SQUARE = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
TAVERN = {
    "id": "aaaa0001", "name": "Tavern", "description": "An old tavern",
    "map3d": {"boundary": SQUARE, "plan_width_m": 10.0},
    "rooms": [{"id": "taproom1", "name": "Taproom", "description": "Benches",
               "items": [{"item_id": "mug", "quantity": 1}],
               "layout": {"x": 0.0, "y": 0.0, "w": 4.0, "h": 4.0, "level": 0}}],
}


def new_body(name):
    """The body of the "New place" dialog."""
    return {"name": name, "description": "", "rooms": [], "create_new": True}


def copy_body(name):
    """The body of the "Copy place" dialog: the source without its room ids."""
    rooms = [{k: v for k, v in r.items() if k != "id"} for r in copy.deepcopy(TAVERN["rooms"])]
    return {"name": name, "description": TAVERN["description"], "rooms": rooms, "image_prompt_day": "",
            "image_prompt_night": "", "image_prompt_building": "", "indoor": "",
            "map3d": copy.deepcopy(TAVERN["map3d"]), "create_new": True}


async def main():
    with tempfile.TemporaryDirectory(prefix="place-identity-") as tmp:
        from app.core import paths
        paths.init(Path(tmp))
        from app.core import db
        db.init_schema()
        from app.core import world_ops
        from app.core.auth_dependency import get_current_user
        from app.models import world
        from app.routes.world import router
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://smoke")

        def count():
            return len(world.list_locations())

        def tavern():
            return json.dumps(world.get_location_by_id("aaaa0001"), sort_keys=True)

        async def create(body, lang="en"):
            return await client.post("/world/locations", json=body, headers={"Accept-Language": lang})

        print("[1] seed")
        world.upsert_location(copy.deepcopy(TAVERN), sync_world=True)
        gallery = {}
        for lid in ("bbbb0001", "bbbb0002"):
            world.upsert_location({"id": lid, "name": "Mill", "description": lid, "rooms": []}, sync_world=True)
            gallery[lid] = Path(tmp) / "world_gallery" / lid / "one.png"
            gallery[lid].parent.mkdir(parents=True)
            gallery[lid].write_bytes(b"picture")
        check("three places", count(), 3)
        before = tavern()
        check("the Tavern has its item", '"mug"' in before, True)

        print("[2] New and Copy")
        check("New with a free name", (await create(new_body("Harbour"))).status_code, 200)
        check("four places", count(), 4)
        for name in ("Tavern", " tAVERN ", "Harbour"):
            check(f"New with the taken name {name!r}", (await create(new_body(name))).status_code, 409)
        check("still four places", count(), 4)
        check("the Tavern is untouched", tavern() == before, True)
        check("Copy with the taken name", (await create(copy_body("Tavern"))).status_code, 409)
        check("the Tavern is untouched by Copy", (count(), tavern() == before), (4, True))
        check("Copy with a free name", (await create(copy_body("Tavern (copy)"))).status_code, 200)
        check("the same Copy again", (await create(copy_body("Tavern (copy)"))).status_code, 409)
        check("five places", count(), 5)

        print("[3] the message")
        for lang, want in (("en", 'A place named "Tavern" already exists.'),
                           ("de", 'Ein Ort namens "Tavern" existiert bereits.')):
            check(f"refusal in {lang}", (await create(new_body("tavern"), lang)).json().get("detail"), want)

        print("[4] at the same time")
        codes = [r.status_code for r in await asyncio.gather(*(create(new_body("Quay")) for _ in range(8)))]
        check("one is created, seven are refused", (codes.count(200), codes.count(409)), (1, 7))
        check("six places", count(), 6)

        print("[5] World Dev and imports")
        world_ops.create_location_with_extras({"name": "Quay", "rooms": [], "create_new": True})
        check("create_new makes a second place of that name", count(), 7)
        world_ops.create_location_with_extras({"name": "Harbour", "description": "edited", "rooms": []})
        check("without it the name is an edit", (count(), world.resolve_location("Harbour")["description"]), (7, "edited"))

        print("[6] Delete")
        check("by name nothing is deleted", (await client.delete("/world/locations/Mill")).status_code, 404)
        check("seven places", count(), 7)
        check("by id", (await client.delete("/world/locations/bbbb0001")).status_code, 200)
        check("six places left", count(), 6)
        check("the other Mill stays with its gallery",
              (bool(world.get_location_by_id("bbbb0002")), gallery["bbbb0002"].is_file()), (True, True))
        check("the deleted one is gone with its gallery",
              (world.get_location_by_id("bbbb0001"), gallery["bbbb0001"].exists()), (None, False))
        check("a second delete", (await client.delete("/world/locations/bbbb0001")).status_code, 404)
        await client.aclose()

    print("[7] the admin page")
    tab = (ROOT / "frontend/src/tabs/world/WorldTab.tsx").read_text(encoding="utf-8")
    posts = [part.split("toast(")[0] for part in tab.split("apiPost('/world/locations',")[1:]]
    check("both dialogs create", [("create_new: true" in p) for p in posts], [True, True])
    check("the list drops no row", "new Map<string, Location>" in tab, False)
    editor = (ROOT / "frontend/src/tabs/world/LocationEditor.tsx").read_text(encoding="utf-8")
    check("the editor deletes by id",
          re.findall(r"apiDelete\(`/world/locations/\$\{encodeURIComponent\(([\w.]+)\)\}`\)", editor), ["location.id"])

    print("FAILED: %d" % FAILED if FAILED else "all checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
