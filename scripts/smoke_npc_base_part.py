#!/usr/bin/env python3
"""A temporary NPC's plain body counts as UNCLOTHED for its slots' own mesh parts (user report 2026-12-08).

Usage:
    ./.venv/bin/python scripts/smoke_npc_base_part.py

Synthetic fixture (no pack, no world; throwaway storage): one slot ``slot`` of package ``fixture`` covered by the clothing slot ``top``, with a separate mesh part (switch
``switch``), applied to npc-temporary, human-roleplay and human-default. Its token is ``|mesh:fixture.slot=on`` (``body_slots.mesh_variant_token``). A free-text
wardrobe has no pieces, so its dressed state ``outfit_worn`` decides what is covered
(``body_slots.is_slot_exposed``).

Hand-derived expectations (``model_refs.mesh_variant`` = the tokens of slots whose part is on AND exposed):

  [1] npc-temporary profile, switch on, DRESSED (outfit_worn "true"), as stored: mesh_variant "" (covered — right
      for its dressed figure).
  [2] ``outfit_renderer.bare_profile`` of it — what the plain body's renders use: outfit_worn False, nothing worn,
      mesh_variant "|mesh:fixture.slot=on". The old bare profile (pieces emptied, outfit_worn kept, the code before
      this fix in base_body.py / base_skin.py / full_body_reference.py) gave "" — the plain body's front recorded no
      token and the Base body tab said "render the base views again" forever.
  [3] bare_profile leaves the input untouched (outfit_worn still "true", pieces kept) and does not change a
      character with an outfit system (template human-roleplay: no outfit_worn key added, pieces emptied, a worn
      "top" piece no longer covers -> token). human-default has no outfit system either (is_free_text_wardrobe,
      the gate of is_slot_exposed): dressed "" -> bare outfit_worn False and the token, like the NPC.
  [4] Every plain-body render path builds its profile through bare_profile: base_body.py (the views),
      base_skin.py (the skin edit), full_body_reference.py (_undressed) — source checks.
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="smoke_npc_base_part_")
os.environ["STORAGE_DIR"] = TMP
os.environ["INSTANCE_DIR"] = os.path.join(TMP, "instance")
from app.core import paths  # noqa: E402
paths.init(TMP)
from app.core.db import init_schema  # noqa: E402
init_schema()

from app.core import body_slots as bs, model_refs  # noqa: E402
from app.core.outfit_renderer import bare_profile  # noqa: E402
from app.plugins.registry import BodySlotSpec, MeshPartSpec, Package, RigSpec  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILS.append(label)


attrs = {"switch": {"type": "select", "options": ["off", "on"]}}
chain = RigSpec.parse(dict(id="chain", op="appendage_chain", chains=[[{"bone": "mixamorig:G1", "parent": "Hips"}]]))
part = dict(switch="switch", tpose_prompt="flat slot", rigs={"chain": {"params": {}, "attribute_params": {}}})
slot = BodySlotSpec("slot", "fixture", covered_by=["top"], attributes=attrs, rigs=[chain],
                    mesh_part=MeshPartSpec.parse(part, attrs, [chain]))
pkg = Package("fixture", Path(TMP), {}, body_slots=[slot])
pkg.apply_to = ["npc-temporary", "human-roleplay", "human-default"]
TOKEN = bs.mesh_variant_token(slot)

npc = {"template": "npc-temporary", "outfit_description": "a grey linen apron", "outfit_worn": "true",
       "body_slots": {"slot": {"switch": "on"}}}
rp = {"template": "human-roleplay", "equipped_pieces": {"top": "item_top"}, "body_slots": {"slot": {"switch": "on"}}}
with patch("app.plugins.registry.packages", return_value=[pkg]), \
        patch("app.plugins.loader.declared_packages", return_value=[pkg]):
    print("[1] the dressed NPC as stored")
    check("token", TOKEN, "|mesh:fixture.slot=on")
    check("dressed: covered", model_refs.mesh_variant("Npc", {}, npc), "")
    print("[2] its plain body")
    bare = bare_profile(npc)
    check("bare: undressed, nothing worn", (bare["outfit_worn"], bare["equipped_pieces"], bare["equipped_items"]),
          (False, {}, []))
    check("bare: the part's token", model_refs.mesh_variant("Npc", {}, bare), TOKEN)
    old = dict(npc, equipped_pieces={}, equipped_items=[])
    check("the old bare profile gave none", model_refs.mesh_variant("Npc", {}, old), "")
    print("[3] the input and a character with an outfit system")
    check("input untouched", (npc["outfit_worn"], "equipped_pieces" in npc), ("true", False))
    rbare = bare_profile(rp)
    check("roleplay: no outfit_worn, pieces emptied", ("outfit_worn" in rbare, rbare["equipped_pieces"]), (False, {}))
    check("roleplay worn: covered", model_refs.mesh_variant("Kai", None, rp), "")
    check("roleplay bare: the token", model_refs.mesh_variant("Kai", {}, rbare), TOKEN)
    hd = {"template": "human-default", "outfit_worn": True, "body_slots": {"slot": {"switch": "on"}}}
    hbare = bare_profile(hd)
    check("human-default: dressed covered, bare undressed with the token",
          (model_refs.mesh_variant("Hd", {}, hd), hbare["outfit_worn"], model_refs.mesh_variant("Hd", {}, hbare)),
          ("", False, TOKEN))

print("[4] the plain-body render paths")
for rel, needle in (("app/core/base_body.py", "mesh_profile = bare_profile(profile)"),
                    ("app/core/base_skin.py", "mesh_profile = bare_profile(profile)"),
                    ("app/core/full_body_reference.py", "return bare_profile(profile)")):
    check(rel, needle in (ROOT / rel).read_text(encoding="utf-8"), True)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print()
if FAILS:
    print(f"FAILED: {len(FAILS)} — {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
