"""A garment's key change that reaches no picture spends no job (review 2026-12-25, clothing-build #2 and #3).

The chain runs with a fake renderer and a fake mesh generator (``smoke_garment_chain``'s stubs); jobs = renders +
meshes. Character Demo has a haired plain body, so a shell piece is worn on the ``bald`` variant of the base view.

Hand-derived:
[1] The own-mesh dress on B1: worn + ghost, front + back = 4 renders, 1 mesh.
[2] Renamed (and other covers): the fingerprint holds the name's noun and the covers -> another fsig, but no prompt and
    no gate reads them. The estimate says refit, 0 hub jobs; the run fits the stored pictures on the CPU: 0 renders,
    0 meshes; until then the old fit is served. A second rename copies from the copy: 0 / 0.
[3] A changed description is in the prompts: no refit, the estimate asks for jobs (> 0).
[4] The shell piece with side views on B1: per view (front, back, left, right) one variant (``bald``, the sides
    ``bald+arms_up``), one worn, one piece-only image = 12 renders, 0 meshes. The group keeps its base views and, as
    frames, the four variants.
[5] B2 (another base, figure 20 px lower): estimate refit / 0 jobs; the run 0 renders, 0 meshes, accepted, refitted. The
    shell reads every view in the frame it was made on: the body masks are B1's (feet row of B1, not B1 + 20).
[6] A group stored before the change has neither base views nor frames: the sweep writes them (nothing is due by the
    update itself, 0 jobs), and B3 is again 0 / 0.
[7] The same group whose variants were replaced since: no frame proves the pictures -> not kept, no source, the piece is
    made again as before (estimate > 0, never a stuck refit).
Old code (this file run in an export of d2ceaea6e): [2] orders 4 renders + 1 mesh per rename, [5] renders every view again.

Usage: ./.venv/bin/python scripts/smoke_garment_picture_inputs.py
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

FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"[:300]))
    if not ok:
        FAILS.append(label)


def moved(arr, dy):
    if not dy:
        return arr
    out = np.full_like(arr, 128)
    out[dy:] = arr[:-dy]
    return out


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="garment-picture-inputs-") as tmp:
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
        from app.core import (base_body, expression_regen, garment_assembly, garment_fit, garment_shell,
                              garment_source, garments, model_refs, refit_pool, shell_base_views, sync_topics)
        from app.core import garment_store as gs
        from app.imagegen import service
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)
        RENDERS, MESHES, SHELL_VIEWS = [], [], []
        state = {"dy": 0}
        charmod.run_rembg = sc.rembg_stub

        def recorder(character_name, *, output_stem, **kw):
            g = kw["sidecar_extra"].get("garment")
            if g is None:
                RENDERS.append(("variant", kw["sidecar_extra"]["base_variant"]["view"]))
                arr = moved(sc.BASE, state["dy"])
            else:
                RENDERS.append((g["step"], g["view"]))
                arr = moved(sc.WORN if g["step"] == "worn" else sc.GHOST, state["dy"])
            side = kw["override_width"]
            if g is not None and g.get("stage") == "draft":
                canvas = arr
            else:
                canvas = np.full((kw["override_height"], side, 3), 128, dtype=np.uint8)
                dy, dx = (canvas.shape[0] - arr.shape[0]) // 2, (side - arr.shape[1]) // 2
                canvas[dy:dy + arr.shape[0], dx:dx + arr.shape[1]] = arr
            out = Path(str(output_stem) + ".png")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(sc.png(canvas))
            out.with_suffix(".json").write_text(json.dumps({"seed": 1, **kw["sidecar_extra"]}))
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
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(Path(path_in).read_bytes())
            return {"ok": True, "path": str(out), "tris_before": 1, "tris": 1, "ratio": 0.5, "error": ""}

        refine.decimate_to = decimate_to
        garment_assembly.schedule = lambda name, signature=None: True
        sync_topics.changed_at = lambda *a, **k: None
        model_refs.trigger_now = lambda name, kinds=None, **kw: None
        model_refs.schedule_outfit_render = lambda name: None
        shell_base_views._gate = lambda *a, **k: {"ok": True, "reasons": []}

        def run(fn, *args, **kw):
            if fn is garment_shell.build_shell:
                SHELL_VIEWS.append(args[2])
            return fn(*args, **kw)  # in this process: the stubs hold

        refit_pool.run = run
        # The fixture's dress is a plain tube: whether it sits well is not this smoke's question.
        garment_fit.gate = lambda m, gates: (True, [])
        base_body.hair_text = lambda character_name, profile=None: "long blonde hair"
        from _figure_build_fixtures import record_requests
        record_requests()

        human = {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168,
                 "character_appearance": "slender",
                 "body_slots": {"skin": {"tone": "light"}, "eyes": {"color": "blue"},
                                "build": {"type": "athletic"}, "hair": {"length": "medium", "color": "blonde"}}}
        check("create Demo", save_character_profile("Demo", human, create_new=True), True)
        images = get_character_images_dir("Demo")
        images.mkdir(parents=True, exist_ok=True)
        for i in range(1, 6):
            (images / f"Demo_{i}.png").write_bytes(sc.solid_png((50, 60, 69 + i), 7 + i))
        refs = get_character_dir("Demo") / "model_refs"
        mdir = get_character_dir("Demo") / "model3d"

        def base(n, dy):
            """Body ``n``: another profile image, its views moved ``dy`` px down."""
            stored = get_character_profile("Demo")
            stored["profile_image"] = f"Demo_{n}.png"
            save_character_profile("Demo", stored)
            bsig = base_body.base_signature("Demo")
            refs.mkdir(parents=True, exist_ok=True)
            for v in base_body.BASE_VIEWS:
                stem = f"tpose_{bsig}" if v == "front" else f"tpose_{v}_{bsig}"
                (refs / f"{stem}.png").write_bytes(sc.png(moved(sc.BASE, dy)))
                (refs / f"{stem}.json").write_text(json.dumps({"base_signature": bsig}))
            unrigged, rigged = sc.base_bodies(hips=True)
            (mdir / "unrigged").mkdir(parents=True, exist_ok=True)
            (mdir / "unrigged" / f"{bsig}.glb").write_bytes(unrigged)
            (mdir / f"{bsig}.glb").write_bytes(rigged)
            (mdir / f"{bsig}.json").write_text(json.dumps({
                "base": True, "rig": "mixamo", "signature": bsig, "format": "glb", "source": "generated"}))
            state["dy"] = dy
            return bsig

        def piece(iid, mode, slots):
            inventory.add_item(name=iid.title(), category="outfit_piece", owner="Demo", item_id=iid,
                               prompt_fragment=sc.FRAGMENT,
                               outfit_piece={"slots": slots, "outfit_types": ["casual"], "mesh_mode": mode})
            inventory.add_to_inventory("Demo", iid)

        def wear(iid):
            check(f"{iid} worn", inventory.equip_piece("Demo", iid, source="smoke").get("status"), "ok")

        def run_piece(iid):
            before = len(RENDERS), len(MESHES)
            res = garments.run_garment("Demo", iid)
            if not res.get("ok"):
                print("   ", {k: res.get(k) for k in ("step", "error")})
            return bool(res.get("ok")), len(RENDERS) - before[0], len(MESHES) - before[1]

        def estimate(iid):
            est = garments.run_estimate("Demo", iid)
            return est["refit"], est["hub_jobs"]

        def fit(iid):
            return gs.read_record(gs.garment_path("Demo", iid, gs.garment_fsig("Demo", iid),
                                                  "fit").with_suffix(".json"))

        def rename(iid, name, **piece_fields):
            op = {**(inventory.get_item(iid).get("outfit_piece") or {}), **piece_fields}
            inventory.update_item(iid, {"name": name, "outfit_piece": op})

        b1 = base(1, 0)
        piece("dress", "own_mesh", ["top", "bottom"])
        piece("slip", "shell", ["underwear_top", "underwear_bottom"])

        print("[1] the own-mesh dress on B1")
        wear("dress")
        f1 = gs.garment_fsig("Demo", "dress")
        check("ok, 4 renders, 1 mesh", run_piece("dress"), (True, 4, 1))

        print("[2] renamed")
        rename("dress", "Evening Robe", covers=["feet"])
        check("another fsig", gs.garment_fsig("Demo", "dress") != f1, True)
        sha = base_body.current_base("Demo")[1]
        served = gs.accepted_fit("Demo", "dress", base_model_sha=sha)
        check("the old fit is served", served[0].name if served else None, f"dress_{f1}.glb")
        check("estimate: refit, 0 jobs", estimate("dress"), (True, 0))
        check("ok, 0 renders, 0 meshes", run_piece("dress"), (True, 0, 0))
        check("accepted from F1", (fit("dress").get("accepted"), (fit("dress").get("source") or {}).get("fsig")),
              (True, f1))
        rename("dress", "Gown")
        check("renamed again: 0 / 0", run_piece("dress"), (True, 0, 0))

        print("[3] another description")
        inventory.update_item("dress", {"prompt_fragment": sc.FRAGMENT2})
        est = estimate("dress")
        check("no refit, jobs", (est[0], est[1] > 0), (False, True))

        print("[4] the shell piece on B1")
        wear("slip")
        stored = get_character_profile("Demo")
        stored["garment_fit_settings"] = {"slip": {"shell_sides": True}}
        save_character_profile("Demo", stored)
        check("ok, 12 renders, 0 meshes", run_piece("slip"), (True, 12, 0))
        s1 = gs.garment_fsig("Demo", "slip")
        images_dir = gs.garment_path("Demo", "slip", s1, "image", step="worn", view="front").parent

        def kept(fsig):
            return sorted(p.name.split(f"{fsig}_")[1] for p in images_dir.glob(f"slip_{fsig}_*.png")
                          if "_base_" in p.name or "_frame_" in p.name)

        ALL = ["base_back.png", "base_front.png", "frame_back.png", "frame_front.png", "frame_left.png",
               "frame_right.png"]
        check("base views and frames kept", kept(s1), ALL)

        def feet(views):
            return {v: int(np.nonzero(np.asarray(views[v]["body_mask"]).any(1))[0].max()) for v in ("front", "back", "left", "right")}

        on_b1 = feet(SHELL_VIEWS[-1])

        print("[5] the shell piece on B2")
        base(2, 20)
        check("estimate: refit, 0 jobs", estimate("slip"), (True, 0))
        check("ok, 0 renders, 0 meshes", run_piece("slip"), (True, 0, 0))
        check("accepted, refitted", (fit("slip").get("accepted"), fit("slip").get("refitted")), (True, True))
        check("read in B1's frames", feet(SHELL_VIEWS[-1]), on_b1)
        check("nothing left to do", estimate("slip"), (False, 0))

        print("[6] a group stored before the change")
        b3 = base(3, 0)
        for path in sorted((images_dir.parent).rglob("slip_*")):
            if path.is_file():
                path.unlink()
        check("ok, 12 renders, 0 meshes", run_piece("slip"), (True, 12, 0))
        s3 = gs.garment_fsig("Demo", "slip")

        def as_before():
            for p in images_dir.glob(f"slip_{s3}_*"):
                if "_base_" in p.name or "_frame_" in p.name:
                    p.unlink()

        as_before()
        check("nothing is due", estimate("slip"), (False, 0))
        garment_source.backfill("Demo")
        check("the sweep keeps them", kept(s3), ALL)
        base(4, 40)
        check("ok, 0 renders, 0 meshes", run_piece("slip"), (True, 0, 0))

        print("[7] the variants were replaced since")
        as_before()
        for view in ("front", "back", "left", "right"):
            path = shell_base_views.path_of("Demo", view, b3, "bald" if view in ("front", "back") else "bald+arms_up")
            path.write_bytes(sc.png(moved(sc.BASE, 60)))
        garment_source.backfill("Demo")
        check("no frame", kept(s3), ["base_back.png", "base_front.png"])
        base(5, 80)
        for path in images_dir.parent.rglob("slip_*"):
            if path.is_file() and s3 not in path.name:
                path.unlink()
        est = estimate("slip")
        check("no refit, jobs", (est[0], est[1] > 0), (False, True))
        assert b1
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'all checks passed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
