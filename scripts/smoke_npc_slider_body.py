"""Smoke: the body of a temporary NPC from sliders (``app/core/body_from_text.py``, world setting ``npc.body_source``).

Usage: ./.venv/bin/python scripts/smoke_npc_slider_body.py

Expected by hand from the word tables (docs/body-templates.md, "Temporary NPCs"):

[1] Clauses. "heavy-set, close-cropped grey hair, brown eyes" -> weight 0.75, eyes brown, brows grey. "thin lips, broad
    nose, dark hair, light brown skin, tall slender figure" -> weight 0.25 (slender; thin and broad belong to lips and
    nose), tone 0.5. "small dark eyes, slim nose, heavy brows" -> weight 0.5 (nothing said), eyes dark_brown.
    "heavy build, pale freckled skin, broad shoulders" -> weight 0.72, tone 0.02, shoulders 0.6. Body slots win over the
    text. Every result is accepted by the slider and the skin catalogue.
[2] The setting: "picture" (default) -> no entry; "sliders" -> an entry with source sliders, gender 1.0 for a woman;
    age 17 and no age -> none; a body already chosen -> none.
[3] apply_npc stores the entry before the finish gate is asked.
[4] The dressed figure: made from the PROFILE IMAGE for the NPC, from the body's own front view for a full character.
    Another hair text or another portrait names another dressed shape, and both leave the plain body alone.
    Its picture edit asks for the portrait's hair, never for a bald head.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke_npc_slider_"))
    os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(tmp / "world"), str(tmp / "instance")
    from app.core import paths
    paths.init(str(tmp / "world"))
    paths.init_instance(str(tmp / "instance"))
    from app.core import config, db
    config.load(tmp / "world" / "config.json")
    db.init_schema()
    from PIL import Image
    from app.core import base_body, body_from_text, body_shape, figure, full_body_reference, model_refs, npc_assets, npc_ops
    from app.core.template_fit import shape_body, skin as skin_mod
    from app.models.character import get_character_images_dir, get_character_profile, save_character_profile

    fails = []

    def check(label, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  — {detail}" if detail and not ok else ""))
        if not ok:
            fails.append(label)

    # [1]
    def read(text, **more):
        out = body_from_text.describe({"gender": "male", "age": 40, "character_appearance": text, **more})
        shape_body.clean_values(out["phenotypes"], out["details"])
        return out["phenotypes"], out["details"], skin_mod.clean(out["skin"])

    ph, _d, skin = read("{age} year old {gender}, heavy-set, close-cropped grey hair, brown eyes")
    check("[1] heavy-set, grey hair", (ph["weight"], skin["eyes"], skin["brows"]) == (0.75, "brown", "grey"), f"{ph} {skin}")
    ph, _d, skin = read("thin lips, broad nose, dark hair, light brown skin, tall slender figure")
    check("[1] thin lips are no thin body", (ph["weight"], skin["tone"]) == (0.25, 0.5), f"{ph} {skin}")
    for text in ("a light-skinned woman", "a light skinned man", "a broad-shouldered man", "a big-eyed man", "strong-willed man",
                 "loose fit shirt", "not fat"):
        ph, _d, _skin = read(text)
        check(f"[1] no build in: {text}", (ph["weight"], ph["muscle"]) == (0.5, 0.5), str(ph))
    _ph, _d, skin = read("dark blue eyes, pale skin, wearing a black skin-tight suit")
    check("[1] the word next to the noun counts", (skin["eyes"], skin["tone"]) == ("blue", 0.02), str(skin))
    ph, _d, _skin = read("a thin old man")
    check("[1] one word may stand between", ph["weight"] == 0.2, str(ph))
    ph, _d, skin = read("small dark eyes, slim nose, heavy brows")
    check("[1] nothing said about the body", (ph["weight"], ph["muscle"], skin["eyes"]) == (0.5, 0.5, "dark_brown"), f"{ph} {skin}")
    ph, details, skin = read("heavy build, pale freckled skin, broad shoulders")
    check("[1] heavy build", (ph["weight"], skin["tone"], details) == (0.72, 0.02, {"measure-shoulder-dist-incr": 0.6}),
          f"{ph} {skin} {details}")
    ph, _d, skin = read("heavy build, pale skin", body_slots={"build": {"type": "slim"}, "skin": {"tone": "dark"}})
    check("[1] the body slots win", (ph["weight"], skin["tone"]) == (0.25, 0.85), f"{ph} {skin}")

    # [2]
    person = {"gender": "female", "age": 30, "height": 168, "character_appearance": "slender, fair skin, green eyes"}
    check("[2] default: the picture", body_from_text.entry_for_npc(person) is None)
    real_get = config.get
    config.get = lambda key, default=None: "sliders" if key == "npc.body_source" else real_get(key, default)
    entry = body_from_text.entry_for_npc(person) or {}
    check("[2] sliders", entry.get("source") == "sliders" and entry["phenotypes"]["gender"] == 1.0
          and entry["phenotypes"]["weight"] == 0.25 and entry["skin"]["eyes"] == "green", str(entry))
    check("[2] adults only", body_from_text.entry_for_npc({**person, "age": 17}) is None
          and body_from_text.entry_for_npc({**person, "age": ""}) is None)
    check("[2] a chosen body stays", body_from_text.entry_for_npc({**person, "body_shape": {"source": "picture"}}) is None)

    # [3]
    seen = {}

    def gate(name, *_a, **_k):
        seen.update(body_shape.stored(get_character_profile(name) or {}))
        return True
    real_gate, npc_assets.gate_placement = npc_assets.gate_placement, gate
    npc_ops.apply_npc({"character_name": "Demo Guard", **person, "face_appearance": "narrow face",
                       "hair_appearance": "short red hair", "outfit_description": "grey linen dress, worn boots",
                       "standing_task": "guards the gate", "character_personality": "Calm."}, "")
    npc_assets.gate_placement = real_gate
    check("[3] stored before the gate", seen.get("source") == "sliders", str(seen))

    # [4]
    name = "Demo Guard"
    images = get_character_images_dir(name)
    images.mkdir(parents=True, exist_ok=True)

    def portrait(file, colour):
        Image.new("RGB", (32, 32), colour).save(images / file)
        profile = get_character_profile(name)
        profile["profile_image"] = file
        save_character_profile(name, profile)

    def keys():
        profile = get_character_profile(name)
        fig = figure.wanted_figure(name, profile=profile)
        return base_body.base_signature(name, profile=profile), fig.shape, fig.free_text
    npc_assets.on_outfit_description_changed = lambda *_a, **_k: None   # no job in a smoke
    portrait("one.png", (200, 160, 140))
    first = keys()
    check("[4] dressed in one shape on the slider body", first[2] and first[0] == body_shape.identity(get_character_profile(name))
          and first[1] != first[0], str(first))
    portrait("two.png", (90, 60, 40))
    second = keys()
    check("[4] another portrait, another dressed shape", second[0] == first[0] and second[1] != first[1], f"{first} {second}")
    profile = get_character_profile(name)
    profile["hair_appearance"] = "long black hair"
    save_character_profile(name, profile)
    third = keys()
    check("[4] another hair, another dressed shape", third[0] == first[0] and third[1] not in (first[1], second[1]), str(third))

    clauses = base_body.edit_character(name, profile=get_character_profile(name))
    check("[4] the dressed figure keeps the portrait's hair", "hair" in clauses and "bald" not in clauses, clauses)
    sources = []

    def render(_name, *, source, **_kw):
        sources.append(Path(source).name)
        return b"x", ".png", "prompt", "sha"
    full_body_reference._render = render
    base_body._render_dressed_reference(name, "obtest", bsig=third[0], profile=get_character_profile(name), dress="a dress")
    save_character_profile("Demo", {"name": "Demo", "template": "human-default", **person,
                                    "body_shape": {"source": "sliders", **body_shape.start_values(person)}}, create_new=True)
    full = get_character_profile("Demo")
    bsig = base_body.base_signature("Demo", profile=full)
    refs = model_refs.get_model_refs_dir("Demo")
    refs.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 32)).save(refs / f"tpose_{bsig}.png")
    base_body._render_dressed_reference("Demo", "obtest", bsig=bsig, profile=full, dress="a dress")
    check("[4] dressed from the portrait / from the own front", sources == ["two.png", f"tpose_{bsig}.png"], json.dumps(sources))

    print("\nOK" if not fails else f"\n{len(fails)} FAILED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
