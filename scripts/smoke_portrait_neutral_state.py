#!/usr/bin/env python3
"""The profile image shows the character's normal look: no active state in its prompt.

Usage: ./.venv/bin/python scripts/smoke_portrait_neutral_state.py

User ruling 2026-12-26. The profile image is the start of the figure chain (full-body draft, views, mesh), so a
state that was active while it was rendered ("covered in paint") stayed in the face and in the model.

Derived by hand. The character's face text is "round face, neat hair" (template without body slots). The active state
carries both kinds of directive: the replacement "neat hair -> messy hair" and the addition "blue paint on the face".
  (a) control: the state IS active — person_description, which scene pictures use, holds "messy hair" and the paint
      (body text "tall, neat hair" -> "tall, messy hair, blue paint on the face");
  (b) the resolver, the dialog's default prompt (GET profile-image-prompt) and the admin's preview: the face text as is;
  (c) the request of the profile-image route without a dialog prompt, and of a temporary NPC's portrait: the same text;
      a prompt typed in the dialog is sent as typed;
  (d) the real image service: the person description it stores with a profile image is the plain body text, the one
      it stores with any other picture carries the state.
No server, no network, no render; temp storage.
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_TMP = tempfile.mkdtemp(prefix="portrait-neutral-")
os.environ["ANIMATION_CLIPS_DIR"] = str(Path(_TMP) / "clips")

from app.core import paths  # noqa: E402
paths.init(Path(_TMP) / "world")
paths.init_instance(Path(_TMP) / "instance")
from app.core import config, db  # noqa: E402
config.load(paths.get_config_path(), paths.get_instance_config_path())
db.init_schema()

from app.core import character_ops, npc_assets, prompt_builder, prompt_filters  # noqa: E402
from app.imagegen import service as service_mod  # noqa: E402
from app.imagegen.selection import BackendPool  # noqa: E402
from app.models.character import get_character_profile, save_character_profile  # noqa: E402

NAME = "demo"
FACE = "round face, neat hair"
BODY = "tall, neat hair"
BODY_WITH_STATE = "tall, messy hair, blue paint on the face"
FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        FAILS.append(label)


class Request:
    def __init__(self, body):
        self.body = body

    async def json(self):
        return self.body


class Recorder:
    """Takes the requests instead of rendering them."""
    enabled = True

    def __init__(self):
        self.sent = []

    def generate_from_input(self, raw):
        self.sent.append(json.loads(raw))
        return f"/characters/{NAME}/images/face.png"


def main() -> int:
    assert save_character_profile(NAME, {"name": NAME, "face_appearance": FACE, "character_appearance": BODY},
                                  create_new=True)
    prompt_filters.collect_image_modifiers = lambda *_a, **_k: ([("neat hair", "messy hair")],
                                                                ["blue paint on the face"])
    print("(a) the state is active")
    check("a scene picture's person description", prompt_builder.person_description(NAME), BODY_WITH_STATE)

    print("(b) the face prompt")
    from app.routes.characters import profile_image_prompt
    check("resolver", character_ops.resolve_face_prompt(get_character_profile(NAME), NAME, None), FACE)
    check("dialog default", profile_image_prompt(NAME), {"prompt": FACE})
    check("admin preview", character_ops.build_prompt_preview(NAME)["face"], FACE)

    print("(c) the requests")
    real = service_mod.get_image_service
    recorder = Recorder()
    service_mod.get_image_service = lambda: recorder
    try:
        asyncio.run(character_ops.generate_profile_image_core(NAME, Request({})))
        asyncio.run(character_ops.generate_profile_image_core(NAME, Request({"prompt": "typed, blue paint"})))
        npc_assets.render_profile_image(NAME)
    finally:
        service_mod.get_image_service = real
    check("profile-image route", recorder.sent[0]["style_character"], FACE)
    check("a typed prompt stays", recorder.sent[1]["style_character"], "typed, blue paint")
    check("temporary NPC", recorder.sent[2]["prompt"], FACE)

    print("(d) the image service")
    seen = []

    class Stop(Exception):
        pass

    class Spy(prompt_builder.PromptBuilder):
        def detect_persons(self, *args, **kwargs):
            seen.append([p.appearance for p in super().detect_persons(*args, **kwargs)])
            raise Stop

    class Backend:
        name, api_type, cost, model, ref_slot_count = "smoke", "openai_diffusion", 0, "", 0
        lora_filter, image_family = "", "natural"

    svc = service_mod.ImageService.__new__(service_mod.ImageService)
    svc.enabled = True
    svc._pool = BackendPool([])
    svc._wait_for_explicit_backend = lambda *_a, **_k: Backend()
    svc._get_instance_config = lambda *_a, **_k: {}
    svc._parse_input = json.loads
    original, prompt_builder.PromptBuilder = prompt_builder.PromptBuilder, Spy
    try:
        for flags in ({"set_profile": True, "image_use_case": "profile"}, {}):
            before = len(seen)
            try:
                answer = svc.generate_from_input(json.dumps(
                    {"prompt": "a person", "agent_name": NAME, "backend": "smoke", "auto_enhance": False, **flags}))
            except Stop:
                answer = "stopped"
            if len(seen) == before:
                print("  note: the service did not reach the person description:", answer)
                seen.append(None)
    finally:
        prompt_builder.PromptBuilder = original
    check("stored with a profile image", seen[0], [BODY])
    check("stored with another picture", seen[1], [BODY_WITH_STATE])

    print("ALL OK" if not FAILS else "FAIL: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
