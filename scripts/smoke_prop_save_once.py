#!/usr/bin/env python3
"""One Save of the prop editor: orientation, on/off, pane looks and water travel with the other fields, under one revision.

Usage:  ./.venv/bin/python scripts/smoke_prop_save_once.py

No server, no GPU, no Blender: a temp store with stub meshes; the bake of the walking surface is a counter.

THE FIXTURE. A prop with three variants. Variant 0 and 1 have a full mesh each, variant 0 a low one that was made from it,
variant 2 has none. The full mesh of 0 has a pane ``glass_1``. The full mesh of 1 has water r1 (level 0.5, bed 0) in a box
of 2 x 1 x 2, rendered 2 m wide, so 1 model unit is 1 m.

EXPECTED, by hand
[1] One body: description, orientation y 90 and pane look of variant 0; of variant 1 off and r1 with level 0.7 and look lake.
    -> prop sidecar written ONCE, all five stored, the low mesh turned with its full one, r1 0.7 deep (0.7 - 0, scale 1) and
    lake's own tint; ONE bake asked for, of variant 0 alone (only it was turned). The same orientation again -> no bake.
[2] The revision covers the mesh file: an orientation alone moves it, a water edit alone moves it, another active mesh moves
    it, and a read does not. The body of [1] with the revision from before any of them -> 409, every file under the prop
    byte for byte as it was, no bake.
[3] What is refused is refused whole (422 on the route), every file as it was:
      an orientation that is no number; an orientation of variant 2 (no mesh); all variants off; an on/off that is no
      boolean; the switch of a variant that is generating (its unchanged state is accepted); a pane the mesh does not have;
      an unknown water area NEXT TO a good orientation of the variant before it; water of a mesh without any.
    A prop sidecar that cannot be written -> the error comes through, and orientation and water are back as they were.
[4] The three routes that wrote one of these fields alone are gone; detect/add/remove of water keep theirs.
[5] The revisions of the game (``action_revision``, ``document_revision``) are still the document's alone: a turned mesh is
    no other action, and a placement authored against the document stays valid.
[6] What a detection finds is nobody's edit. Variant 1 is turned by 90 (its water is stale, none is listed), then the detection
    after the bake finds one area: the revision from before it still saves (200). Found again at level 0.4 instead of 0.5 beside
    a new second area -> the revision stands, the known area keeps its id r1, the new one is r2. Switching r1 off moves the
    revision, and finding it again after that does not.
[7] Only a save that switches a variant is asked for one that stays on: with every variant off in the store (an old record), a
    description saves (200), a switch-off is refused (422), a switch-on saves. The last ACTIVE variant is not deleted, 409 and
    every file as it was, though others stand beside it; a variant that is off is.
"""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP = Path(tempfile.mkdtemp(prefix="prop-save-once-"))
os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(TMP / "world"), str(TMP / "instance")

from app.core import paths  # noqa: E402

paths.init(TMP / "world")
paths.init_instance(TMP / "instance")

from fastapi import HTTPException  # noqa: E402

from app.core import db, props as store  # noqa: E402
from app.core.model_store import read_sidecar, write_sidecar  # noqa: E402
from app.core.model_surface import _source_of  # noqa: E402
from app.core.model_water import detect_water, read_water, water_path  # noqa: E402
from app.routes import prop_variants, world  # noqa: E402

FAILED = []


def check(label, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok or not detail else f" — {detail}"))
    if not ok:
        FAILED.append(label)


def mesh(pid, index, tier="full", **meta):
    gallery = store.model_gallery(pid, index)
    path = gallery.new_path()
    path.write_bytes(f"glTF-stub {index} {tier} {len(gallery.files())}".encode())
    write_sidecar(path, {"tier": tier, "source": "upload", **meta})
    gallery.select(path.name, tier)
    return path


def water(model):
    region = {"id": "r1", "kind": "basin", "confidence": "sure", "enabled": True, "holes": [], "level": 0.5, "bed": 0.0,
              "outline": [[0, 0], [2, 0], [2, 2], [0, 2]], "area_m2": 4.0, "depth_m": 0.5,
              "look": {"preset": "pool", "tint": "#3aa7c4", "clarity": 0.75}}
    water_path(model).write_text(json.dumps({
        "version": 1, "source": _source_of(model), "rotation": {"x": 0, "y": 0, "z": 0}, "detected_at": "2026-01-01T00:00:00",
        "target_m": 2, "measure": "xyz", "box_min": [0, 0, 0], "box_max": [2, 1, 2], "extent_snapped": [2, 1, 2],
        "regions": [region]}))


def files(pid):
    return {str(p.relative_to(TMP)): p.read_bytes() for p in sorted(store._prop_dir(pid).rglob("*")) if p.is_file()}


def revision(pid):
    return store.get_prop(pid)["revision"]


def save(pid, variants, base=None):
    """(status, answer or detail) of the editor's one request."""
    try:
        return 200, world._prop_bulk_update_sync(pid, {"base_revision": base or revision(pid), "variants": variants})
    except HTTPException as exc:
        return exc.status_code, exc.detail


def main():
    db.init_schema()
    bakes = []
    store.bake_surfaces = lambda pid, variant=None, **kw: bakes.append(variant)
    store._demand_low = lambda *a, **kw: None
    pid = store.create_prop(name="Basin")["id"]
    store.add_variant(pid)
    store.add_variant(pid)
    pane = {"id": "glass_1", "kind": "glass", "size_m": [1, 1], "normal": [0, 0, 1], "source": "manual", "faces": 2}
    full = mesh(pid, 0, areas=[pane])
    low = mesh(pid, 0, "low", inherits_from=full.name)
    pool = mesh(pid, 1)
    water(pool)
    a, b, c = (v["uid"] for v in store.list_variants(pid))
    store.get_prop(pid)
    first = revision(pid)
    check("a read does not move the revision", revision(pid) == first)
    row = store.list_variants(pid)[1]
    check("the list carries what the draft starts from",
          row.get("rotation") == {"x": 0, "y": 0, "z": 0} and row.get("water") == [
              {"id": "r1", "enabled": True, "look": {"preset": "pool", "tint": "#3aa7c4", "clarity": 0.75}, "level": 0.5}],
          str((row.get("rotation"), row.get("water"))))

    print("[1] one body")
    body = {a: {"description": "a stone basin", "rotation": {"x": 0, "y": 90, "z": 0},
                "area_defaults": {"glass_1": {"preset": "mirror"}}},
            b: {"active": False, "water": [{"id": "r1", "level": 0.7, "look": {"preset": "lake"}}]}}
    writes, real = [], store._write_sidecar

    def counted(*args):
        writes.append(1)
        return real(*args)
    with patch.object(store, "_write_sidecar", counted):
        status, answer = save(pid, body)
    check("accepted", status == 200, str(answer))
    rows = store.list_variants(pid)
    region = (read_water(pool, {}) or {"regions": [{}]})["regions"][0]
    check("the prop sidecar is written once", len(writes) == 1, str(len(writes)))
    check("description, orientation and pane look of variant 0", rows[0]["description"] == "a stone basin"
          and read_sidecar(full).get("rotation") == {"x": 0, "y": 90, "z": 0}
          and rows[0]["area_defaults"] == {"glass_1": {"preset": "mirror"}})
    check("the low mesh is turned with it", read_sidecar(low).get("rotation") == {"x": 0, "y": 90, "z": 0})
    check("variant 1 is off", rows[1]["active"] is False)
    check("the water: level, depth, look", (region.get("level"), round(region.get("depth_m", 0), 6), region.get("look")) == (
        0.7, 0.7, {"preset": "lake", "tint": "#2d6a86", "clarity": 0.5}), str(region))
    check("one bake, of the turned variant", bakes == [0], str(bakes))
    check("the answer names the new revision and the stored values", status == 200 and answer["revision"] == revision(pid)
          and answer["variants"][0]["rotation"]["y"] == 90 and answer["variants"][1]["water"][0]["level"] == 0.7)
    status, _ = save(pid, {a: {"rotation": {"x": 0, "y": 90, "z": 0}}})
    check("the same orientation again bakes nothing", status == 200 and bakes == [0], str((status, bakes)))

    print("[2] a stale revision writes nothing, not to the mesh file either")
    for what, change in (("an orientation", lambda: save(pid, {a: {"rotation": {"x": 0, "y": 180, "z": 0}}})),
                         ("a water edit", lambda: save(pid, {b: {"water": [{"id": "r1", "enabled": False}]}})),
                         ("another active mesh", lambda: mesh(pid, 1))):
        old = revision(pid)
        change()
        check(what + " alone moves the revision", revision(pid) != old)
        before, asked = files(pid), len(bakes)
        status, _ = save(pid, body, old)
        check("the draft from before is refused, every file as it was",
              status == 409 and files(pid) == before and len(bakes) == asked, str(status))
    store.model_gallery(pid, 1).select(pool.name, "full")

    print("[3] refused whole")
    store.set_variant_active(pid, 1, True)
    turn = {"rotation": {"x": 90, "y": 0, "z": 0}}
    for label, bad in (
            ("an orientation that is no number", {a: {"rotation": {"x": "much", "y": 0, "z": 0}}}),
            ("an orientation without a mesh", {c: turn}),
            ("all variants off", {uid: {"active": False} for uid in (a, b, c)}),
            ("an on/off that is no boolean", {b: {"active": "no"}}),
            ("a pane the mesh does not have", {a: {"area_defaults": {"glass_9": {"preset": "glass"}}}}),
            ("an unknown water area beside a good orientation", {a: turn, b: {"water": [{"id": "r9", "level": 0.6}]}}),
            ("water of a mesh without any", {a: {"water": [{"id": "r1", "level": 0.6}]}})):
        before, asked = files(pid), len(bakes)
        status, detail = save(pid, bad)
        check(label, status == 422 and files(pid) == before and len(bakes) == asked, str((status, detail)))
    before = files(pid)
    with patch.object(store, "variant_generating", lambda p, v: v == 1):
        status, detail = save(pid, {b: {"active": False}})
        check("the switch of a generating variant", status == 422 and files(pid) == before, str((status, detail)))
        status, detail = save(pid, {b: {"active": True, "description": "a pool"}})
        check("its unchanged state is no switch", status == 200, str((status, detail)))
    before, asked = files(pid), len(bakes)

    def full_disk(*_args):
        raise OSError("disk full")
    with patch.object(store, "_write_sidecar", full_disk):
        try:
            save(pid, {a: {**turn, "description": "new"}, b: {"water": [{"id": "r1", "level": 0.6}]}})
            check("a sidecar that cannot be written is an error", False)
        except OSError:
            check("a sidecar that cannot be written: everything is back", files(pid) == before and len(bakes) == asked,
                  str([k for k, v in files(pid).items() if before.get(k) != v]))

    print("[4] the routes")
    paths_of = {(method, route.path) for router in (world.router, prop_variants.router) for route in router.routes
                for method in getattr(route, "methods", ())}
    base = "/world/props/{prop_id}"
    for path in ("/rotation", "/variants/{index}/active", "/variants/{index}/area-defaults"):
        check("gone: POST " + path, ("POST", base + path) not in paths_of)
    for method, path in (("POST", "/bulk"), ("POST", "/variants/{index}/water/detect"), ("PATCH", "/variants/{index}/water")):
        check(f"stays: {method} {path}", (method, base + path) in paths_of)

    print("[5] the runtime's revision")
    old = store.get_prop(pid)
    save(pid, {a: {"rotation": {"x": 0, "y": 30, "z": 0}}})
    now = store.get_prop(pid)
    check("a turned mesh is no other action", all(
        old[key] == now[key] for key in ("action_revision", "document_revision")) and old["revision"] != now["revision"])

    print("[6] a detection is nobody's edit")
    found = [json.loads(water_path(pool).read_text())]
    found[0]["regions"] = [{**found[0]["regions"][0], "level": 0.5, "enabled": True,
                            "look": {"preset": "pool", "tint": "#3aa7c4", "clarity": 0.75}}]
    found[0]["regions"][0].pop("level_user", None)

    def detect(fix):
        with patch("app.blender.runner.is_available", return_value=True), \
             patch("app.blender.runner.run", side_effect=lambda *a, **k: {"ok": True, "data": copy.deepcopy(found[0])}), \
             patch("app.blender.refine.take_lod_slot", return_value=True), \
             patch("app.blender.refine.free_lod_slot"):
            result, reason = detect_water(pool, fix, target_m=2, measure="xyz")
        assert reason == "ok", reason
        return result
    turned = {"x": 0, "y": 90, "z": 0}
    status, answer = save(pid, {b: {"rotation": turned}})
    check("the water of a turned mesh is not listed", status == 200 and not answer["variants"][1]["water"], str(answer))
    detect(turned)
    check("the detection after the bake leaves the revision", revision(pid) == answer["revision"])
    status, detail = save(pid, {b: {"description": "a round pool"}}, answer["revision"])
    check("the next Save goes through", status == 200, str(detail))
    old = revision(pid)
    far = {**found[0]["regions"][0], "id": "r1", "outline": [[5, 5], [6, 5], [6, 6], [5, 6]]}
    found[0]["regions"] = [far, {**found[0]["regions"][0], "id": "r2", "level": 0.4}]
    again = {r["id"]: r for r in detect(turned)["regions"]}
    check("found again at another level: the revision stands", revision(pid) == old)
    check("a known area keeps its id, a new one gets the next", sorted(again) == ["r1", "r2"] and again["r1"]["level"] == 0.4
          and again["r2"]["outline"][0] == [5, 5], str({k: r["level"] for k, r in again.items()}))
    status, _ = save(pid, {b: {"water": [{"id": "r1", "enabled": False}]}})
    edited = revision(pid)
    check("an admin's choice moves it", status == 200 and edited != old)
    kept = {r["id"]: r["enabled"] for r in detect(turned)["regions"]}
    check("found again after it: choice and revision stand", kept == {"r1": False, "r2": True} and revision(pid) == edited, str(kept))

    print("[7] the last active variant")
    raw = store.read_sidecar(pid)
    for entry in raw["model_variants"]:
        entry["active"] = False
    store._write_sidecar(pid, raw)
    status, detail = save(pid, {c: {"description": "a bowl"}})
    check("a save that switches nothing", status == 200, str(detail))
    status, detail = save(pid, {c: {"active": False}})
    check("a switch-off with none left", status == 422, str((status, detail)))
    status, detail = save(pid, {b: {"active": True}})
    check("a switch-on", status == 200, str(detail))
    before = files(pid)
    try:
        prop_variants.prop_variant_delete(pid, 1)
        check("deleting the last active one is refused", False)
    except HTTPException as exc:
        check("deleting the last active one is refused", exc.status_code == 409 and files(pid) == before, str(exc.detail))
    if len(store.list_variants(pid)) == 3:
        prop_variants.prop_variant_delete(pid, 2)
    check("one that is off is deleted", [v["uid"] for v in store.list_variants(pid)] == [a, b])

    print(f"FAILED: {len(FAILED)}" if FAILED else "all checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
