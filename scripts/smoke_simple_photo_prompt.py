#!/usr/bin/env python3
"""Smoke: the simple photo prompt for Magic Prompt (app/core/scene_photo.py; spec
docs/superpowers/specs/2026-12-19-magic-prompt-design.md § D).

Usage:  ./.venv/bin/python scripts/smoke_simple_photo_prompt.py

No server, no world DB, no LLM: a throwaway storage dir, the routing lookup, the outfit/appearance readers, the
pair lookup and ``llm_call`` are stubbed; the scene_photo task template is the real one.

EXPECTED (by hand):
[1] with_ref_sentences("Kai waves at the camera.", roles) with roles
    {input_reference_image_1: composition "the screenshot", input_reference_image_2: identity "Kai",
     input_reference_image_3: room "Hall"} ->
      "Kai waves at the camera.\n"
      "<ref 1> is a screenshot of the scene: take the composition, camera angle and poses from it, not its 3D look.\n"
      "<ref 2> is Kai: keep face, hair and body exactly.\n"
      "<ref 3> is the room: use it as the place."
    The same roles given in the order 3, 1, 2 -> the same text (slot order). An item slot 4 "lamp" adds
    "<ref 4> is the lamp: show this object as it is."; an unknown role "material" with label "wool" ->
    "<ref 5> is wool: use it as a reference for wool."; no roles -> the prompt alone.
[2] prepare_scene_photo(snapshot) with subjects [Kai], transcript "Kai: hello", the LLM answering MOMENT =
    "Kai waves at the camera.", Kai's outfit "a red coat", Kai's appearance "tall":
    a) magic_prompt=True -> prompt "Kai waves at the camera.\nKai is wearing a red coat." — no "People in the frame",
       and the system prompt the LLM saw holds "One or two plain sentences"; result "simple" True.
    b) magic_prompt=False -> prompt "Kai waves at the camera.\nPeople in the frame: Kai (tall; a red coat)" — exactly
       today's form; the system prompt holds "One paragraph, English, max 80 words" and not "plain sentences".
    c) magic_prompt=None with the photo entry preset {supported: True, default: True} -> the simple form;
       result "magic_prompt" == that preset.
    d) magic_prompt=True and the LLM answering "" -> the fallback "A candid photo of Kai.\nKai is wearing a red coat."
[3] with_subjects of a prompt that names nobody, subjects [Kai], describe = the simple form's (lambda _: "") ->
    "In the picture: Kai.\nA room." (no appearance line).
"""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _smoke_image_routing import scratch  # noqa: E402

os.environ["ANIMATION_CLIPS_DIR"] = scratch("simple-photo-clips-")
from app.core import paths  # noqa: E402
paths.init(scratch("simple-photo-storage-"))

from _smoke_image_routing import FAILS, check  # noqa: E402
from app.core import scene_photo  # noqa: E402

print("[1] one sentence per slotted picture")
roles = {"input_reference_image_1": {"role": "composition", "label": "the screenshot"},
         "input_reference_image_2": {"role": "identity", "label": "Kai"},
         "input_reference_image_3": {"role": "room", "label": "Hall"}}
expected1 = ("Kai waves at the camera.\n"
             "<ref 1> is a screenshot of the scene: take the composition, camera angle and poses from it, "
             "not its 3D look.\n"
             "<ref 2> is Kai: keep face, hair and body exactly.\n"
             "<ref 3> is the room: use it as the place.")
check("1 three slots", scene_photo.with_ref_sentences("Kai waves at the camera.", roles), expected1)
shuffled = {k: roles[k] for k in ("input_reference_image_3", "input_reference_image_1", "input_reference_image_2")}
check("1 slot order", scene_photo.with_ref_sentences("Kai waves at the camera.", shuffled), expected1)
more = dict(roles, input_reference_image_4={"role": "item", "label": "lamp"},
            input_reference_image_5={"role": "material", "label": "wool"})
check("1 item + unknown role", scene_photo.with_ref_sentences("Kai waves at the camera.", more).split("\n")[-2:],
      ["<ref 4> is the lamp: show this object as it is.", "<ref 5> is wool: use it as a reference for wool."])
check("1 no roles", scene_photo.with_ref_sentences("A room.", {}), "A room.")

print("[2] prepare: simple form vs today's form")
MOMENT = "Kai waves at the camera."
seen = {}


class _Answer:
    def __init__(self, text):
        self.content = text


def _llm(answer):
    def call(**kw):
        seen["system"] = kw.get("system_prompt", "")
        return _Answer(answer)
    return call


snap = {"location": "loc1", "room": "r1", "present": ["Kai"], "subjects": ["Kai"], "transcript": "Kai: hello"}
PRESET_ON = {"supported": True, "default": True}


def prep(magic, answer=MOMENT, route=None):
    import app.core.llm_router as llm_router
    import app.core.outfit_renderer as outfit_renderer
    import app.core.scene_render as scene_render
    import app.imagegen.prompt_guard as prompt_guard
    with patch.object(llm_router, "llm_call", _llm(answer)), \
            patch.object(outfit_renderer, "render_outfit", lambda character_name: {"full": "a red coat"}), \
            patch.object(scene_render, "_appearance_text", lambda n: "tall"), \
            patch.object(scene_photo, "_pairs_among", lambda names: []), \
            patch.object(prompt_guard, "is_prompt_refusal", lambda *a, **k: False), \
            patch.object(scene_photo, "_photo_route", lambda avatar: route or {}):
        import app.imagegen.magic_prompt as mp
        with patch.object(mp, "preset_of", lambda row: PRESET_ON if row else {"supported": False, "default": False}):
            return scene_photo.prepare_scene_photo("Mira", snapshot=snap, magic_prompt=magic)


a = prep(True)
check("2a simple prompt", a["prompt"], "Kai waves at the camera.\nKai is wearing a red coat.")
check("2a template simple", "One or two plain sentences" in seen["system"], True)
check("2a flag", a["simple"], True)
b = prep(False)
check("2b today's prompt", b["prompt"], "Kai waves at the camera.\nPeople in the frame: Kai (tall; a red coat)")
check("2b template today", ("One paragraph, English, max 80 words" in seen["system"],
                            "plain sentences" in seen["system"]), (True, False))
c = prep(None, route={"resolved": "Qwen A"})
check("2c preset decides", (c["simple"], c["magic_prompt"], c["default_backend"]), (True, PRESET_ON, "Qwen A"))
d = prep(True, answer="")
check("2d fallback", d["prompt"], "A candid photo of Kai.\nKai is wearing a red coat.")

print("[3] a missing person comes back without an appearance block")
check("3 with_subjects", scene_photo.with_subjects("A room.", ["Kai"], [], hint_of=lambda n: "",
                                                   describe=lambda _names: ""), "In the picture: Kai.\nA room.")

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
