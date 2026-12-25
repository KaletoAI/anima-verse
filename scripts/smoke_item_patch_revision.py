#!/usr/bin/env python3
"""Smoke: the saves of an item — the patch of its outfit piece, the revision of the Items tab, no job on Save.

Usage:
    ./.venv/bin/python scripts/smoke_item_patch_revision.py

No server, no GPU: a temporary world, the real inventory router, image and mesh generation replaced by recorders.

EXPECTED, DERIVED BY HAND
Stored coat: slots [outer, top], covers [underwear_top], partially_covers [bottom], outfit_types [business], lora wool 0.5,
motion_damping 0.4, material denim, piece_views {back: worn}.
[1] PATCH /inventory/items/coat/outfit-piece {material: leather} -> 200, material leather, every other key as before (a
    whole-body PUT that leaves slots out is a 400, one that leaves covers out empties it).
[2] {material: auto} and {mesh_mode: null} drop their key. {piece_views: {front: generated}} -> {back: worn, front: generated}:
    the view nobody named stays; {back: auto} drops the back alone.
[3] Refused with nothing stored: an unknown key, slots, a bad value beside a good one, an empty body, closable on a shoe,
    a body that is no object -> 400; a tool -> 400; an unknown item -> 404; a hairstyle -> 409.
[4] Two patches of two keys at the same time, each held 0.3 s after its read: both are stored.
[5] GET /inventory/items carries a revision per item. PUT without base_revision -> 428 (code revision_required), with one of
    before a patch -> 409 (code stale) and nothing stored, with the current one -> 200 and the next revision, which is the
    one the list then shows. A finished picture (image, image_meta) changes no revision; a patched material does.
[6] Save starts no job: POST with world_placeable, PUT False -> True: 0 images, 0 meshes. The item lies in a room at that
    moment: it gets its anchor all the same.
[7] POST /inventory/items/{id}/make-assets: image, then mesh, once each -> "queued". After a failed attempt (auto_error, status
    failed) a click tries again. With a mesh -> "present", 0 jobs. Not placeable -> 409, unknown -> 404, media off -> 409,
    each 0 jobs.
[8] A restart starts nothing for a placeable item that merely has no mesh; one whose job it interrupted goes on.
[9] What a package makes is no save of an editor: add_item placeable, and update_item False -> True, make image and mesh once
    each; a later update makes nothing.
[10] The database refuses the write of an item (_save_items False), or the file of the shared library cannot be written: PATCH, PUT
    and POST -> 500, never "ok"; the stored item is as before, no anchor is set, no job starts.
[11] A mesh job that starts between the look at the record and the mark of the image step wins: "running", 0 images, its record
    stays as it is.
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="item-patch-")
os.environ.update(STORAGE_DIR=TMP, INSTANCE_DIR=TMP, ANIMATION_CLIPS_DIR=str(Path(TMP) / "clips"))
from app.core import paths  # noqa: E402
paths.init(TMP)
paths.init_instance(TMP)
from app.core.db import init_schema  # noqa: E402
init_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.core import item_images, item_mesh, item_placement  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.imagegen import base as imagegen_base  # noqa: E402
from app.models import inventory  # noqa: E402
from app.routes.inventory import router  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        FAILS.append(label)


app = FastAPI()
app.include_router(router)
app.dependency_overrides[require_admin] = lambda: {"role": "admin"}


@app.exception_handler(imagegen_base.MediaGenerationDisabled)
async def _off(_request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


client = TestClient(app)
events = []
media = {"on": True, "image_ok": True}


def fake_image(item_id, *_a, **_kw):
    events.append(("image", item_id))
    return media["image_ok"]


def fake_mesh(item_id, *_a, **_kw):
    events.append(("mesh", item_id))
    return {"status": "queued"}


def settle():
    for th in list(threading.enumerate()):
        if th.name.startswith("item-assets-"):
            th.join(10)


def piece(item_id="coat"):
    return inventory.get_item(item_id)["outfit_piece"]


def revision(item_id="coat"):
    return next(i for i in client.get("/inventory/items").json()["items"] if i["id"] == item_id).get("revision")


def code(r):
    detail = r.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


def run():
    inventory.add_item("Coat", item_id="coat", category="outfit_piece", prompt_fragment="a long coat", outfit_piece={
        "slots": ["outer", "top"], "covers": ["underwear_top"], "partially_covers": ["bottom"], "outfit_types": ["business"],
        "lora": {"name": "wool", "strength": 0.5}, "motion_damping": 0.4, "material": "denim",
        "piece_views": {"back": "worn"}})
    inventory.add_item("Shoe", item_id="shoe", category="outfit_piece", outfit_piece={"slots": ["feet"]})
    inventory.add_item("Lamp", item_id="lamp", category="tool")
    url = "/inventory/items/coat/outfit-piece"

    print("[1] one key")
    before = piece()
    r = client.patch(url, json={"material": "leather"})
    check("[1] status", r.status_code, 200)
    check("[1] only the material changed", piece(), {**before, "material": "leather"})
    check("[1] slots and covers", (piece()["slots"], piece()["covers"]), (["outer", "top"], ["underwear_top"]))
    check("[1] a PUT without covers empties them (the control)", client.put("/inventory/items/coat", json={
        "base_revision": revision(), "outfit_piece": {"slots": ["outer", "top"]}}).json()["item"]["outfit_piece"]["covers"], [])

    print("[2] clearing, per view")
    client.patch(url, json={"mesh_mode": "own_mesh"})
    client.patch(url, json={"material": "auto", "mesh_mode": None})
    check("[2] keys dropped", [k in piece() for k in ("material", "mesh_mode")], [False, False])
    client.patch(url, json={"piece_views": {"front": "generated"}})
    check("[2] the other view stays", piece().get("piece_views"), {"back": "worn", "front": "generated"})
    client.patch(url, json={"piece_views": {"back": "auto"}, "cutout_openings": {"front": "off"}, "ghost_text": "plain"})
    check("[2] back dropped, two more keys", [piece().get(k) for k in ("piece_views", "cutout_openings", "ghost_text")],
          [{"front": "generated"}, {"front": "off"}, "plain"])

    print("[3] refused")
    before = piece()
    for body in ({"colour": "red"}, {"slots": ["head"]}, {"material": "leather", "closable": "yes"}, {},
                 {"piece_views": {"front": "somewhere"}}, {"piece_views": {"top": "worn"}}, {"mesh_mode": "paper"},
                 {"material": "wood"}, {"ghost_text": 3}, {"cutout_openings": "off"}):
        check(f"[3] {body}", client.patch(url, json=body).status_code, 400)
    check("[3] no object", client.patch(url, json=["material"]).status_code, 400)
    check("[3] nothing stored", piece(), before)
    check("[3] a shoe is never open", client.patch("/inventory/items/shoe/outfit-piece", json={"closable": True}).status_code, 400)
    check("[3] a tool", client.patch("/inventory/items/lamp/outfit-piece", json={"material": "metal"}).status_code, 400)
    check("[3] unknown", client.patch("/inventory/items/nope/outfit-piece", json={"material": "metal"}).status_code, 404)
    inventory.add_item("Bun", item_id="bun", category="garment", garment={"kind": "hair", "slot": "hair"})
    check("[3] hairstyle", client.patch("/inventory/items/bun/outfit-piece", json={"material": "metal"}).status_code, 409)

    print("[4] two at once")
    real = inventory.get_item

    def slow(item_id, *a, **kw):
        found = real(item_id, *a, **kw)
        time.sleep(0.3)
        return found
    with patch.object(inventory, "get_item", slow):
        both = [threading.Thread(target=inventory.patch_outfit_piece, args=("coat", change))
                for change in ({"material": "knit"}, {"closable": False})]
        [th.start() for th in both]
        [th.join(20) for th in both]
    check("[4] both stored", (piece().get("material"), piece().get("closable")), ("knit", False))

    print("[5] the revision")
    old = revision()
    check("[5] a revision", isinstance(old, str) and len(old), 32)
    r = client.put("/inventory/items/coat", json={"name": "New"})
    check("[5] without", (r.status_code, code(r)), (428, "revision_required"))
    inventory.set_item_image_meta("coat", {"backend": "x"})
    inventory.update_item("coat", {"image": "a.png"})
    check("[5] a picture changes none", revision(), old)
    client.patch(url, json={"material": "metal"})
    check("[5] a material does", revision() == old, False)
    r = client.put("/inventory/items/coat", json={"base_revision": old, "name": "New"})
    check("[5] stale", (r.status_code, code(r), inventory.get_item("coat")["name"]), (409, "stale", "Coat"))
    r = client.put("/inventory/items/coat", json={"base_revision": revision(), "name": "New"})
    check("[5] current", (r.status_code, inventory.get_item("coat")["name"]), (200, "New"))
    check("[5] the answer names the next one", r.json()["item"].get("revision") == revision() != old, True)
    check("[5] never stored", {"revision", "base_revision"} & set(inventory.get_item("coat")), set())
    r = client.post("/inventory/items", json={"name": "Cup", "id": "cup"})
    check("[5] a new item's too", r.json()["item"].get("revision"), revision("cup"))

    print("[6] Save starts no job")
    events.clear()
    client.post("/inventory/items", json={"name": "Vase", "id": "vase", "world_placeable": True, "world_size_m": 0.3})
    with patch.object(item_placement, "backfill_anchors") as anchors:
        r = client.put("/inventory/items/cup", json={"base_revision": revision("cup"), "world_placeable": True})
        check("[6] anchored", [c.args for c in anchors.call_args_list], [("cup",)])
    settle()
    check("[6] saved", (r.status_code, inventory.get_item("vase")["world_placeable"], inventory.get_item("cup")["world_placeable"]),
          (200, True, True))
    check("[6] no job", events, [])

    print("[7] the button")

    def make(item_id):
        events.clear()
        answer = client.post(f"/inventory/items/{item_id}/make-assets", json={})
        settle()
        return answer
    media["image_ok"] = False
    check("[7] a failing one", (make("vase").json(), events), ({"status": "queued"}, [("image", "vase")]))
    check("[7] says why", bool((item_mesh.mesh_meta("vase") or {}).get("auto_error")), True)
    media["image_ok"] = True
    check("[7] tried again", (make("vase").json(), events), ({"status": "queued"}, [("image", "vase"), ("mesh", "vase")]))
    item_mesh._write_meta(item_mesh.mesh_paths("vase")[1], {"status": "failed", "error": "refused"})
    check("[7] after a failed mesh", (make("vase").json(), events),
          ({"status": "queued"}, [("image", "vase"), ("mesh", "vase")]))
    check("[7] not placeable", (make("lamp").status_code, events), (409, []))
    check("[7] unknown", (make("nope").status_code, events), (404, []))
    media["on"] = False
    check("[7] media off", (make("vase").status_code, events), (409, []))
    media["on"] = True
    glb = item_mesh.mesh_paths("vase")[0]
    glb.write_bytes(b"glb")
    check("[7] there already", (make("vase").json(), events), ({"status": "present"}, []))
    glb.unlink()

    print("[8] restart")
    item_mesh._write_meta(item_mesh.mesh_paths("vase")[1], {"status": "running", "started_at": "x"})
    events.clear()
    counts = item_mesh.recover_interrupted()
    settle()
    check("[8] only the interrupted one", (events, counts), ([("image", "vase"), ("mesh", "vase")], {"reset": 1, "requeued": 1}))

    print("[9] a package")
    events.clear()
    inventory.add_item("Notebook", item_id="notebook", world_placeable=True)
    settle()
    check("[9] a new item", events, [("image", "notebook"), ("mesh", "notebook")])
    inventory.add_item("Letter", item_id="letter")
    events.clear()
    inventory.update_item("letter", {"world_placeable": True})
    settle()
    check("[9] an item that becomes placeable", events, [("image", "letter"), ("mesh", "letter")])
    events.clear()
    inventory.update_item("letter", {"world_placeable": True, "description": "sealed"})
    settle()
    check("[9] once", events, [])


    print("[10] a write that fails")
    before = (inventory.get_item("coat"), inventory.get_item("lamp"))
    events.clear()
    with patch.object(inventory, "_save_items", lambda *_a, **_kw: False), patch.object(item_placement, "backfill_anchors") as anchors:
        codes = [client.patch("/inventory/items/coat/outfit-piece", json={"material": "metal"}).status_code,
                 client.put("/inventory/items/lamp", json={"base_revision": revision("lamp"), "world_placeable": True}).status_code,
                 client.post("/inventory/items", json={"name": "Lost", "id": "lost"}).status_code]
        settle()
        check("[10] PATCH, PUT, POST", codes, [500, 500, 500])
        check("[10] no follow-up", (anchors.call_count, events), (0, []))
    check("[10] stored as before", (inventory.get_item("coat"), inventory.get_item("lamp")), before)

    def full(*_a, **_kw):
        raise OSError("disk full")
    with patch.object(inventory, "_get_shared_dir", lambda: Path(TMP) / "shared"):
        (Path(TMP) / "shared" / "items").mkdir(parents=True, exist_ok=True)
        inventory._invalidate_shared_items_cache()
        inventory._save_shared_items([{**before[1], "id": "shared_lamp", "name": "Shared lamp"}])
        with patch.object(inventory, "_save_shared_items", full):
            base = client.get("/inventory/items/shared_lamp").json()["item"]["revision"]
            status = client.put("/inventory/items/shared_lamp", json={"base_revision": base, "name": "New"}).status_code
        check("[10] shared", (status, inventory.get_item("shared_lamp")["name"]), (500, "Shared lamp"))
    inventory._invalidate_shared_items_cache()

    print("[11] a mesh job in between")
    inventory.add_item("Bowl", item_id="bowl", world_placeable=True, make_assets=False)
    record = {"status": "running", "started_at": "now"}
    real_mark = item_mesh._mark_image_step

    def late(item_id, running):
        if running:
            item_mesh._write_meta(item_mesh.mesh_paths(item_id)[1], record)
        return real_mark(item_id, running)
    events.clear()
    with patch.object(item_mesh, "_mark_image_step", late):
        check("[11] answers running", item_mesh.ensure_world_assets("bowl"), "running")
    settle()
    check("[11] no image, the record stays", (events, item_mesh.mesh_meta("bowl").get("status"), item_mesh.mesh_meta("bowl").get("step")),
          ([], "running", None))
    check("[11] not held", "bowl" in item_mesh._AUTO_IN_FLIGHT, False)


with (patch.object(item_images, "generate_item_image_sync", fake_image), patch.object(item_mesh, "start_generate", fake_mesh),
      patch.object(imagegen_base, "media_generation_enabled", lambda: media["on"])):
    run()
print(f"\nFAILED: {len(FAILS)}: {FAILS}" if FAILS else "\nALL OK")
sys.exit(1 if FAILS else 0)
