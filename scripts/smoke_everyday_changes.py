#!/usr/bin/env python3
"""Everyday outfit changes and temporary NPCs spend no job nobody looks at (review 2026-12-25, body-build / clothing-build,
owner's decisions 1 and 2).

Usage:
    ./.venv/bin/python scripts/smoke_everyday_changes.py

Throwaway storage + instance, a copy of the ``human`` package, network blocked, the fake image / mesh / rig service of
``smoke_build_failed_step_only`` that only counts, and timers on a hand-driven clock (``advance``). No server, hub, LLM
or GPU. Real are the change funnel, the timer, the plan, the Build run, ``prepare_shape``, the staged mesh -> rig chain
and the outfit model of the NPC; for ``Demo`` the runners of ``views``, ``fits`` and ``assemble`` (no hub jobs) answer "".

Expected orders, derived by hand from the step graph (I = image job, M = mesh job, R = rig job; p = plain body, s = shape):
  plain body from nothing: 4 views, mesh, rig                      = 4 I + Mp + Rp
  shape from nothing: dressed picture, front, back, mesh, rig      = 3 I + Ms + Rs
``Demo`` wears a coat and shoes, both in the body: one shape. Without the shoes it is another shape.
  [1] built from nothing: 4 I + Mp + Rp + 3 I + Ms + Rs.
  [2] the shoes come off by themselves (compliance) and go on again 5 minutes later: 0 jobs, then and 20 minutes later.
  [3] they come off and stay off: 0 jobs after 599 s, the other shape after 600 s: 3 I + Ms + Rs. On again: that
      shape is stored, 0 jobs.
  [4] a change by hand (wardrobe) keeps the configured delay (default 60 s): 0 after 59 s, the Build after 60 s. An
      automatic change that follows a waiting manual one does not push it back to 10 minutes.
  [5] an automatic Build runs and the figure changes by itself under it (while its first image job runs): that Build
      stops after 1 I and keeps no follow-up — the 10 minutes of the change count: 0 jobs before, then the Build finds
      the figure worn again: the 2 views left, Ms + Rs.
  [5b] the shoes come off by themselves; within the 10 minutes a piece becomes ready, the base model changes and a
      piece's detail changes (``request`` with piece_ready, body_change, detail_change): each is answered False and
      orders 0 jobs, 0 up to 599 s; at 600 s the one Build: 3 I + Ms + Rs. With nothing waiting, piece_ready starts a
      Build again (True).
``Npc`` is a temporary NPC (outfit text, dressed) with a portrait.
  [6] dressed, from nothing: its shape alone, 3 I + Ms + Rs, never a plain-body job; its model is served as "exact";
      the plan is empty and no pending change names the plain body.
  [7] undressed: until the plain body stands the last dressed model is served and the figure is not ready; the Build
      orders the plain body, 4 I + Mp + Rp, then "base" is served and the figure is ready.
  [8] dressed again: 0 jobs, "exact". Another outfit text: 3 I + Ms + Rs.
  [9] an outdated plain body (older prompts) of a dressed NPC is no step of its Build; undressed it is.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from smoke_build_failed_step_only import FAILS, ORDERS, FakeService, HOOKS, block_network, check, during  # noqa: E402

NOW = [0.0]
TIMERS = []


class HandTimer(threading.Thread):
    """``threading.Timer`` on the hand-driven clock: ``advance`` starts it when it is due."""

    def __init__(self, interval, function, args=None, kwargs=None):
        super().__init__(daemon=True)
        self.due, self.call = NOW[0] + interval, (function, args or [], kwargs or {})

    def start(self):
        TIMERS.append(self)

    def cancel(self):
        if self in TIMERS:
            TIMERS.remove(self)

    def run(self):
        function, args, kwargs = self.call
        function(*args, **kwargs)

    def fire(self):
        TIMERS.remove(self)
        threading.Thread.start(self)
        self.join()


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="everyday-changes-") as tmp:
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
                              figure, figure_build, garment_assembly, glb_delivery, model3d, model_refs, npc_assets,
                              sync_topics, view_composite)
        from app.imagegen import service
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import get_character_images_dir, get_character_profile, save_character_profile
        from smoke_outfit_body_mesh import colour_of, png

        # --- stubs ---
        def render(character_name, *, output_stem, **kw):
            from PIL import Image
            stem = Path(output_stem).name
            ORDERS.append(("image", stem))
            during("image")
            target = Path(str(output_stem) + ".png")
            target.parent.mkdir(parents=True, exist_ok=True)
            image = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
            image.paste(colour_of(stem) + (255,), (2, 2, 6, 6))
            image.save(target)
            target.with_suffix(".json").write_text(json.dumps(
                {"prompt": kw.get("bare_prompt") or "", "created_at": f"2026-12-25T00:{len(ORDERS):02d}:00+00:00",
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
        garment_assembly.assemble = lambda *a, **k: {"ok": True}
        garment_assembly.schedule = lambda *a, **k: None
        sync_topics.changed_at = lambda *a, **k: None
        model_refs.trigger_now = lambda *a, **k: None
        submitted = []
        npc_assets.submit_assets_job = lambda name, *a, **k: submitted.append(name) or "job"
        real_runners = dict(figure_build._RUNNERS)

        def quiet_runner(step):
            return lambda name, *a, **k: "" if name == "Demo" else real_runners[step](name, *a, **k)

        for step in ("views", "fits", "assemble"):
            if step in figure_build._RUNNERS:
                figure_build._RUNNERS[step] = quiet_runner(step)
        config._CONFIG.setdefault("base_body", {})["dressed_side_views"] = False
        threading.Timer = HandTimer

        def settle():
            for _ in range(3000):
                if not any(figure_build.running(n) for n in ("Demo", "Npc")):
                    return
                time.sleep(0.02)
            check("the Builds end", "still running", "done")

        def advance(seconds):
            """Move the clock; every timer that comes due fires, its Build runs to the end. The orders made meanwhile."""
            start, until = len(ORDERS), NOW[0] + seconds
            while True:
                due = sorted((t for t in TIMERS if t.due <= until), key=lambda t: t.due)
                if not due:
                    break
                NOW[0] = due[0].due
                due[0].fire()
                settle()
            NOW[0] = until
            return words(start)

        def words(start):
            out = []
            for kind, stem in ORDERS[start:]:
                out.append("I" if kind == "image" else {"mesh": "M", "rig": "R"}[kind]
                           + ("p" if base_body.is_base_signature(stem) else "s"))
            return out

        PLAIN, SHAPE = ["I"] * 4 + ["Mp", "Rp"], ["I"] * 3 + ["Ms", "Rs"]

        # --- fixture ---
        name = "Demo"
        check("create Demo", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)

        def portrait(who):
            images = get_character_images_dir(who)
            images.mkdir(parents=True, exist_ok=True)
            (images / "p_1.png").write_bytes(png((50, 60, 70)))
            profile = get_character_profile(who)
            profile["profile_image"] = "p_1.png"
            save_character_profile(who, profile)

        portrait(name)
        for item, slot in (("coat", "outer"), ("shoes", "feet")):
            inventory.add_item(name=f"Plain {item}", category="outfit_piece", item_id=item, prompt_fragment=f"plain {item}",
                               outfit_piece={"slots": [slot], "outfit_types": ["casual"], "mesh_mode": "in_body"})
            inventory.add_to_inventory(name, item)
        check("auto Build on", figure_build.set_auto_build(name, True), True)

        def on(source):
            check("shoes on", inventory.equip_piece(name, "shoes", source=source).get("status"), "ok")

        def off(source):
            check("shoes off", inventory.unequip_piece(name, slot="feet", source=source).get("status"), "ok")

        print("[1] from nothing")
        inventory.equip_piece(name, "coat", source="wardrobe_ui")
        on("wardrobe_ui")
        check("[1] plain body and shape", advance(60), PLAIN + SHAPE)
        check("[1] nothing left", [s.name for s in figure_build.plan(name) if s.jobs], [])

        print("[2] off and on again within 10 minutes")
        off("compliance")
        check("[2] 5 minutes", advance(300), [])
        on("compliance")
        check("[2] on again: nothing, 20 minutes on", advance(1200), [])

        print("[3] off for good")
        off("skill")
        check("[3] 599 s: nothing", advance(599), [])
        check("[3] 600 s: the other shape", advance(1), SHAPE)
        on("skill")
        check("[3] on again: stored", advance(1200), [])

        print("[4] by hand")
        inventory.add_item(name="Red scarf", category="outfit_piece", item_id="scarf", prompt_fragment="red scarf",
                           outfit_piece={"slots": ["neck"], "outfit_types": ["casual"], "mesh_mode": "in_body"})
        inventory.add_to_inventory(name, "scarf")
        check("[4] scarf on", inventory.equip_piece(name, "scarf", source="wardrobe_ui").get("status"), "ok")
        check("[4] 59 s: nothing", advance(59), [])
        check("[4] 60 s: the Build", advance(1), SHAPE)
        check("[4] scarf off", inventory.unequip_piece(name, slot="neck", source="avatar").get("status"), "ok")
        off("wardrobe_ui")
        check("[4] back on a stored shape", advance(60), [])
        check("[4] a scarf by hand", inventory.equip_piece(name, "scarf", source="wardrobe_ui").get("status"), "ok")
        on("compliance")
        off("compliance")
        check("[4] an automatic change does not push a manual one back", advance(60), SHAPE)

        print("[5] the figure changes by itself under an automatic Build")
        on("wardrobe_ui")
        inventory.unequip_piece(name, slot="neck", source="wardrobe_ui")
        check("[5] a stored shape", advance(60), [])
        inventory.add_item(name="Blue hat", category="outfit_piece", item_id="hat", prompt_fragment="blue hat",
                           outfit_piece={"slots": ["head"], "outfit_types": ["casual"], "mesh_mode": "in_body"})
        inventory.add_to_inventory(name, "hat")
        inventory.equip_piece(name, "hat", source="wardrobe_ui")
        HOOKS["image"] = lambda: off("compliance")
        check("[5] stopped after one image, no follow-up", advance(60), ["I"])
        check("[5] 5 minutes: nothing", advance(300), [])
        on("compliance")
        check("[5] 599 s: nothing", advance(599), [])
        check("[5] then the rest of the shape", advance(1), ["I", "I", "Ms", "Rs"])

        print("[5b] follow-ups wait with the automatic change")
        off("compliance")
        start = len(ORDERS)
        check("[5b] nothing starts", [figure_build.request(name, t) for t in ("piece_ready", "body_change",
                                                                             "detail_change")], [False] * 3)
        settle()
        check("[5b] no job", words(start), [])
        check("[5b] 599 s: nothing", advance(599), [])
        check("[5b] 600 s: the one Build", advance(1), SHAPE)
        check("[5b] nothing waits: piece_ready asks again", figure_build.request(name, "piece_ready"), True)
        settle()

        # --- the temporary NPC ---
        npc = "Npc"
        text = "a grey wool coat over a linen shirt, dark trousers"
        check("create Npc", save_character_profile(
            npc, {"template": "npc-temporary", "gender": "male", "age": 40, "height": 180, "temporary": True,
                  "outfit_description": text, "outfit_worn": True, "hair_appearance": "short grey hair"},
            create_new=True), True)
        portrait(npc)

        def build():
            figure.invalidate()
            start = len(ORDERS)
            figure_build.start(npc, reason="npc_assets", automatic=False)
            settle()
            failed = figure_build.state(npc).get("failed")
            check("the Build has no failure", failed, {})
            figure.invalidate()
            return words(start)

        def wear(**fields):
            profile = get_character_profile(npc)
            profile.update(fields)
            check("profile saved", save_character_profile(npc, profile), True)
            figure.invalidate()

        def served():
            return model3d.find_model3d_serving(npc)[1], npc_assets._figure_model_ready(npc)

        def body_rows():
            return [c.get("note") for c in figure.pending_changes(npc) if c["key"] == figure.BODY_KEY]

        print("[6] a dressed NPC")
        check("[6] its shape alone", build(), SHAPE)
        check("[6] served exact, ready", served(), ("exact", True))
        check("[6] nothing left, no word of the plain body",
              ([s.name for s in figure_build.plan(npc)], body_rows()), ([], []))

        print("[7] undressed")
        submitted.clear()
        wear(outfit_worn=False)
        check("[7] the finishing job is asked", submitted, [npc])
        check("[7] the last dressed model meanwhile, not ready", served(), ("previous_dressed", False))
        check("[7] the plain body is named", body_rows(), [figure.BASE_MISSING])
        check("[7] the plain body", build(), PLAIN)
        check("[7] ready", served()[1], True)

        print("[8] dressed again")
        wear(outfit_worn=True)
        check("[8] no job", build(), [])
        check("[8] exact", served(), ("exact", True))
        wear(outfit_description="a red summer dress")
        check("[8] another text: the shape alone", build(), SHAPE)

        print("[9] an outdated plain body")
        bsig = figure.wanted_figure(npc).bsig
        front = model_refs.find_ref_image(npc, "tpose", bsig).with_suffix(".json")
        front.write_text(json.dumps({**json.loads(front.read_text()), "prompt_fingerprint": "older",
                                     "view_fingerprint": "older"}))
        figure.invalidate()
        check("[9] dressed: no step, no pending change",
              ([s.name for s in figure_build.plan(npc) if s.name == "plain_body"], body_rows()), ([], []))
        wear(outfit_worn=False)
        check("[9] undressed: a step", [s.name for s in figure_build.plan(npc) if s.name == "plain_body"], ["plain_body"])

    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
