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
[4] simple_tool_prompt (TakePhoto with Magic Prompt, app/imagegen/service.py) of "Kira poses at the mirror." with
    subjects [Kira], Kira wearing "black heels" -> "Kira poses at the mirror. Kira is wearing black heels.";
    no subjects -> the text alone.
[5] prompt_builder.says_no_people / is_first_person_view (case 528, 2026-12-19):
    "Handyfoto aus der Ich-Perspektive: ein Cafe-Tisch, keine Personen sichtbar" -> (True, True);
    "A quiet street at dawn, no people" -> (True, False); "Kira at the bar, no other people around" -> (False, False);
    "no one else in the room, Kira reads" -> (False, False); "POV shot of Kai handing over a cup" -> (False, True);
    "a first-person selfie of Kira" -> (False, False) (a selfie shows the character);
    "Niemand sonst ist da außer Kira" -> (False, False); "Ein menschenleerer Strand" -> (True, False).
[6] PromptBuilder("Vallerie")._auto_detect on the case-528 text (no name, no pronoun) -> [] (the agent is NOT the
    default subject); on "A sunset over the bay" -> [Vallerie] (the default stays for a text that says nothing).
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

print("[4] TakePhoto's simple form")
import app.core.outfit_renderer as _orend  # noqa: E402
with patch.object(_orend, "render_outfit", lambda character_name="", **k: {"full": "black heels"}):
    check("4 with outfit", scene_photo.simple_tool_prompt("Kira poses at the mirror.", ["Kira"]),
          "Kira poses at the mirror. Kira is wearing black heels.")
    check("4 nobody", scene_photo.simple_tool_prompt("Kira poses at the mirror.", []), "Kira poses at the mirror.")

print("[5] a text that says nobody is in the picture")
from app.core import prompt_builder as _pb  # noqa: E402
CASE_528 = "Handyfoto aus der Ich-Perspektive: ein Cafe-Tisch, keine Personen sichtbar"
for text, want in ((CASE_528, (True, True)),
                   ("A quiet street at dawn, no people", (True, False)),
                   ("Kira at the bar, no other people around", (False, False)),
                   ("no one else in the room, Kira reads", (False, False)),
                   ("POV shot of Kai handing over a cup", (False, True)),
                   ("a first-person selfie of Kira", (False, False)),
                   ("Niemand sonst ist da außer Kira", (False, False)),
                   ("Ein menschenleerer Strand", (True, False))):
    check(f"5 {text[:30]}", (_pb.says_no_people(text), _pb.is_first_person_view(text)), want)

print("[6] the agent is no default subject of an empty picture")
with patch.object(_pb, "list_available_characters", lambda: ["Vallerie"]), \
        patch.object(_pb, "get_character_profile", lambda n: {"gender": "female"}), \
        patch.object(_pb, "get_active_character", lambda: ""), \
        patch.object(_pb.PromptBuilder, "_resolve_character_appearance", lambda self, n: "slim"):
    builder = _pb.PromptBuilder.__new__(_pb.PromptBuilder)
    builder.character_name = "Vallerie"
    check("6 case 528", [p.name for p in builder._auto_detect(CASE_528)], [])
    check("6 says nothing", [p.name for p in builder._auto_detect("A sunset over the bay")], ["Vallerie"])

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
