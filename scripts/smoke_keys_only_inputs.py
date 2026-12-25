#!/usr/bin/env python3
"""A key holds only what reaches the picture (review 2026-12-25, clothing-build finding 3 = body-build 2.7, body-build
finding 2.5: ``figure.shape_inputs``, ``base_body.base_identity`` / ``prompt_fingerprint``,
``figure_migration.stamp_base_pictures_once``).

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
[F] A front made from a picture names no gender, age, height or build, so they are not in its key.
    F1 age 30 -> 62, height 168 -> 181, gender changed: same base, same shape, 0 orders of an automatic Build, and the
       base is not marked as built with older prompts.
    F2 another picture (other bytes, same file name and size) is another body: a new base signature.
    F3 without a profile image the words are the prompt: another age is another base signature.
    F4 the update itself: a figure built from nothing (11 orders) with the OLD identity (md5 over version 4, appearance,
       [image name, size], head) and the OLD prompt fingerprint. Without the stamp its base would be missing. The stamp runs once per
       world, rewrites the 4 sidecars of the worn head's set and the set of the owned, unworn hairstyle, and the next
       automatic Build orders 0. A set of another age (no key of today) stays as it is.
    F5 a failure remembered under the old identity still holds after the stamp.
    F6 a second call of the stamp does nothing (None).
    F7 ``Solo``: no profile image, a full-body reference — the front is an edit of that picture (method reference, source
       full_body). The plain body built with the old identity and fingerprint: 4 views + mesh + rig = 6 orders (the shape's
       dressed picture is made from the profile image, so it stops there and is remembered). Current before the update; after the
       stamp the same base and shape, prompts current, an empty refresh plan, 0 orders. Age 30 -> 62: 0 orders, the same
       base.
[T] Nothing becomes due by the update, and nothing newly automatic, where the stored front and today's picture differ
    (review stage 3). Before the update the identity held the words and the profile image, never the full-body reference:
    a reference picked, changed or taken away left the body standing with the reason "reference", which the manual Build
    refreshes and neither the automatic Build nor the idle improvement ``base_refresh`` does.
    T1 ``Solo``, its reference changed: the same body, manual plan "reference", improvement none, 0 orders.
    T2 its reference taken away: the same three answers. The same state from before the update (the words in the
       fingerprint, no reference any more): the stamp makes the fingerprint today's, the three answers hold.
    T3 ``Words``: no picture, naked. 4 views + mesh + rig = 6 orders, made from text. A reference picked: the same three
       answers; taken away again: nothing due at all. The age changed: another body, as before the update. The stamp on
       the same body with the reference picked before the update: the same answers, and another age is another body.
    T4 a profile image added after the update: another body, missing for the Build — as before the update, whose
       identity held the image's name — and no candidate of the improvement.
    T5 a text front stored while there was a profile image (before Ruling A74b; identity by the words and
       [image name, size], no ``front_reference``): after the stamp the same body, the three answers, prompts current —
       also after age 30 -> 62. The words are no reason any more; a reworded text of the program is one as ever
       (``BODY_TEXT`` with one more clause: "older_prompts").
    A refresh keeps the file name of a set and records whose body it is now, so a name alone finds no body:
    T6 ``Turns``: built from a reference (6 orders), the reference taken away, a manual Build (6, from text, age 30,
       the same name). Age 62: another body, missing for the Build, no candidate, and the automatic Build makes it (6).
    T7 ``Back``: built from text at 30, refreshed from a reference, 62, refreshed from text under the first name. Age 30
       again: that body is the 62 one, so it is missing and built (6) under a name of its own, and then nothing is due.
[O] Old code, pinned to d2ceaea6e: the shape key reads the caller's variant alone; the identity always hashes the words.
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
                              figure_build, figure_migration, garment_hair, glb_delivery, model3d, model_refs, sync_topics,
                              view_composite)
        from app.imagegen import service
        from app.models import character as charmod
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)
        from app.models.world import get_world_setting, set_world_setting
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

        print("[F] the words of a picture-made front")
        before = ids()
        change(age=62, height=181, gender="male")
        check("[F1] the same body and shape", ids(), before)
        check("[F1] 0 orders", build(), [])
        check("[F1] not built with older prompts", base_body.prompts_current(name, bsig), True)
        raw = portrait.read_bytes()
        stat = portrait.stat()
        portrait.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        os.utime(portrait, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
        check("[F2] another picture, another body", base_body.base_signature(name) != bsig, True)
        portrait.write_bytes(raw)
        check("[F2] the picture is back", base_body.base_signature(name), bsig)
        text_only = {**get_character_profile(name), "profile_image": ""}
        check("[F3] without a picture the age counts",
              base_body.base_signature(name, profile={**text_only, "age": 30})
              != base_body.base_signature(name, profile={**text_only, "age": 62}), True)

        # F4: the stored set of the worn (bald) head, one of an owned hairstyle that is not worn, one of another age.
        hair_id = garment_hair.create_hairstyle(name, "long red hair", "body")
        change(equipped_mesh_pieces={})
        profile = get_character_profile(name)
        haired = {**profile, "equipped_mesh_pieces": {"hair": hair_id}}
        check("[F4] the hairstyle is owned", "long red hair" in garment_hair.owned_heads(name), True)

        def old_identity(prof, head):
            payload = {"version": 4, "appearance": base_body.base_appearance(name, profile=prof, base_fragments=True),
                       "profile_image": ["Demo_1.png", portrait.stat().st_size], "head": head}
            return "base" + hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]

        def old_fingerprint(prof):
            payload = {view: [base_body._fingerprint_form(base_body.base_character(name, view, profile=prof)),
                              *base_body.base_prompt(name, view, profile=prof, picture=True)]
                       for view in base_body.BASE_VIEWS}
            return hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]

        def views_of(signature):
            return sorted(refs.glob(f"tpose*_{signature}.json"))

        def as_before(signature, identity, fingerprint):
            for path in views_of(signature):
                path.write_text(json.dumps({**json.loads(path.read_text()), "base_identity": identity,
                                            "prompt_fingerprint": fingerprint}))

        def recorded(signature):
            return sorted({(d["base_identity"], d["prompt_fingerprint"])
                           for d in (json.loads(p.read_text()) for p in views_of(signature))})

        # A figure built by the code before: its own identity and fingerprint, frozen here.
        def identity_before(character_name, *, profile=None, head=None):
            prof = profile if profile is not None else get_character_profile(character_name)
            return old_identity(prof, base_body.base_head(character_name, profile=prof) if head is None else head)

        shutil.rmtree(refs)
        shutil.rmtree(mdir)
        today = (base_body.base_identity, base_body.prompt_fingerprint)
        base_body.base_identity = identity_before
        base_body.prompt_fingerprint = lambda character_name, *, profile=None, **kw: old_fingerprint(
            profile if profile is not None else get_character_profile(character_name))
        check("[F4] built by the old code", build(), ["I"] * 4 + ["Mp", "Rp"] + ["I"] * 3 + ["Ms", "Rs"])
        before = ids()
        bsig = before[0]
        check("[F4] named by the words", (bsig, recorded(bsig)),
              (old_identity(profile, ""), [(old_identity(profile, ""), old_fingerprint(profile))]))
        base_body.base_identity, base_body.prompt_fingerprint = today
        haired_sig, aged_sig = "base0000000a", "base0000000b"
        for copy in (haired_sig, aged_sig):
            for path in sorted(refs.glob(f"tpose*_{bsig}.*")):
                shutil.copy2(path, path.with_name(path.name.replace(bsig, copy)))
        as_before(haired_sig, old_identity(haired, "long red hair"), old_fingerprint(haired))
        as_before(aged_sig, "base99999999", "older0000000")
        check("[F4] without the stamp the base is missing", base_body.base_refresh_plan(name, missing=True).get("reason"),
              "missing")
        failed_id = old_identity(profile, "")
        failures = base_body._refusal_dir(name, base_body.PLAIN_BODY_FAILED_DIR)
        now = base_body.base_identity(name)
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "1")
        set_world_setting(figure_migration.PICTURE_STAMP_FLAG, "")
        with_views = {"front_reference": base_body.front_reference(name), "prompt_fingerprint": old_fingerprint(profile),
                      "views": {v: base_body.file_sha256(model_refs.find_ref_image(name, base_body._kind(v), bsig))
                                for v in base_body.BASE_VIEWS}}
        base_body._write_record(failures / f"{failed_id}.json", {"identity": failed_id, "error": "mesher refused",
                                                                 "inputs": with_views, "failed_at": "2026-12-25"})
        check("[F4] stamped", figure_migration.stamp_base_pictures_once(), {name: sorted([haired_sig, bsig])})
        check("[F4] 4 sidecars of the worn head", (len(views_of(bsig)), recorded(bsig)),
              (4, [(now, base_body.prompt_fingerprint(name, picture=True))]))
        check("[F4] the unworn hairstyle's set", base_body.base_signature(name, profile=haired), haired_sig)
        check("[F4] its prompts are current", base_body.prompts_current(name, haired_sig, profile=haired), True)
        check("[F4] a set of another age stays", recorded(aged_sig), [("base99999999", "older0000000")])
        check("[F4] the same figure", ids(), before)
        check("[F5] the failure is remembered", (base_body.plain_body_failure(name) or {}).get("error"), "mesher refused")
        check("[F5] under one name", sorted(p.stem for p in failures.glob("*.json")), [now])
        base_body.clear_plain_body_failure(name, now)
        check("[F4] 0 orders", build(), [])
        check("[F6] done", (get_world_setting(figure_migration.PICTURE_STAMP_FLAG),
                            figure_migration.stamp_base_pictures_once()), ("1", None))

        print("[F7] a full-body reference without a profile image")
        name = "Solo"
        check("create Solo", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)
        gallery = get_character_images_dir(name)
        gallery.mkdir(parents=True, exist_ok=True)
        for file, colour in (("full.png", (70, 80, 90)), ("other.png", (90, 80, 70))):
            (gallery / file).write_bytes(png(colour))
        inventory.add_to_inventory(name, "coat")

        def pick(file):
            change(full_body_reference={"image": file, "origin": "gallery",
                                        "sha256": hashlib.sha256((gallery / file).read_bytes()).hexdigest()})

        pick("full.png")
        change(equipped_pieces={"outer": "coat"})

        def solo_identity(character_name, *, profile=None, head=None):
            prof = profile if profile is not None else get_character_profile(character_name)
            payload = {"version": 4, "appearance": base_body.base_appearance(name, profile=prof, base_fragments=True),
                       "profile_image": ["", 0],
                       "head": base_body.base_head(name, profile=prof) if head is None else head}
            return "base" + hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]

        base_body.base_identity = solo_identity
        base_body.prompt_fingerprint = lambda character_name, *, profile=None, **kw: old_fingerprint(
            profile if profile is not None else get_character_profile(character_name))
        check("[F7] built by the old code", build(), ["I"] * 4 + ["Mp", "Rp"])
        before = ids()
        refs = get_character_dir(name) / "model_refs"
        for path in views_of(before[0]):  # the code before knew no record of a view's own texts
            path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "view_fingerprint"}))
        check("[F7] an edit of the reference", {k: base_body.stored_front_reference(name, before[0]).get(k)
                                                for k in ("method", "source")}, {"method": "reference", "source": "full_body"})
        check("[F7] current before", (base_body.prompts_current(name, before[0]),
                                      base_body.base_refresh_plan(name, missing=True).get("reason")), (True, ""))
        base_body.base_identity, base_body.prompt_fingerprint = today
        set_world_setting(figure_migration.PICTURE_STAMP_FLAG, "")
        check("[F7] stamped", name in figure_migration.stamp_base_pictures_once(), True)
        check("[F7] the same figure", ids(), before)
        check("[F7] current after", (base_body.prompts_current(name, before[0]),
                                     base_body.base_refresh_plan(name, missing=True).get("reason")), (True, ""))
        check("[F7] 0 orders", build(), [])
        change(age=62)
        check("[F7] another age: the same figure", ids(), before)
        check("[F7] another age: 0 orders", (build(), base_body.prompts_current(name, before[0])), ([], True))

        print("[T] a stored front and another picture")
        from app.core.improvements.types import base_refresh

        def answers():
            """What the manual Build, the idle improvement and the automatic Build make of the plain body."""
            figure.invalidate()
            profile = get_character_profile(name)
            return (base_body.base_refresh_plan(name, missing=True)["reason"], base_refresh._judge(name, profile), build())

        by_hand = ("reference", None, [])
        change(age=30)
        pick("other.png")
        check("[T1] another reference: the same body", ids()[0], before[0])
        check("[T1] a person's click only", answers(), by_hand)
        change(full_body_reference={})
        check("[T2] no reference: the same body", ids()[0], before[0])
        check("[T2] a person's click only", answers(), by_hand)
        for path in views_of(before[0]):
            path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "view_fingerprint"}))
        as_before(before[0], solo_identity(name), old_fingerprint(get_character_profile(name)))
        set_world_setting(figure_migration.PICTURE_STAMP_FLAG, "")
        check("[T2] stamped", figure_migration.stamp_base_pictures_once().get(name), [before[0]])
        check("[T2] the same body after the update", ids()[0], before[0])
        check("[T2] a person's click only, after the update", answers(), by_hand)

        name = "Words"
        check("create Words", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)
        gallery = get_character_images_dir(name)
        gallery.mkdir(parents=True, exist_ok=True)
        for file, colour in (("full.png", (70, 80, 90)), ("face.png", (20, 30, 40))):
            (gallery / file).write_bytes(png(colour))
        refs = get_character_dir(name) / "model_refs"
        check("[T3] a body from the words", build(), ["I"] * 4 + ["Mp", "Rp"])
        words = ids()[0]
        check("[T3] made from text", base_body.stored_front_reference(name, words), {"method": "text"})
        check("[T3] nothing due", answers(), ("", None, []))
        pick("full.png")
        check("[T3] a reference picked: the same body", ids()[0], words)
        check("[T3] a person's click only", answers(), by_hand)
        for path in views_of(words):
            path.write_text(json.dumps({key: v for key, v in json.loads(path.read_text()).items() if key != "view_fingerprint"}))
        set_world_setting(figure_migration.PICTURE_STAMP_FLAG, "")
        check("[T3] stamped", figure_migration.stamp_base_pictures_once().get(name), [words])
        check("[T3] the same after the update", (ids()[0], answers()), (words, by_hand))
        check("[T3] another age beside the reference, another body",
              base_body.base_signature(name, profile={**get_character_profile(name), "age": 62}) != words, True)
        change(full_body_reference={})
        check("[T3] taken away again", (ids()[0], answers()), (words, ("", None, [])))
        aged = {**get_character_profile(name), "age": 62}
        check("[T3] another age, another body", base_body.base_signature(name, profile=aged) != words, True)
        change(profile_image="face.png")
        check("[T4] a profile image, another body", ids()[0] != words, True)
        check("[T4] missing for the Build, nothing for the improvement",
              (base_body.base_refresh_plan(name, missing=True)["reason"],
               base_refresh._judge(name, get_character_profile(name))), ("missing", None))

        payload = {"version": 4, "head": "", "profile_image": ["face.png", (gallery / "face.png").stat().st_size],
                   "appearance": base_body.base_appearance(name, profile=get_character_profile(name), base_fragments=True)}
        with_image = "base" + hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
        for path in views_of(words):
            path.write_text(json.dumps({**{k: v for k, v in json.loads(path.read_text()).items()
                                           if k not in ("view_fingerprint", "front_reference")}, "base_identity": with_image}))
        set_world_setting(figure_migration.PICTURE_STAMP_FLAG, "")
        check("[T5] stamped", figure_migration.stamp_base_pictures_once().get(name), [words])
        for age in (30, 62):
            change(age=age)
            check(f"[T5] age {age}: the same body, its prompts current",
                  (ids()[0], base_body.prompts_current(name, words)), (words, True))
            check(f"[T5] age {age}: a person's click only", answers(), by_hand)
        body_text = base_body.BODY_TEXT
        base_body.BODY_TEXT += ", light freckles"
        check("[T5] another text of the program counts", base_body.base_refresh_plan(name)["reason"], "older_prompts")
        base_body.BODY_TEXT = body_text

        def fresh(who):
            """A naked character without a profile image, with a picture for a full-body reference."""
            check(f"create {who}", save_character_profile(
                who, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)
            folder = get_character_images_dir(who)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "full.png").write_bytes(png((70, 80, 90)))
            return who, folder

        def due():
            return (base_body.base_refresh_plan(name, missing=True)["reason"],
                    base_refresh._judge(name, get_character_profile(name)))

        six = ["I"] * 4 + ["Mp", "Rp"]
        name, gallery = fresh("Turns")
        pick("full.png")
        check("[T6] built from the reference", build(), six)
        first = ids()[0]
        change(full_body_reference={})
        check("[T6] a manual Build from text, the same name", (build(automatic=False), ids()[0]), (six, first))
        check("[T6] nothing due", answers(), ("", None, []))
        change(age=62)
        check("[T6] another age, another body", ids()[0] != first, True)
        check("[T6] missing, no candidate, built", (due(), build()), (("missing", None), six))

        name, gallery = fresh("Back")
        check("[T7] built from text", build(), six)
        first = ids()[0]
        pick("full.png")
        check("[T7] refreshed from the reference", (build(automatic=False), ids()[0]), (six, first))
        change(age=62)
        change(full_body_reference={})
        check("[T7] refreshed from text at 62", (build(automatic=False), ids()[0]), (six, first))
        change(age=30)
        check("[T7] at 30 again, not the body of 62", ids()[0] != first, True)
        check("[T7] missing, no candidate, built", (due(), build()), (("missing", None), six))
        check("[T7] a name of its own, current", (ids()[0] != first, answers()), (True, ("", None, [])))

        print(f"[O] old code {OLD_COMMIT}")

        def old(path):
            return subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:{path}"],
                                  capture_output=True, text=True, check=True).stdout
        check("[O] the key takes the caller's variant alone",
              '"base_variant": variant,' in old("app/core/figure.py").split("def shape_inputs(", 1)[1].split("\ndef ")[0], True)
        check("[O] the identity always hashes the words", '"appearance": base_appearance(' in
              old("app/core/base_body.py").split("def base_identity(", 1)[1].split("\ndef ")[0], True)
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
