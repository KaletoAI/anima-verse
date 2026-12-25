#!/usr/bin/env python3
"""Smoke: the default-pose picture (``model_refs`` kind ``pose``) is made on demand only, and its key is the outfit.

Its only readers are the reference-picture fields of Game-Admin (Wardrobe, "Outfit image" of a temporary NPC), so
nobody but a click orders it (review 2026-12-25, clothing-build #5).

Throwaway world, the real inventory, timers and routes; the image service is a fake that counts the pictures it is asked
for and writes a small PNG. No GPU, no hub, no server.

EXPECTED, by hand
  Demo (human, on the base-body pipeline) owns a blouse (slot top) and a skirt (slot bottom). Its profile carries
  ``model_ref_auto {tpose: true, pose: true}``: every earlier click on an "Auto" box stored BOTH keys, so the stored
  ``pose: true`` is no wish of anybody and must order nothing.
  Every outfit change here is made by hand (source "wardrobe_ui"), so its Build waits the debounce; one nobody made by
  hand waits ``model_refs.AUTOMATIC_BUILD_WAIT_S`` (scripts/smoke_everyday_changes.py).
  [1] Blouse on, skirt on: the armed timers are exactly {figure_build}; after the debounce the Build was asked once for
      the two changes and the image service 0 times (before the change: 1 picture).
  [2] The field: no picture yet, ``auto`` names the T-pose alone, storing ``pose: true`` again changes nothing.
  [3] Generate ({kinds: [pose]}) while a state "covered in mud" is active: 1 picture. The outfit's raw string is its
      slots in alphabetical order, "bottom=<skirt>|top=<blouse>", so the file is pose_<md5[:12] of it>.png, without a
      state suffix; the payload never says "mud", because the key does not say it either.
  [4] The state ends, another one begins: the field shows the same file, and a render that is not forced makes nothing.
      Still 1 picture.
  [5] The blouse off: the field is empty again and 0 further pictures; blouse on: the picture of [3] is back, still 1.
  [6] A picture of the former key (pose_<sig>-p0123abcd.png) is a retired fork: never served, dropped by the GC rule,
      while the picture of [3] stays.
  [7] Off the pipeline an outfit change arms exactly {tpose}: the mesh input stays automatic, the pose does not.
  [8] A render that was held before the update (generation pause, ``model_refs:pose``) orders nothing on Resume.

Usage:  ./.venv/bin/python scripts/smoke_pose_ref_on_demand.py
Fails on d2ceaea6e in every section.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []
CHAR = "Demo"
DEBOUNCE = 0.3
BY_HAND = "wardrobe_ui"     # one of inventory.MANUAL_OUTFIT_SOURCES


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:240] + ("" if ok else f" - expected {want!r}"[:240]))
    if not ok:
        FAILS.append(label)


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.02)
    return bool(cond())


def setup(tmp: Path) -> None:
    os.environ.update(STORAGE_DIR=str(tmp / "world"), INSTANCE_DIR=str(tmp / "instance"),
                      ANIMATION_CLIPS_DIR=str(tmp / "clips"), ANIMATION_RIG_FILE=str(tmp / "reference.fbx"))
    from app.core import paths
    paths.init(tmp / "world")
    paths.init_instance(tmp / "instance")
    paths.get_config_path().write_text(json.dumps({"packages": {"enabled": "human"}}))
    from app.core import config, db
    config.load(paths.get_config_path(), instance_path=tmp / "instance/config.json")
    db.init_schema()
    shutil.copytree(ROOT / "plugins/human", tmp / "plugins/human")
    from app.plugins.loader import discover_packages
    discover_packages(tmp / "plugins", force=True)


class FakeImageService:
    enabled = True

    def __init__(self):
        self.payloads = []

    def generate_from_input(self, text: str, **_kw) -> str:
        from PIL import Image
        from app.models.character import get_character_images_dir
        payload = json.loads(text)
        self.payloads.append(payload)
        folder = get_character_images_dir(payload["agent_name"])
        folder.mkdir(parents=True, exist_ok=True)
        name = f"fake{len(self.payloads)}.png"
        Image.new("RGB", (16, 24), (90, 90, 90)).save(folder / name)
        return f"/characters/{payload['agent_name']}/images/{name}"


def main() -> int:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import base_body, figure_build, generation_pause, model_refs as mr, outfit_cache_gc, prompt_filters
    from app.imagegen import service as imagegen_service
    from app.models import character as character_mod, inventory
    from app.models.character import get_character_dir, save_character_profile
    from app.routes.characters import router

    service = FakeImageService()
    imagegen_service.get_image_service = lambda: service
    character_mod.postprocess_outfit_image = lambda path, **_kw: path   # no background removal model
    state = [[], []]
    prompt_filters.collect_image_modifiers = lambda *_a, **_k: tuple(state)
    builds = []
    figure_build.request = lambda name, reason: builds.append((name, reason)) or True
    mr._debounce_seconds = lambda: DEBOUNCE

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    def field():
        return client.get(f"/characters/{CHAR}/model-refs").json()

    def shown():
        return (field().get("pose") or {}).get("filename")

    def armed():
        with mr._lock:
            return {kind for name, kind in mr._pending_timers if name == CHAR}

    def settle():
        wait_for(lambda: not armed())
        time.sleep(0.2)
        wait_for(lambda: not mr._running)

    assert save_character_profile(CHAR, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168,
                                         "model_ref_auto": {"tpose": True, "pose": True}}, create_new=True)
    blouse, skirt = (inventory.add_item(name=name, category="outfit_piece", prompt_fragment=f"a {name.lower()}",
                                        outfit_piece={"slots": [slot], "covers": [], "mesh_mode": "in_body"})["id"]
                     for name, slot in (("Blouse", "top"), ("Skirt", "bottom")))
    for item in (blouse, skirt):
        inventory.add_to_inventory(CHAR, item)
    check("on the pipeline", base_body.is_base_pipeline(CHAR), True)
    settle()
    builds.clear()
    service.payloads.clear()

    print("[1] an outfit change orders no picture")
    for item in (blouse, skirt):
        inventory.equip_piece(CHAR, item, source=BY_HAND)
    check("[1] armed timers", armed(), {"figure_build"})
    settle()
    check("[1] the Build asked once", builds, [(CHAR, "outfit_change")])
    check("[1] pictures ordered", len(service.payloads), 0)

    print("[2] the field before the first click")
    check("[2] no picture", shown(), None)
    check("[2] auto", field()["auto"], {"tpose": True})
    check("[2] auto after storing the pose",
          client.post(f"/characters/{CHAR}/model-refs/auto", json={"pose": True}).json(), {"auto": {"tpose": True}})

    print("[3] Generate makes one picture, of the outfit alone")
    service.payloads.clear()
    state[1] = ["covered in mud"]
    sig = hashlib.md5(f"bottom={skirt}|top={blouse}".encode()).hexdigest()[:12]
    picture = f"pose_{sig}.png"
    answer = client.post(f"/characters/{CHAR}/model-refs/generate", json={"kinds": ["pose"]})
    check("[3] accepted", (answer.status_code, answer.json()), (200, {"status": "generating"}))
    wait_for(lambda: shown() is not None and not mr._running)
    check("[3] pictures ordered", len(service.payloads), 1)
    check("[3] file", shown(), picture)
    check("[3] the payload names the outfit, not the state",
          ["blouse" in json.dumps(p) and "mud" not in json.dumps(p) for p in service.payloads], [True])

    print("[4] another state is the same picture")
    for lines in ([], ["soaked by rain"]):
        state[1] = lines
        check(f"[4] shown with {lines}", shown(), picture)
        mr.generate_model_ref_images(CHAR, kinds=("pose",))
    check("[4] pictures ordered", len(service.payloads), 1)

    print("[5] another outfit and back")
    inventory.unequip_piece(CHAR, item_id=blouse, source=BY_HAND)
    settle()
    check("[5] nothing for the skirt alone", shown(), None)
    inventory.equip_piece(CHAR, blouse, source=BY_HAND)
    settle()
    check("[5] the stored picture again", shown(), picture)
    check("[5] pictures ordered", len(service.payloads), 1)

    print("[6] a picture of the former key is retired")
    refs = get_character_dir(CHAR) / "model_refs"
    fork = f"{sig}-p0123abcd"
    shutil.copy(refs / picture, refs / f"pose_{fork}.png")
    check("[6] a fork", (mr.is_state_fork(fork), mr.is_state_fork(sig)), (True, False))
    check("[6] never served", (mr.find_ref_image(CHAR, "pose", fork), shown()), (None, picture))
    check("[6] GC rule: fork, picture",
          [outfit_cache_gc._entry_valid(s, None, set(), lambda: {sig}) for s in (fork, sig)], [False, True])

    print("[7] off the pipeline the mesh input stays automatic")
    real = base_body.is_base_pipeline
    base_body.is_base_pipeline = lambda *_a, **_k: False
    try:
        mr.schedule_outfit_render(CHAR)
        check("[7] armed timers", armed(), {"tpose"})
    finally:
        mr.cancel_character_timers(CHAR)
        base_body.is_base_pipeline = real

    print("[8] a held pose render of before the update")
    fired = []
    real_fire, mr._fire_kinds = mr._fire_kinds, lambda name, kinds, **_k: fired.append(kinds)
    try:
        generation_pause._replay_model_refs(CHAR, {"kind": "pose"})
        check("[8] pose", fired, [])
        generation_pause._replay_model_refs(CHAR, {"kind": "tpose"})
        check("[8] T-pose (control)", fired, [("tpose",)])
    finally:
        mr._fire_kinds = real_fire

    print("\nFAILED: " + ", ".join(FAILS) if FAILS else "\nPASS smoke_pose_ref_on_demand")
    return 1 if FAILS else 0


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp(prefix="smoke_pose_ref_"))
    try:
        setup(tmp)
        code = main()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(code)
