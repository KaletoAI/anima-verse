#!/usr/bin/env python3
"""One Save of an extension panel: switches, tip and motion values of the named groups, stored together or not at all.

Usage:
    ./.venv/bin/python scripts/smoke_extension_settings.py

Throwaway storage (``paths.init(<tmp>)``); a real profile of the character "Mia". The stored model is a stand-in
(``model3d.find_model3d``), its tip group "Tip" too (``extension_tip._tip_groups``).

EXPECTED, BY HAND. Stored before each case: model S {Bar {flip on}, Tip {tip T}}, motion {Bar {gain 0.5, weight 1.2}}.
[1] {Bar {enabled off, motion {gain 0.7}}} -> Bar {flip on, enabled off}, Tip untouched; motion Bar {gain 0.7, weight 1.2}.
[2] {Bar {enabled on, flip off}, Tip {tip null}} -> the switches at their default and the tip are absent keys, so nothing
    of the model is left: S itself is gone (the fingerprint of before any edit). Motion untouched.
[3] {Bar {motion {gain null, weight null}}} -> no motion of Bar is left; the switches stay.
[4] Two saves in a row that name different groups keep each other's values (the old whole-map save put them back).
[5] Refused with 400 and nothing stored, also not the good half: gain "x" beside enabled off; an unknown key; a tip of a
    group without one; an unknown model; an empty change. Only the motion values need no model: signature "" -> 200.
[6] While a rebuild of the character runs: switches 409, motion values 200.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402
paths.init(tempfile.mkdtemp(prefix="smoke_extension_settings_"))
from app.core import db  # noqa: E402
db.init_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import extension_tip, model3d  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.models.character import get_character_dir, get_character_profile, save_character_profile  # noqa: E402
from app.routes import characters as route  # noqa: E402

FAILS = []
NAME, S = "Mia", "b0123456789a"
TIP = {"offsets": [{"up": 2.0, "out": 0.0}, {"up": 2.0, "out": 0.0}], "mirror": True,
       "disc": {"enabled": False, "color": "#aa5544", "diameter_mm": 28.0, "soft_mm": 2.0}}


def check(label, got, want):
    print(f"{'PASS' if got == want else 'FAIL'}  {label}" + ("" if got == want else f" — got {got!r}, want {want!r}"))
    if got != want:
        FAILS.append(label)


def reset():
    profile = get_character_profile(NAME) or {}
    profile["model3d_opts"] = {"extension_rig_models": {S: {"Bar": {"flip": True}, "Tip": {"tip": TIP}}},
                               "extension_motion": {"Bar": {"gain": 0.5, "weight": 1.2}}}
    assert save_character_profile(NAME, profile)


def stored():
    options = json.loads(json.dumps((get_character_profile(NAME) or {}).get("model3d_opts") or {}))
    return [options.get("extension_rig_models"), options.get("extension_motion")]


save_character_profile(NAME, {"name": NAME}, create_new=True)
get_character_dir(NAME).mkdir(parents=True, exist_ok=True)
model3d.find_model3d = lambda c, s, *a, **k: Path("model.glb") if s == S else None
extension_tip._tip_groups = lambda c, s, **k: [{"id": "Tip", "op": "pair_tip"}]
app = FastAPI()
app.include_router(route.router)
app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
client = TestClient(app)


def post(groups, signature=S):
    return client.post(f"/characters/{NAME}/model3d/extension-settings", json={"signature": signature, "groups": groups}).status_code


MODEL, MOTION = {"Bar": {"flip": True}, "Tip": {"tip": TIP}}, {"Bar": {"gain": 0.5, "weight": 1.2}}

reset()
check("[1] status", post({"Bar": {"enabled": False, "motion": {"gain": 0.7}}}), 200)
check("[1] stored", stored(), [{S: {"Bar": {"flip": True, "enabled": False}, "Tip": {"tip": TIP}}},
                               {"Bar": {"gain": 0.7, "weight": 1.2}}])

reset()
check("[2] status", post({"Bar": {"enabled": True, "flip": False}, "Tip": {"tip": None}}), 200)
check("[2] stored", stored(), [{}, MOTION])

reset()
check("[3] status", post({"Bar": {"motion": {"gain": None, "weight": None}}}), 200)
check("[3] stored", stored(), [{S: MODEL}, {}])

reset()
check("[4] status", [post({"Tip": {"enabled": False}}), post({"Bar": {"flip": False}}),
                     post({"Tip": {"motion": {"length": 1.5}}}), post({"Bar": {"motion": {"gain": 0.6}}})], [200] * 4)
check("[4] stored", stored(), [{S: {"Tip": {"tip": TIP, "enabled": False}}},
                               {"Bar": {"gain": 0.6, "weight": 1.2}, "Tip": {"length": 1.5}}])

reset()
check("[5] refused", [post({"Bar": {"enabled": False, "motion": {"gain": "x"}}}), post({"Bar": {"colour": 1}}),
                      post({"Bar": {"tip": TIP}}), post({"Bar": {"enabled": False}}, "ffffffffffff"), post({}),
                      post({"Bar": {}})], [400] * 6)
check("[5] nothing stored", stored(), [{S: MODEL}, MOTION])
check("[5] motion needs no model", post({"Bar": {"motion": {"gain": 0.9}}}, ""), 200)

reset()
extension_tip._running[NAME] = S
check("[6] during a rebuild", [post({"Bar": {"enabled": False}}), post({"Bar": {"motion": {"gain": 0.8}}})], [409, 200])
check("[6] stored", stored(), [{S: MODEL}, {"Bar": {"gain": 0.8, "weight": 1.2}}])

print("\n" + ("ALL OK" if not FAILS else f"{len(FAILS)} FAILED"))
sys.exit(1 if FAILS else 0)
