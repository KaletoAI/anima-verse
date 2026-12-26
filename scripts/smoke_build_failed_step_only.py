#!/usr/bin/env python3
"""A failed Build step is remembered, and only the step that failed is repeated (review 2026-12-25, body-build
findings 2.1, 2.3 and 2.4: ``base_body.rig_due`` / ``rig_again`` / ``shape_failure``, the plan's reason ``rig``),
and a body shape nobody wants any more stops at once and keeps what it paid for (clothing-build finding 1).

Usage:
    ./.venv/bin/python scripts/smoke_build_failed_step_only.py

Throwaway storage + instance, a copy of the ``human`` package, network blocked, a fake image / mesh / rig service that
only counts. No server, hub, LLM or GPU. Real are the plan, the Build run, ``prepare_shape`` and the staged
mesh -> rig chain; the runners of ``views``, ``fits`` and ``assemble`` (no hub jobs) answer "".

Fixture: ``Demo`` (``human-roleplay``) with a profile image; the in-body piece ``coat`` makes the figure need a meshed
shape. Skin step and side views of the shape are off, the face step (F, one hub job) runs in [14] only. Every ordered
mesh has other bytes.

Expected orders, derived by hand (I = image job, M = mesh job, R = rig job; p = plain body, s = shape):
  plain body from nothing: 4 views, mesh, rig                      = 4 I + Mp + Rp
  shape from nothing: dressed picture, front, back, mesh, rig      = 3 I + Ms + Rs
  [1] plain rig fails, coat worn, automatic: 4 I + Mp + Rp, and no shape on a body without a rig. Afterwards the plan's
      reason is "rig", its step list [("rig", 1)], and the pending changes name the body. (Old code: no reason — current.)
  [2] next automatic Build, the rig fails again: Rp only, no shape. The same mesh was refused twice: remembered.
  [3] next automatic Build: nothing.
  [4] manual Build, rig works: the refused mesh is not rigged a third time: Mp + Rp, then the shape 3 I + Ms + Rs.
  [5] plain rig fails once, then works: Mp + Rp (forced by a deleted model, the views stay), then Rp and only then the
      shape. The shape is still stored for the unchanged views, so Rp alone.
  [6] shape mesh fails (stored shape deleted, views stay): automatic Ms; second automatic: nothing, the step is listed
      with "failed"; a manual Build orders Ms again (fails again); a changed dressed picture makes the automatic Build
      order again: Ms; after dismiss_failure as well: Ms.
  [7] load and a cancel are no failure: the automatic Build after each orders Ms again.
  [8] shape rig fails: Ms + Rs; the next automatic Build orders Rs alone (fails); the next nothing; a manual Build
      Ms + Rs (fails); the next automatic Build, rig works: Rs alone, and the shape is stored with its parent record.
  [9] a shape view changed after a failed rig: not the rig alone — the mesh is not of the current views: Ms + Rs.
  [10] a cancelled dressed picture (from nothing): 1 I, nothing remembered.
  [11] a base whose rig failed AND which is outdated is no base either, whatever the plan's reason; an automatic Build
      finishes it and never orders a shape on it. Rig failed, then the back view changes: reason "model", Mp + Rp (the
      mesh is not of the current views; fails again), no shape. Then the front's prompts are older: reason
      "older_prompts", 4 I + Mp + Rp (fails), no shape. World Dev calls the base absent each time, and the pending
      change says BASE_UNRIGGED. The rigger then calls the mesh not applicable: Rp, remembered, next automatic: nothing. A plan
      that cannot be read after a failure leaves the rigger's own error as the step's error (a manual Build: a new mesh, refused once). So the last
      Build, rig works, owes that mesh its rig alone: Rp, then the shape 3 I + Ms + Rs.
  [12] the coat comes off while the dressed picture renders (from nothing): 1 I. Worn again and taken off while the front
      renders: 1 I, no back view, no mesh; the front names its shape. Worn again: the back, Ms + Rs. Nothing is remembered as
      failed on the way.
  [13] the coat comes off while the mesh job runs: Ms, no rig. Worn again: Rs alone, 0 mesh jobs.
  [14] the same with the face step on: Ms, no face. Worn again: the plan says "face + rig" = 2 jobs, ordered are F + Rs on
      the SAME mesh, 0 mesh jobs, and the shape carries its corrected face. Stopped again before the face: 0 orders of a
      mesh all the same. With a view changed after the stop the mesh is not of the current views: Ms + F + Rs.
      The coat comes off while the FACE job runs: Ms + F, no rig. Worn again: the paid correction stays, so Rs alone, and
      the shape carries its corrected face. The face job is cancelled: Ms + F; the next Build: F + Rs, no mesh.
  [16] the face job of the PLAIN body (bald: its fresh mesh is stripped of invented hair once) is cancelled: Mp + F, one
      strip. The next automatic Build says "face + rig" = 2 jobs and orders F + Rp on the stored mesh: no mesh job, no
      second strip, the strip's record kept. The rig fails after a landed face: Rp alone.
  [17] the plain body is outdated, the shape is stored and current (its views are made from the dressed picture, its
      key names the base signature, which stays). The front's text: every view is an edit of the front, 4I + Mp + F +
      Rp = 7 jobs in the plan and ordered, none for the shape. The back's text alone: I + Mp + F + Rp = 4.
  [18] a sidecar without "view_fingerprint" is judged as before and gets it at the next start.
  [19] a refresh of a WORKING base whose rig fails keeps the rigged body: the back's text changed and the back looks
      different, manual Build: I + Mp + F + Rp (fails). Served: the same bytes, its own source, "ready" with the error
      beside it; the assembly of the same Build still runs. The new mesh waits below unrigged/pending. The plan says
      "rig" (Build), nothing (improvement), World Dev has its base. Next automatic: Rp (fails), then nothing. The
      mesh was refused twice, the served body is of the older back: a manual Build orders Mp + F + Rp, and that one is
      served, nothing waits. Again with a rig that fails once: the automatic Build orders Rp alone, and the waiting
      mesh with its corrected face is what is served. The face job cancelled: Mp + F, then F + Rp.
  [15] old code, pinned to d2ceaea6e: ``base_refresh_plan`` never reads ``rig_error``; no rig-only run, no shape memo.
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

OLD_COMMIT = "d2ceaea6e"
FAILS = []
ORDERS = []
FAIL = {"image": None, "face": None, "mesh": None, "rig": None}
SERIAL = [0]
HOOKS = {}   # name of an order -> what happens in the world while that job runs (once)


def during(order):
    HOOKS.pop(order, lambda: None)()


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:400] + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def block_network():
    def refuse(*_a, **_kw):
        raise OSError("network blocked in smoke")
    socket.socket.connect = refuse


def glb(rig=False) -> bytes:
    """A fixture GLB no other call returns: a serial number in the asset block."""
    import struct
    from smoke_outfit_body_mesh import fixture_glb
    raw = fixture_glb(rig)
    size = struct.unpack("<I", raw[12:16])[0]
    doc = json.loads(raw[20:20 + size])
    SERIAL[0] += 1
    doc["asset"]["extras"] = {"serial": SERIAL[0]}
    head = json.dumps(doc).encode()
    head += b" " * (-len(head) % 4)
    body = struct.pack("<II", len(head), 0x4e4f534a) + head + raw[20 + size:]
    return b"glTF" + struct.pack("<II", 2, len(body) + 12) + body


class FakeService:
    def _run(self, kind, stem, output_path, rig=False):
        ORDERS.append((kind, stem))
        during(kind)
        outcome = FAIL[kind]
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome:
            return {"ok": False, "error": outcome}
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(glb(rig))
        return {"ok": True, "path": output_path, "backend": f"fake-{kind}"}

    def generate_mesh(self, *, output_path, **kw):
        return self._run("mesh", Path(output_path).stem, output_path)

    def generate_rig(self, *, mesh_path, output_path, rig, **kw):
        result = self._run("rig", Path(mesh_path).stem, output_path, rig=True)
        return {**result, "rig": rig} if result.get("ok") else result


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="failed-step-only-") as tmp:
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
        config.load(paths.get_config_path(), instance_path=root / "instance" / "config.json")
        from app.core import db
        db.init_schema()
        shutil.copytree(ROOT / "plugins" / "human", root / "plugins" / "human")
        from app.plugins.loader import discover_packages
        discover_packages(root / "plugins", force=True)

        from app.core import (base_body, base_body_gates, base_skin, collision, expression_regen, extension_rig,
                              figure, figure_build, glb_delivery, model3d, model_refs, sync_topics, view_composite)
        from app.imagegen import service
        from app.imagegen.base import BackendBusyError, GenerationCancelled
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)
        from _figure_build_fixtures import record_requests
        from smoke_outfit_body_mesh import colour_of, png

        # --- stubs ---
        name = "Demo"
        salt = [""]

        def render(character_name, *, output_stem, **kw):
            from PIL import Image
            stem = Path(output_stem).name
            ORDERS.append(("image", stem))
            during("image")
            if FAIL["image"] is not None:
                raise FAIL["image"]
            target = Path(str(output_stem) + ".png")
            target.parent.mkdir(parents=True, exist_ok=True)
            image = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
            image.paste(colour_of(stem + salt[0]) + (255,), (2, 2, 6, 6))
            image.save(target)
            target.with_suffix(".json").write_text(json.dumps(
                {"prompt": kw.get("bare_prompt") or "", "created_at": f"2026-12-25T{len(ORDERS) // 60:02d}:{len(ORDERS) % 60:02d}:00+00:00",
                 **(kw.get("sidecar_extra") or {})}))
            return target

        def compose(base_view, draft, target, **kw):
            Path(target).write_bytes(Path(draft).read_bytes())
            return {"version": view_composite.VERSION, "rule": kw.get("rule", "outfit"), "ok": True, "reasons": [],
                    "iou": 0.99, "coverage": {"score": 0.9}}

        expression_regen.render_character_image = render
        view_composite.compose = compose
        base_body_gates.hand_pose_gate = lambda path, *a, **k: {"ok": True, "score": 1.0, "limit": 0.5}
        base_skin.enabled = lambda: False
        base_skin.applies = lambda *a, **k: False
        charmod.run_rembg = lambda data, *a, **k: data
        service.get_image_service = lambda: FakeService()
        for hook in ("_auto_retexture", "_auto_normalize", "_attach_measurement"):
            setattr(model3d, hook, lambda *a, **k: None)
        model3d._run_hair_strip = lambda c, sig, blob, *a, **k: (blob, {"status": "skipped"})
        model3d._extension_rig_once = lambda *a, **k: {"ok": True, "noop": True}
        model3d._auto_lod_enabled = lambda: False
        collision.refresh = lambda *a, **k: False
        extension_rig.rig_groups_for = lambda *a, **k: []
        extension_rig.resolved_extension_groups = lambda *a, **k: []
        extension_rig.extension_bone_names = lambda *a, **k: {}
        glb_delivery.delivery_path = lambda path, **kw: path
        sync_topics.changed_at = lambda *a, **k: None
        model_refs.trigger_now = lambda *a, **k: None
        model_refs.schedule_outfit_render = lambda *a, **k: None
        record_requests()
        for step in ("views", "fits", "assemble"):
            if step in figure_build._RUNNERS:
                figure_build._RUNNERS[step] = lambda *a, **k: ""
        config._CONFIG.setdefault("base_body", {})["dressed_side_views"] = False

        # --- fixture ---
        check("create Demo", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)
        images = get_character_images_dir(name)
        images.mkdir(parents=True, exist_ok=True)
        (images / "Demo_1.png").write_bytes(png((50, 60, 70)))
        inventory.add_item(name="Wool Coat", category="outfit_piece", item_id="coat", prompt_fragment="wool coat",
                           outfit_piece={"slots": ["outer"], "outfit_types": ["casual"], "mesh_mode": "in_body"})
        inventory.add_to_inventory(name, "coat")
        profile = get_character_profile(name)
        profile["profile_image"] = "Demo_1.png"
        profile["equipped_pieces"] = {"outer": "coat"}
        check("profile", save_character_profile(name, profile), True)
        mdir = get_character_dir(name) / "model3d"

        def ids():
            wanted = figure.wanted_figure(name)
            return wanted.bsig, wanted.shape

        def build(automatic=True):
            """One Build; its orders as short words: I, Mp, Rp, Ms, Rs."""
            figure.invalidate()
            start = len(ORDERS)
            figure_build._run_planned(name, "outfit_change" if automatic else "manual",
                                      get_character_profile(name), automatic=automatic)
            base, _shape = ids()
            out = []
            for kind, stem in ORDERS[start:]:
                out.append({"image": "I", "face": "F"}.get(kind)
                           or {"mesh": "M", "rig": "R"}[kind] + ("p" if stem == base else "s"))
            return out

        def drop_model(sig):
            for path in mdir.rglob(f"{sig}.*"):
                path.unlink()
            figure.invalidate()

        PLAIN, SHAPE = ["I"] * 4 + ["Mp", "Rp"], ["I"] * 3 + ["Ms", "Rs"]

        print("[1] the plain rig fails")
        FAIL["rig"] = "rigger refused"
        check("[1] 4 views, mesh, rig — no shape", build(), PLAIN)
        plan = base_body.base_refresh_plan(name, missing=True)
        check("[1] the plan says rig, never current", (plan.get("reason"), plan.get("model")), ("rig", True))
        check("[1] one rig job", base_body.base_rebuild_steps(name, plan), [("rig", 1)])
        check("[1] the body is a pending change",
              [c.get("note") for c in figure.pending_changes(name) if c["key"] == figure.BODY_KEY],
              [figure.BASE_UNRIGGED])

        print("[2] the repeated rig fails too")
        check("[2] exactly one rig job, no shape", build(), ["Rp"])
        print("[3] remembered")
        check("[3] automatic: nothing", build(), [])
        print("[4] manual")
        FAIL["rig"] = None
        check("[4] a new mesh and rig, then the shape", build(automatic=False), ["Mp", "Rp"] + SHAPE)
        check("[4] nothing left to order", build(), [])

        print("[5] the plain rig fails once")
        bsig, shape = ids()
        drop_model(bsig)
        FAIL["rig"] = "rigger refused"
        check("[5] mesh and rig", build(), ["Mp", "Rp"])
        FAIL["rig"] = None
        check("[5] the rig alone", build(), ["Rp"])
        check("[5] the base is current", base_body.base_refresh_plan(name, missing=True).get("reason") or "", "")

        print("[6] the shape's mesh fails")
        drop_model(shape)
        FAIL["mesh"] = "mesher refused"
        check("[6] one mesh job", build(), ["Ms"])
        check("[6] automatic again: nothing", build(), [])
        listed = [s for s in figure_build.plan(name) if s.name == "shape"]
        check("[6] listed as failed", [(bool(s.failed), s.label.endswith(figure_build.FAILED_SUFFIX))
                                       for s in listed], [(True, True)])
        check("[6] manual orders again", build(automatic=False), ["Ms"])
        check("[6] remembered again", build(), [])
        picture = base_body.dressed_reference(name, shape)
        picture.write_bytes(png((1, 2, 3)))
        check("[6] a changed input orders again", "Ms" in build(), True)
        check("[6] remembered for the new input", build(), [])
        check("[6] dismissed", figure_build.dismiss_failure(name, "shape"), True)
        check("[6] orders again after the dismiss", build(), ["Ms"])

        print("[7] load and a cancel are no failure")
        figure_build.dismiss_failure(name, "shape")
        for label, error in (("load", BackendBusyError("queue full")), ("cancel", GenerationCancelled("cancelled"))):
            FAIL["mesh"] = error
            build()
            check(f"[7] {label}: not remembered", base_body.shape_failure(name, shape, bsig), None)
            check(f"[7] {label}: ordered again", build()[:1], ["Ms"])
        FAIL["mesh"] = None

        print("[8] the shape's rig fails")
        drop_model(shape)
        FAIL["rig"] = "rigger refused"
        check("[8] mesh and rig", build(), ["Ms", "Rs"])
        check("[8] the rig alone", build(), ["Rs"])
        check("[8] remembered", build(), [])
        check("[8] manual: a new mesh", build(automatic=False), ["Ms", "Rs"])
        FAIL["rig"] = None
        check("[8] the rig alone, and it lands", build(), ["Rs"])
        record = json.loads((mdir / f"{shape}.json").read_text())
        check("[8] stored, rigged, with its parent record",
              (record.get("rig"), record.get("rig_error"), (record.get("outfit_body") or {}).get("shape_key"),
               figure._shape_stored(name, shape, bsig)), ("mixamo", None, shape, True))
        check("[8] nothing left", build(), [])

        print("[9] another view after a failed rig")
        drop_model(shape)
        FAIL["rig"] = "rigger refused"
        build()
        check("[9] the rig is due", base_body.shape_rig_due(name, shape, bsig), True)
        back = model_refs.find_ref_image(name, "tpose_back", shape)
        from PIL import Image
        with Image.open(back) as opened:
            changed = opened.convert("RGBA")
        changed.putpixel((3, 3), (9, 9, 9, 255))
        changed.save(back)
        check("[9] not the rig alone", base_body.shape_rig_due(name, shape, bsig), False)
        FAIL["rig"] = None
        check("[9] a new mesh and rig", build()[-2:], ["Ms", "Rs"])

        print("[10] a cancelled dressed picture")
        drop_model(shape)
        for path in model_refs.get_model_refs_dir(name).rglob(f"*{shape}*"):
            if path.is_file():
                path.unlink()
        FAIL["image"] = GenerationCancelled("cancelled")
        check("[10] one image job", build(), ["I"])
        check("[10] not remembered", base_body.shape_failure(name, shape, bsig), None)
        FAIL["image"] = None

        print("[11] a failed rig on an outdated base")
        from app.core import world_dev_media
        from app.imagegen.base import BackendNotApplicableError

        def no_base(label, reason):
            plan = base_body.base_refresh_plan(name, missing=True)
            check(f"[11] {label}: reason, no usable base", (plan["reason"], plan.get("unrigged")), (reason, True))
            check(f"[11] {label}: World Dev sees no base",
                  world_dev_media._base_body_present(name, get_character_profile(name)), False)
            check(f"[11] {label}: the pending change",
                  [c.get("note") for c in figure.pending_changes(name) if c["key"] == figure.BODY_KEY],
                  [figure.BASE_UNRIGGED])

        drop_model(bsig)
        FAIL["rig"] = "rigger refused"
        check("[11] mesh and rig", build(), ["Mp", "Rp"])
        base_back = model_refs.find_ref_image(name, "tpose_back", bsig)
        with Image.open(base_back) as opened:
            changed = opened.convert("RGBA")
        changed.putpixel((3, 3), (5, 5, 5, 255))
        changed.save(base_back)
        figure.invalidate()
        no_base("another back view", "model")
        check("[11] another back view: no shape", build(), ["Mp", "Rp"])
        base_front = model_refs.find_ref_image(name, "tpose", bsig).with_suffix(".json")
        base_front.write_text(json.dumps({**json.loads(base_front.read_text()), "prompt_fingerprint": "older",
                                          "view_fingerprint": "older"}))
        figure.invalidate()
        no_base("older prompts", "older_prompts")
        check("[11] older prompts: no shape", build(), PLAIN)
        FAIL["rig"] = BackendNotApplicableError(SimpleNamespace(name="fake-rig"), "mesh not applicable")
        check("[11] not applicable: one rig", build(), ["Rp"])
        check("[11] not applicable: remembered", build(), [])
        FAIL["rig"] = "rigger refused"
        real_plan, real_step = base_body.base_refresh_plan, figure_build._RUNNERS["plain_body"]

        def unreadable(*a, **k):
            raise OSError("plan unreadable")

        def step_then_unreadable(*a, **k):
            try:
                return real_step(*a, **k)
            finally:
                base_body.base_refresh_plan = unreadable

        figure_build._RUNNERS["plain_body"] = step_then_unreadable
        try:
            build(automatic=False)
        except OSError as e:
            check("[11] the Build survives an unreadable plan", str(e), "")
        finally:
            base_body.base_refresh_plan, figure_build._RUNNERS["plain_body"] = real_plan, real_step
        check("[11] the rigger's error is the step's error",
              ((figure_build._last.get(name) or {}).get("failed") or {}).get("plain_body", {}).get("error"),
              "rigger refused")
        FAIL["rig"] = None
        check("[11] the rig, then the shape", build(automatic=False), ["Rp"] + SHAPE)
        check("[11] usable", real_plan(name, missing=True).get("unrigged"), None)

        def wear(on):
            worn = get_character_profile(name)
            worn["equipped_pieces"] = {"outer": "coat"} if on else {}
            save_character_profile(name, worn)
            figure.invalidate()

        def off_during(order):
            HOOKS[order] = lambda: wear(False)
            orders = build()
            check(f"undressed during {order}", HOOKS, {})
            check("not remembered as failed", base_body.shape_failure(name, shape, bsig), None)
            check("the plain figure needs nothing", build(), [])
            wear(True)
            return orders

        def drop_views():
            for path in model_refs.get_model_refs_dir(name).rglob(f"*{shape}*"):
                if path.is_file():
                    path.unlink()

        print("[12] undressed while the views render")
        drop_views()
        check("[12] off during the dressed picture: nothing after it", off_during("image"), ["I"])
        check("[12] off during the front: no back view, no mesh", off_during("image"), ["I"])
        front = model_refs.find_ref_image(name, "tpose", shape)
        check("[12] the front stays and names its shape",
              (json.loads(front.with_suffix(".json").read_text()).get("outfit_body") or {}).get("shape_key"), shape)
        check("[12] worn again: the back, mesh, rig", build(), ["I", "Ms", "Rs"])

        print("[13] undressed while the mesh job runs")
        drop_model(shape)
        check("[13] the mesh only", off_during("mesh"), ["Ms"])
        check("[13] worn again: the rig alone", build(), ["Rs"])
        check("[13] stored", figure._shape_stored(name, shape, bsig), True)

        print("[14] the same with the face step before the rig")
        from app.core import face_retexture

        def face_stages(character_name, op):
            """The hub face job and its bake, reduced to one order and a corrected source."""
            sig = op.inputs["signature"]
            ORDERS.append(("face", sig))
            during("face")
            if FAIL["face"] is not None:
                raise FAIL["face"]
            face_from.append(hashlib.sha256(op.abs(f"inputs/unrigged/{sig}.glb").read_bytes()).hexdigest())
            meta = {"status": "applied"}
            op.path("source", f"{sig}.glb").write_bytes(glb())
            op.path("source", f"{sig}.json").write_text(json.dumps({"face_retexture": meta}))
            op.complete("bake", {"face_meta": meta})
            return {"ok": True, "mask": None,
                    "source": model3d._restore_frozen_source(op, model3d.get_model3d_dir(character_name), sig)}

        face_from = []
        model3d._face_source_stages = face_stages
        face_retexture.runnable = lambda *a, **k: {"ok": True, "problems": []}
        face_retexture.ensure_face_view = lambda *a, **k: None
        face_retexture.face_view_due = lambda *a, **k: False
        face_retexture.reference_info = lambda *a, **k: {"reference": "front", "problems": []}
        face_retexture.use_upscale = lambda *a, **k: False
        face_retexture.photo_controls_supported = lambda *a, **k: True
        face_retexture.flatten_photo = lambda raw, *a, **k: raw
        face_retexture.face_texture_preserved = lambda *a, **k: True
        model3d.set_model3d_options(name, {"face_before_rig": True})
        drop_model(shape)
        check("[14] the mesh only", off_during("mesh"), ["Ms"])
        kept = hashlib.sha256((mdir / "unrigged" / f"{shape}.glb").read_bytes()).hexdigest()
        figure.invalidate()
        check("[14] the plan: face and rig", [(s.label, s.jobs) for s in figure_build.plan(name) if s.name == "shape"],
              [("Body shape: face + rig", 2)])
        still = model3d.shape_still_wanted
        asked = []

        def before_face(character_name, signature):
            asked.append(signature)
            return len(asked) == 1 and still(character_name, signature)

        model3d.shape_still_wanted = before_face   # wanted at the start, no longer before the face
        check("[14] stopped again before the face: no order", build(), [])
        model3d.shape_still_wanted = still
        check("[14] worn again: face and rig, no mesh", build(), ["F", "Rs"])
        check("[14] on the kept mesh", face_from, [kept])
        record = json.loads((mdir / f"{shape}.json").read_text())
        check("[14] rigged, with its face and its parent record",
              (record.get("rig"), record.get("rig_error"), (record.get("face_retexture") or {}).get("status"),
               (record.get("outfit_body") or {}).get("shape_key"), figure._shape_stored(name, shape, bsig)),
              ("mixamo", None, "applied", shape, True))
        check("[14] the mesher is still named", record.get("mesh_backend"), "fake-mesh")
        check("[14] nothing left", build(), [])
        drop_model(shape)
        off_during("mesh")
        back = model_refs.find_ref_image(name, "tpose_back", shape)
        with Image.open(back) as opened:
            changed = opened.convert("RGBA")
        changed.putpixel((3, 3), (7, 7, 7, 255))
        changed.save(back)
        check("[14] another view after the stop: a new mesh", build(), ["Ms", "F", "Rs"])

        def face_status():
            stored = json.loads((mdir / f"{shape}.json").read_text())
            return stored.get("rig"), stored.get("rig_error"), (stored.get("face_retexture") or {}).get("status")

        drop_model(shape)
        check("[14] off during the face job: no rig", off_during("face"), ["Ms", "F"])
        check("[14] worn again: the rig alone", build(), ["Rs"])
        check("[14] with the correction paid before", face_status(), ("mixamo", None, "applied"))
        drop_model(shape)
        FAIL["face"] = GenerationCancelled("cancelled")
        check("[14] the face job is cancelled", build(), ["Ms", "F"])
        FAIL["face"] = None
        check("[14] next: face and rig, no mesh", build(), ["F", "Rs"])
        check("[14] corrected", face_status(), ("mixamo", None, "applied"))

        print("[16] the plain body's face job is cancelled")
        strips = []

        def strip(character_name, sig, blob, *a, **k):
            strips.append(sig)
            return blob, {"status": "skipped", "run": len(strips)}

        model3d._run_hair_strip = strip
        drop_model(bsig)
        FAIL["face"] = GenerationCancelled("cancelled")
        check("[16] mesh and face", build(), ["Mp", "F"])
        FAIL["face"] = None
        plan = base_body.base_refresh_plan(name, missing=True)
        check("[16] the plan: face and rig, no mesh",
              (plan["reason"], plan.get("face"), base_body.base_rebuild_steps(name, plan)),
              ("rig", True, [("face", 1), ("rig", 1)]))
        stored_mesh = hashlib.sha256((mdir / "unrigged" / f"{bsig}.glb").read_bytes()).hexdigest()
        check("[16] face and rig", build()[:2], ["F", "Rp"])
        check("[16] on the stored mesh, stripped once", (face_from[-1], strips), (stored_mesh, [bsig]))
        record = json.loads((mdir / f"{bsig}.json").read_text())
        check("[16] rigged, with its face and the first strip's record",
              (record.get("rig"), record.get("rig_error"), (record.get("face_retexture") or {}).get("status"),
               (record.get("hair_strip") or {}).get("run"), record.get("base")), ("mixamo", None, "applied", 1, True))
        drop_model(bsig)
        FAIL["rig"] = "rigger refused"
        check("[16] a refused rig after the face", build(), ["Mp", "F", "Rp"])
        FAIL["rig"] = None
        check("[16] the rig alone", build()[:1], ["Rp"])

        print("[17] an outdated plain body under a stored shape")
        check("[17] everything built", build(), [])
        front_json = model_refs.find_ref_image(name, "tpose", bsig).with_suffix(".json")
        back_json = model_refs.find_ref_image(name, "tpose_back", bsig).with_suffix(".json")

        def older(path):
            path.write_text(json.dumps({**json.loads(path.read_text()), "prompt_fingerprint": "older",
                                        "view_fingerprint": "older"}))
            figure.invalidate()

        def body_steps():
            return {s.name: s.jobs for s in figure_build.plan(name) if s.jobs}

        def outdated():
            return [c["note"] for c in figure.pending_changes(name) if c["key"] == figure.BODY_KEY]

        older(front_json)
        check("[17] the front's text: 4 views + mesh + face + rig, the shape is not counted", body_steps(),
              {"plain_body": 7})
        check("[17] shown", outdated(), [figure.BASE_OUTDATED])
        check("[17] and nothing more is ordered", build(automatic=False), ["I"] * 4 + ["Mp", "F", "Rp"])
        older(back_json)
        check("[17] the back's text alone: 1 view + mesh + face + rig", body_steps(), {"plain_body": 4})
        check("[17] the back is shown too", outdated(), [figure.BASE_OUTDATED])
        check("[17] ordered", build(automatic=False), ["I", "Mp", "F", "Rp"])

        back_text = base_body.BASE_VIEW_PROMPTS["back"]
        whole = base_body.prompt_fingerprint(name)
        base_body.BASE_VIEW_PROMPTS["back"] = back_text + ", heels together"
        figure.invalidate()
        check("[17] a reworded back view", (base_body.prompt_fingerprint(name) != whole, base_body.base_refresh_plan(name)["views"]),
              (True, ["back"]))
        base_body.BASE_VIEW_PROMPTS["back"] = back_text
        figure.invalidate()

        print("[18] a base stored before the views had their own record")
        for path in (front_json, back_json):
            path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "view_fingerprint"}))
        figure.invalidate()
        check("[18] current without it", base_body.base_refresh_plan(name)["views"], [])
        from app.core import figure_migration
        check("[18] stamped once", (figure_migration.stamp_base_pictures(name), figure_migration.stamp_base_pictures(name)),
              ([bsig], []))
        check("[18] with its own texts", json.loads(back_json.read_text())["view_fingerprint"],
              base_body.view_fingerprint(name, "back", json.loads(front_json.read_text())))

        print("[19] a refresh whose rig fails keeps the working base")

        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""

        served, source = mdir / f"{bsig}.glb", mdir / "unrigged" / f"{bsig}.glb"
        waiting = mdir / "unrigged" / "pending" / bsig

        def refresh_due(look):
            salt[0] = look
            older(back_json)

        def body_record():
            meta = json.loads(served.with_suffix(".json").read_text())
            return meta.get("rig"), meta.get("rig_error"), (meta.get("face_retexture") or {}).get("status")

        check("[19] everything built", build(), [])
        before = digest(served), digest(source)
        refresh_due("second")
        FAIL["rig"] = "rigger refused"
        check("[19] view, mesh, face, rig", build(automatic=False), ["I", "Mp", "F", "Rp"])
        check("[19] the rigged body and its source stay", (digest(served), digest(source)), before)
        check("[19] rigged, no error of its own", body_record(), ("mixamo", None, "applied"))
        check("[19] the assembly ran on it",
              "assemble" in ((figure_build._last.get(name) or {}).get("skipped") or []), False)
        info = base_body.base_model_info(name)
        check("[19] ready, the failure beside it", (info["status"], info.get("pending_error")), ("ready", "rigger refused"))
        plan = base_body.base_refresh_plan(name, missing=True)
        check("[19] the plan: the rig alone, the base usable",
              (plan["reason"], plan.get("unrigged"), base_body.base_rebuild_steps(name, plan)), ("rig", None, [("rig", 1)]))
        check("[19] nothing for the improvement", base_body.base_refresh_plan(name)["model"], False)
        check("[19] World Dev has its base", world_dev_media._base_body_present(name, get_character_profile(name)), True)
        check("[19] shown", outdated(), [figure.BASE_KEPT])
        check("[19] automatic: the rig alone", build(), ["Rp"])
        check("[19] remembered", build(), [])
        check("[19] still the old body", digest(served), before[0])
        FAIL["rig"] = None
        check("[19] manual: a new mesh", build(automatic=False), ["Mp", "F", "Rp"])
        check("[19] served, nothing waits", (digest(served) != before[0], (waiting / f"{bsig}.glb").exists(), outdated()),
              (True, False, []))
        refresh_due("third")
        FAIL["rig"] = "rigger refused"
        before = digest(served)
        build(automatic=False)
        FAIL["rig"] = None
        kept = digest(waiting / "unrigged" / f"{bsig}.glb")
        check("[19] a mesh waits", bool(kept), True)
        check("[19] the rig alone, and it lands", build(), ["Rp"])
        check("[19] the waiting mesh is served", (digest(served) != before, digest(source) == kept, body_record()),
              (True, True, ("mixamo", None, "applied")))
        check("[19] nothing waits, nothing left", ((waiting / f"{bsig}.glb").exists(), build()), (False, []))
        refresh_due("fourth")
        FAIL["face"] = GenerationCancelled("cancelled")
        before = digest(served)
        check("[19] the face job is cancelled", build(automatic=False), ["I", "Mp", "F"])
        FAIL["face"] = None
        check("[19] the old body stays", digest(served), before)
        check("[19] face and rig on the waiting mesh", build(), ["F", "Rp"])
        check("[19] served", (digest(served) != before, body_record()), (True, ("mixamo", None, "applied")))

        refresh_due("fifth")
        FAIL["rig"] = "rigger refused"
        build(automatic=False)
        waits = digest(waiting / "unrigged" / f"{bsig}.glb")
        front_png = front_json.with_suffix(".png")
        stored = front_png.read_bytes()
        front_png.write_bytes(stored + b"edited")
        figure.invalidate()
        check("[19] a mesh from older views waits", (bool(waits), base_body.pending_base(name, bsig)), (True, None))
        FAIL["rig"] = None
        before = digest(source)
        result = model3d.rerig_model(name, bsig)
        check("[19] a re-rig by hand takes the body in use, not that one",
              (result.get("ok"), digest(source), digest(source) != waits), (True, before, True))
        front_png.write_bytes(stored)
        figure.invalidate()

        print(f"[15] old code {OLD_COMMIT}")
        old = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:app/core/base_body.py"],
                             capture_output=True, text=True, check=True).stdout
        refresh = old.split("def base_refresh_plan(", 1)[1].split("\ndef ", 1)[0]
        check("[15] the plan never reads the rig, no rig-only run, no shape memo",
              ["rig_error" in refresh, "rerig_model" in old, "shape_failure" in old], [False, False, False])

    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
