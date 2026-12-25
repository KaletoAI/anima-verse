#!/usr/bin/env python3
""""Take from …": another character's finished own-mesh piece as the source, on a click (garments.take_from).

Usage:
    ./.venv/bin/python scripts/smoke_garment_take_from.py

Throwaway storage, no hub, no GPU, no Blender, no server. The fixture is smoke_garment_chain.py's (dress, grey
images, render / mesh / decimation stubs), the base views moved down by dy as in smoke_garment_refit_source.py. Its
dress is a bare cylinder the fit pushes out of the body by up to 21.6 cm, which three shape gates refuse (max_push_m,
deep_push_share, new_edge_max_m: ruled later than the fixture) — they are raised here; the frame gate, which decides
the cases below, is the real one. A base mask is 1000 px high (Hb), so dy px = dy / 1000 Hb; the registration allows
0.04 Hb.

Expected, by hand:
[1] Demo on a base with dy 20 makes the dress once: 4 renders (worn front + back, piece-only front + back), 1 mesh.
[2] Mia (same dress worn, own profile picture, base dy 40) and Zoe (base dy 80) never made the dress: a plain run
    costs 4 renders + 2 cut-out upscales + 1 mesh = 7 hub jobs, no refit is offered, Demo is. Nothing is taken without
    the click. Demo's kept base views are removed first (a group from before they were kept), so looking has something
    it could write: garment_info("Mia"), the Wardrobe's overview, the estimate and the offer leave every file of Demo's
    byte-identical. Only the single-piece route carries the offer: garment_info has no "take_from", and the overview
    looks at nobody else (0 find_source calls for another character).
    - The route: an unknown donor -> 404; Zoe, who has no finished dress -> 409; Demo taking from Mia -> 409.
    - Mia takes it: shift 40 - 20 = 20 px = 0.02 Hb, inside the caps -> accepted; 0 renders, 0 mesh calls, 1
      decimation; refitted True, source = Demo's group and base, garment_info.refit.taken_from Demo, nothing offered
      any more; Demo's files are the same as before plus the base views kept with his group (2 pictures, 2 records).
    - Zoe takes it: shift 80 - 20 = 60 px = 0.06 Hb -> refused: 0 renders, 0 mesh calls, the refit offer
      (refit_stopped), no
      copy left in her group, Demo offered again — and Mia, whose taken group is a source like any other.
    - Demo cannot take Mia's (pictures of its own); nobody can take from a character without the dress; a changed text
      of the dress (FRAGMENT2) -> nobody is offered.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

import smoke_garment_chain as sc  # noqa: E402
from smoke_garment_refit_source import moved  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"[:300]))
    if not ok:
        FAILS.append(label)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="garment-take-from-") as tmp:
        root = Path(tmp)
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        os.environ["ANIMATION_CLIPS_DIR"] = str(root / "clips")
        os.environ["ANIMATION_RIG_FILE"] = str(root / "reference.fbx")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        paths.get_config_path().write_text(json.dumps({"packages": {"enabled": "human"}}))
        from app.core import config
        config.load(paths.get_config_path(), instance_path=root / "instance/config.json")
        from app.core import db
        db.init_schema()
        plugins = root / "plugins"
        shutil.copytree(ROOT / "plugins" / "human", plugins / "human")
        from app.plugins.loader import discover_packages
        discover_packages(plugins, force=True)

        from app.blender import refine
        from app.core import (base_body, expression_regen, garment_assembly, garment_fit, garment_set, garment_source,
                              garments, model_refs, sync_topics)
        from app.core import garment_store as gs
        from app.imagegen import service
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)

        # --- stubs (smoke_garment_chain's, the renders moved by the base's dy) ----
        RENDERS, MESHES, DECIMATES = [], [], []
        state = {"dy": 0}
        charmod.run_rembg = sc.rembg_stub

        def recorder(character_name, *, output_stem, **kw):
            g = kw["sidecar_extra"]["garment"]
            RENDERS.append((g["step"], g["view"], g["fsig"]))
            arr = moved(sc.WORN if g["step"] == "worn" else sc.GHOST, state["dy"])
            side = kw["override_width"]
            if g.get("stage") == "draft":
                canvas = arr  # the drafted worn back: a fresh render in its own frame
            else:
                canvas = np.full((kw["override_height"], side, 3), 128, dtype=np.uint8)
                dy, dx = (canvas.shape[0] - arr.shape[0]) // 2, (side - arr.shape[1]) // 2
                canvas[dy:dy + arr.shape[0], dx:dx + arr.shape[1]] = arr
            out = Path(str(output_stem) + ".png")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(sc.png(canvas))
            out.with_suffix(".json").write_text(json.dumps({"seed": 1000 + g.get("attempt", 0),
                                                            **kw["sidecar_extra"]}))
            return out

        expression_regen.render_character_image = recorder

        class FakeService:
            def generate_mesh(self, **kw):
                MESHES.append(kw)
                Path(kw["output_path"]).write_bytes(sc.dress_glb())
                return {"ok": True, "path": kw["output_path"], "backend": "FakeMesh",
                        "routing": {"occasion": kw.get("occasion")}}

            def upscale_image(self, data, **kw):
                raise RuntimeError("no upscaler in the smoke")

            def list_upscale_backends(self):
                return []

            def list_face_retexture_backends(self):
                return []

        service.get_image_service = lambda: FakeService()

        def decimate_to(path_in, target_tris, out, merge_vertices=False, **_kw):
            data = Path(path_in).read_bytes()
            DECIMATES.append(Path(out).parent.name)
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(data)
            return {"ok": True, "path": str(out), "tris_before": 1, "tris": 1, "ratio": 0.5, "error": ""}

        refine.decimate_to = decimate_to
        garment_assembly.schedule = lambda name, signature=None: True
        sync_topics.changed_at = lambda *a, **k: None
        # Wearing the own-mesh dress asks for the outfit renders: not part of this smoke.
        model_refs.trigger_now = lambda *a, **k: None
        model_refs.schedule_outfit_render = lambda *a, **k: None
        # Task 8 (plan 2026-11-12-unified-worn-pieces): every hook is a Build request now — recorded, so no
        # automatic Build runs beside the chain; the body change runs the Build's chain steps (build_chains).
        from _figure_build_fixtures import record_requests
        record_requests()

        for key in ("max_push_m", "deep_push_share", "new_edge_max_m"):
            garment_fit.CLOTHING_GATES[key] = ("max", 9.0, garment_fit.CLOTHING_GATES[key][2])

        def newcomer(name, n, dy):
            """``name`` on a finished base body whose views are Demo's moved by dy, wearing the dress."""
            check(f"create {name}", save_character_profile(name, human, create_new=True), True)
            pics = get_character_images_dir(name)
            pics.mkdir(parents=True, exist_ok=True)
            (pics / f"{name}_1.png").write_bytes(sc.solid_png((50, 60, 80 + n), 20 + n))
            stored = get_character_profile(name)
            stored["profile_image"] = f"{name}_1.png"
            save_character_profile(name, stored)
            inventory.add_to_inventory(name, hid)
            check(f"{name} wears it", inventory.equip_piece(name, hid, source="smoke").get("status"), "ok")
            bsig = base_body.base_signature(name)
            folder, models = get_character_dir(name) / "model_refs", get_character_dir(name) / "model3d"
            folder.mkdir(parents=True, exist_ok=True)
            for v in base_body.BASE_VIEWS:
                stem = f"tpose_{bsig}" if v == "front" else f"tpose_{v}_{bsig}"
                (folder / f"{stem}.png").write_bytes(sc.png(moved(sc.BASE, dy)))
                (folder / f"{stem}.json").write_text(json.dumps({"base_signature": bsig}))
            unrigged, rigged = sc.base_bodies(hips=True)
            (models / "unrigged").mkdir(parents=True, exist_ok=True)
            (models / "unrigged" / f"{bsig}.glb").write_bytes(unrigged)
            (models / f"{bsig}.glb").write_bytes(rigged)
            (models / f"{bsig}.json").write_text(json.dumps({
                "base": True, "rig": "mixamo", "signature": bsig, "format": "glb", "source": "generated"}))
            return bsig

        def files_of(name):
            store = gs._root(name)
            return {str(p.relative_to(store)): p.read_bytes() for p in sorted(store.rglob("*")) if p.is_file()}

        def refused(*args):
            try:
                garments.take_from(*args)
            except ValueError as e:
                return str(e)
            return ""

        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.core.auth_dependency import require_admin
        from app.routes import characters as routes
        api = FastAPI()
        api.include_router(routes.router)
        api.dependency_overrides[require_admin] = lambda: {"role": "admin", "id": "admin"}
        client = TestClient(api)

        def panel(name):
            """The piece dialog's payload: the garment of the single-piece route."""
            answer = client.get(f"/characters/{name}/garments/{hid}")
            check(f"GET {name}", answer.status_code, 200)
            return answer.json()["garment"]

        def post(name, donor):
            answer = client.post(f"/characters/{name}/garments/{hid}/take-from/{donor}")
            return answer.status_code, answer.json().get("detail")

        def counts():
            return len(RENDERS), len(MESHES), len(DECIMATES)

        def delta(before):
            return tuple(n - b for n, b in zip(counts(), before))

        human = {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168,
                 "character_appearance": "slender",
                 "body_slots": {"skin": {"tone": "light"}, "eyes": {"color": "blue"}, "build": {"type": "athletic"},
                                "hair": {"length": "medium", "color": "blonde"}}}
        hid = inventory.add_item(name="Dress", category="outfit_piece", owner="Demo", item_id="dress",
                                 prompt_fragment=sc.FRAGMENT,
                                 outfit_piece={"slots": ["top", "bottom"], "outfit_types": ["casual"],
                                               "mesh_mode": "own_mesh"})["id"]

        print("[1] Demo makes the dress")
        base = newcomer("Demo", 0, 20)
        state["dy"] = 20
        before = counts()
        res = garments.run_garment("Demo", hid)
        made = gs.garment_fsig("Demo", hid)
        check("ok, 4 renders, 1 mesh", (res.get("ok"), res.get("fsig"), delta(before)[:2]), (True, made, (4, 1)))

        print("[2] Take from another character: a click, 0 hub jobs")
        newcomer("Mia", 1, 40)
        newcomer("Zoe", 2, 80)
        for view in gs.GARMENT_VIEWS:
            copy = garment_source.base_copy("Demo", hid, made, view)
            check(f"Demo's kept {view} base view removed", copy.is_file(), True)
            copy.unlink()
            copy.with_suffix(".json").unlink()
        demo_before = files_of("Demo")
        looked = []
        real_find = garment_source.find_source

        def find(name, *args, **kw):
            looked.append(name)
            return real_find(name, *args, **kw)

        garment_source.find_source = find
        check("garment_info carries no offer", "take_from" in garments.garment_info("Mia", hid), False)
        check("the Wardrobe lists the dress", hid in garment_set.wardrobe("Mia")["items"], True)
        check("neither looks at another character", [n for n in looked if n != "Mia"], [])
        garment_source.find_source = real_find
        info = panel("Mia")
        check("Demo's files byte-identical after looking", files_of("Demo") == demo_before, True)
        check("Mia: a plain run costs 7 hub jobs, Demo is offered",
              (garments.run_estimate("Mia", hid).get("hub_jobs"), info.get("cpu_refit"), info.get("take_from")),
              (7, False, [{"character": "Demo"}]))
        check("nothing taken without the click", [k for k in gs.stored_groups("Mia") if k[0] == hid], [])
        check("a character without a finished dress has nothing to take",
              refused("Mia", hid, "Zoe"), garments.NOTHING_TO_TAKE.format(name="Zoe"))
        check("route: unknown donor", post("Mia", "Nobody"), (404, "Character not found"))
        check("route: a donor without a finished dress", post("Mia", "Zoe"),
              (409, garments.NOTHING_TO_TAKE.format(name="Zoe")))
        check("route: Demo has pictures of its own", post("Demo", "Mia"), (409, garments.OWN_PICTURES))
        check("a refusal writes nothing for Demo", files_of("Demo") == demo_before, True)
        before = counts()
        res = garments.take_from("Mia", hid, "Demo")
        check("started", res.get("started") or res.get("queued"), True)
        check("idle", garments.wait_idle(120), True)
        check("0 renders, 0 mesh, 1 decimation", delta(before), (0, 0, 1))
        fm = gs.garment_fsig("Mia", hid)
        rec = gs.read_record(gs.garment_path("Mia", hid, fm, "fit").with_suffix(".json"))
        source = rec.get("source") or {}
        check("fit accepted, a refit of Demo's group", (rec.get("accepted"), rec.get("refitted"), source.get("fsig"),
                                                   source.get("bsig")), (True, True, made, base))
        reg = (rec.get("frame") or {}).get("registration") or {}
        check("shift_px [20, 0]", [round(v) for v in reg.get("shift_px") or []], [20, 0])
        info = panel("Mia")
        check("the dialog names Demo, offers nobody",
              ((info.get("refit") or {}).get("taken_from"), info.get("take_from")),
              ("Demo", []))
        demo_after = files_of("Demo")
        kept = {str(p.relative_to(gs._root("Demo"))) for v in gs.GARMENT_VIEWS
                for c in [garment_source.base_copy("Demo", hid, made, v)] for p in (c, c.with_suffix(".json"))}
        check("Demo's files untouched, its base views kept with them",
              ({k: v for k, v in demo_after.items() if k not in kept} == demo_before, set(demo_after) - set(demo_before)),
              (True, kept))
        check("Demo keeps its own pictures", refused("Demo", hid, "Mia"), garments.OWN_PICTURES)
        before = counts()
        garments.take_from("Zoe", hid, "Demo")
        check("idle", garments.wait_idle(120), True)
        info = panel("Zoe")
        stopped = info.get("refit_stopped") or {}
        check("Zoe: refused by the frame, nothing spent",
              (delta(before), garment_source.FRAME_REFUSED in str(stopped.get("reason")), stopped.get("attempt")),
              ((0, 0, 0), True, False))
        fz = gs.garment_fsig("Zoe", hid)
        check("no copy left, still offered",
              ([p.name for p in gs.stored_groups("Zoe").get((hid, fz), []) if p.suffix in (".png", ".glb", ".npz")],
               info.get("take_from")), ([], [{"character": "Demo"}, {"character": "Mia"}]))
        check("dress text changed", bool(inventory.update_item(hid, {"prompt_fragment": sc.FRAGMENT2})), True)
        check("another text: nobody is offered", panel("Zoe").get("take_from"), [])

    if FAILS:
        print(f"FAILED ({len(FAILS)}): " + ", ".join(FAILS))
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
