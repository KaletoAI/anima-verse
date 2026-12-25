#!/usr/bin/env python3
"""One Save of the hairstyle editor: mode, text and settings of one hairstyle, stored together or not at all.

Usage:
    ./.venv/bin/python scripts/smoke_hairstyle_save.py

Throwaway storage (``paths.init(<tmp>)``), the character "Mia" with one hairstyle item H. The assembly and the run
estimate are recorders.

EXPECTED, BY HAND. H starts as {mode hairdeck, text "a bun", forward +10 mm, colour #112233}, its name made from the text.
[1] {mode haar, description "a long braid", placement {tilt_deg 5}, colour "", cut {max_cm 30, ends_cm null}, swing false,
    stiffness 1.5} -> 200, ONE write of the item: forward stays (placement names only the tilt), the colour key is gone
    (automatic), hair_cut {max_cm 30}; prompt text and name follow the description. The mode changed -> one assembly.
[2] {placement {forward_m null, tilt_deg null}, cut {all null}, stiffness 1} -> the four keys are gone (automatic, and
    1 is the default stiffness); no assembly.
[3] Refused with 400 and nothing stored, also not the good half: colour "red", tilt 31 (limit 30), stiffness "x", swing
    "on", mode "wig", an empty text, waves "huge", an unknown placement field — each beside a good swing false.
[4] The same values again -> 200 and no write. A hairstyle nobody has -> 400.
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402
paths.init(tempfile.mkdtemp(prefix="smoke_hairstyle_save_"))
from app.core import db  # noqa: E402
db.init_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import garment_assembly, garment_hair  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.models import inventory  # noqa: E402
from app.models.character import save_character_profile  # noqa: E402
from app.routes import characters as route  # noqa: E402

FAILS = []
NAME = "Mia"


def check(label, got, want):
    print(f"{'PASS' if got == want else 'FAIL'}  {label}" + ("" if got == want else f" — got {got!r}, want {want!r}"))
    if got != want:
        FAILS.append(label)


save_character_profile(NAME, {"name": NAME}, create_new=True)
H = garment_hair._mint_hairstyle(NAME, "hair", "a bun", "hairdeck")["id"]
assemblies, writes = [], []
garment_assembly.schedule = lambda name, *a, **k: assemblies.append(name)
write_item = inventory.update_item
inventory.update_item = lambda item_id, updates: writes.append(sorted(updates)) or write_item(item_id, updates)
app = FastAPI()
app.include_router(route.router)
app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
client = TestClient(app)


def post(item_id=H, **fields):
    return client.post(f"/characters/{NAME}/hair/settings", json={"item_id": item_id, **fields}).status_code


def stored():
    garment = inventory.get_item(H)["garment"]
    return {k: garment.get(k) for k in ("mesh_mode", "description", *garment_hair.SETTING_KEYS) if k in garment}


check("[0] start", post(placement={"forward_m": 0.01}, colour="#112233"), 200)
writes.clear()
check("[1] status", post(mode="haar", description="a long braid", placement={"tilt_deg": 5}, colour="", swing=False,
                         cut={"max_cm": 30, "at": None, "ends_cm": None}, stiffness=1.5), 200)
WANT = {"mesh_mode": "haar", "description": "a long braid", "hair_forward_m": 0.01, "hair_tilt_deg": 5.0,
        "hair_cut": {"max_cm": 30.0}, "hair_swing": "off", "hair_stiffness": 1.5}
check("[1] stored", stored(), WANT)
item = inventory.get_item(H)
check("[1] text and name", [item["prompt_fragment"], item["name"]], ["a long braid", garment_hair.hairstyle_name("a long braid")])
check("[1] one write, one assembly", [len(writes), assemblies], [1, [NAME]])
check("[2] status", post(placement={"forward_m": None, "tilt_deg": None}, stiffness=1,
                         cut={"max_cm": None, "at": None, "ends_cm": None}), 200)
LEFT = {"mesh_mode": "haar", "description": "a long braid", "hair_swing": "off"}
check("[2] stored", [stored(), assemblies], [LEFT, [NAME]])
post(swing=True)
writes.clear()
bad = [{"colour": "red"}, {"placement": {"tilt_deg": 31}}, {"stiffness": "x"}, {"mode": "wig"}, {"description": " "},
       {"waves": "huge"}, {"placement": {"roll": 1}}]
check("[3] refused", [post(swing=False, **b) for b in bad] + [post(swing="on", mode="body")], [400] * 8)
check("[3] nothing stored", [stored(), writes], [{**LEFT, "hair_swing": "on"}, []])
check("[4] unchanged", [post(mode="haar", description="a long braid", swing=True), writes], [200, []])
check("[4] no such hairstyle", post(item_id="nothing", swing=True), 400)

print("\n" + ("ALL OK" if not FAILS else f"{len(FAILS)} FAILED"))
sys.exit(1 if FAILS else 0)
