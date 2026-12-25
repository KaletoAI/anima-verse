#!/usr/bin/env python3
"""A key holds only what reaches the picture (review 2026-12-25, clothing-build finding 3 = body-build 2.7:
``figure.shape_inputs``).

Usage:
    ./.venv/bin/python scripts/smoke_keys_only_inputs.py

Throwaway storage + instance, a copy of the ``human`` package, network blocked, the counting fake image / mesh / rig
service of ``smoke_build_failed_step_only``. No server, hub, LLM or GPU. Real are the keys, the plan and the Build run; the
runners of ``views``, ``fits`` and ``assemble`` (no hub jobs) answer "".

Fixture: ``Demo`` (``human-roleplay``, female, 30, 168 cm) with a profile image; the in-body piece ``coat`` makes the figure
need a meshed shape. A Build from nothing orders 4 views + mesh + rig (plain body) and dressed picture + front + back +
mesh + rig (shape) = 6 + 5 = 11 orders (I = image, M = mesh, R = rig; p = plain, s = shape).

[A] The base variant only chooses extension bones, which the assembly makes on the CPU. An own-mesh piece that hides them
    flips it from "rigged" to "covered" (stubbed: ``base_body.outfit_variant``).
    A1 the finished figure, variant flipped: the key stays, 0 orders. Flipped back: 0 orders.
    A2 the shape's model is gone, its views are there, the mesher fails: Ms, remembered. Variant flipped: the memory
       holds, 0 orders. The mesher works, a manual Build: Ms + Rs under the same key.
    A3 a shape stored under BOTH keys (a world that paid twice): each variant keeps its own.
    A4 nothing stored under either key: the variant's own key — the canonical-JSON hash with that variant.
[O] Old code, pinned to d2ceaea6e: the shape key reads the caller's variant alone.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from smoke_build_failed_step_only import FAIL, FAILS, OLD_COMMIT, ORDERS, FakeService, block_network, check  # noqa: E402


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="keys-only-inputs-") as tmp:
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

        from app.core import (base_body, base_body_gates, base_skin, collision, expression_regen, extension_rig, figure,
                              figure_build, glb_delivery, model3d, model_refs, sync_topics,
                              view_composite)
        from app.imagegen import service
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)
        from _figure_build_fixtures import record_requests
        from smoke_outfit_body_mesh import colour_of, png

        name = "Demo"

        def render(character_name, *, output_stem, **kw):
            from PIL import Image
            stem = Path(output_stem).name
            ORDERS.append(("image", stem))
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
        sync_topics.changed_at = lambda *a, **k: None
        model_refs.trigger_now = lambda *a, **k: None
        model_refs.schedule_outfit_render = lambda *a, **k: None
        record_requests()
        for step in ("views", "fits", "assemble"):
            if step in figure_build._RUNNERS:
                figure_build._RUNNERS[step] = lambda *a, **k: ""
        config._CONFIG.setdefault("base_body", {})["dressed_side_views"] = False

        check("create Demo", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)
        images = get_character_images_dir(name)
        images.mkdir(parents=True, exist_ok=True)
        portrait = images / "Demo_1.png"
        portrait.write_bytes(png((50, 60, 70)))
        inventory.add_item(name="Wool Coat", category="outfit_piece", item_id="coat", prompt_fragment="wool coat",
                           outfit_piece={"slots": ["outer"], "outfit_types": ["casual"], "mesh_mode": "in_body"})
        inventory.add_to_inventory(name, "coat")

        def change(**values):
            profile = get_character_profile(name)
            profile.update(values)
            check(f"saved {sorted(values)}", save_character_profile(name, profile), True)
            figure.invalidate()

        change(profile_image="Demo_1.png", equipped_pieces={"outer": "coat"})
        mdir = get_character_dir(name) / "model3d"
        refs = get_character_dir(name) / "model_refs"

        def ids():
            figure.invalidate()
            wanted = figure.wanted_figure(name)
            return wanted.bsig, wanted.shape

        def build(automatic=True):
            figure.invalidate()
            start = len(ORDERS)
            figure_build._run_planned(name, "outfit_change" if automatic else "manual",
                                      get_character_profile(name), automatic=automatic)
            base, _shape = ids()
            return [{"image": "I", "face": "F"}.get(kind)
                    or {"mesh": "M", "rig": "R"}[kind] + ("p" if stem == base else "s") for kind, stem in ORDERS[start:]]

        check("a figure from nothing", build(), ["I"] * 4 + ["Mp", "Rp"] + ["I"] * 3 + ["Ms", "Rs"])
        check("nothing left", build(), [])
        bsig, shape = ids()

        print("[A] another base variant")
        variant = ["covered"]
        base_body.outfit_variant = lambda *a, **k: variant[0]

        def hand_key(chosen):
            sets = figure.worn_sets(name)
            inputs = {**figure.shape_inputs(name, sets, bsig=bsig, variant="rigged"), "base_variant": chosen}
            raw = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            return "ob" + hashlib.sha256(raw).hexdigest()[:8]

        check("[A1] stored under the rigged key", shape, hand_key("rigged"))
        check("[A1] the key stays", ids()[1], shape)
        check("[A1] covered: 0 orders", build(), [])
        variant[0] = "rigged"
        check("[A1] back: 0 orders", build(), [])
        for path in mdir.rglob(f"{shape}.*"):
            path.unlink()
        FAIL["mesh"] = "mesher refused"
        check("[A2] the mesher fails", build(), ["Ms"])
        variant[0] = "covered"
        check("[A2] covered: remembered, 0 orders", build(), [])
        FAIL["mesh"] = None
        check("[A2] a manual Build", build(automatic=False), ["Ms", "Rs"])
        check("[A2] under the same key", (ids()[1], (mdir / f"{shape}.glb").is_file()), (shape, True))
        other = hand_key("covered")
        for suffix in (".glb", ".json"):
            shutil.copy2(mdir / f"{shape}{suffix}", mdir / f"{other}{suffix}")
        check("[A3] covered keeps its own", ids()[1], other)
        variant[0] = "rigged"
        check("[A3] rigged keeps its own", ids()[1], shape)
        for suffix in (".glb", ".json"):
            (mdir / f"{other}{suffix}").unlink()
        sets = figure.worn_sets(name)
        for chosen in ("rigged", "covered"):
            inputs = {**figure.shape_inputs(name, sets, bsig="base00000000", variant=chosen)}
            check(f"[A4] nothing stored: {chosen}", inputs["base_variant"], chosen)

        print(f"[O] old code {OLD_COMMIT}")

        def old(path):
            return subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:{path}"],
                                  capture_output=True, text=True, check=True).stdout
        check("[O] the key takes the caller's variant alone",
              '"base_variant": variant,' in old("app/core/figure.py").split("def shape_inputs(", 1)[1].split("\ndef ")[0], True)
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
