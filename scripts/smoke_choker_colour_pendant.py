"""Smoke: a choker's own band colour and its linked pendant (2026-12-14).

Usage: ./.venv/bin/python scripts/smoke_choker_colour_pendant.py

Expected values derived by hand from the change:
* C1 a choker keeps a pendant link like a necklace: ``normalize`` of ``{kind choker, band.width_cm 2.0, pendant
  {item item_abc}}`` keeps ``pendant == {"item": "item_abc"}``; ``links`` lists ONE link ``{role pendant, index 0,
  at_deg 0.0, mount None, drop_cm 1.0}`` — half the band's 2.0 cm width, so a hanging pendant's top sits on the band's
  lower edge (the parts are placed on the band's centre line). Mount: a choker's pendant takes the part's own
  (``effective_mount`` with host "choker": a part with mount flat -> "flat", hang -> "hang", none -> CHARM_DEFAULTS'
  "flat"); a necklace's pendant always hangs, whatever the part says.
* C2 the necklace's link is unchanged: mount None, drop_cm 0.0 (its own builder hangs it at the chain's lowest point).
* C3 a strap still links nothing (no pendant key kept); ``accessory_parts.HOST_ROLES["choker"] == ("pendant",)``.
* C4 colour: a leather choker without ``color`` is the leather preset ``("#5b3a24", 0.75, 0.0)``; with ``color
  "#101010"`` it is ``("#101010", 0.75, 0.0)`` (the finish stays); fabric with that colour ``("#101010", 0.85, 0.0)``;
  ``from_image`` with it takes it before the image (no image is read: item id ''), finish = leather's.
  A ``metal`` band ignores the colour unless the metal is ``custom``: gold stays gold's preset.
* C5 ``material_key`` moves with the colour (a re-assembly, never a rebuild): two keys for #101010 / #202020.
* C6 the preview anchor of the pendant: a ring of radius 0.06 about (0, 1.45, 0) in the x/z plane, its front point
  (azimuth 0 = +z) is (0, 1.45, 0.06), out = (0, 0, 1) — the link names no mount, so the preview box sits on the band
  (only a link that says "hang" is drawn lower).
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.core import paths  # noqa: E402

paths.init(tempfile.mkdtemp())
import numpy as np  # noqa: E402

from app.core import accessory_build as ab  # noqa: E402
from app.core import accessory_parts, accessory_spec as spec_mod  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(("ok  " if ok else "FAIL"), name, got if not ok else "", "want" if not ok else "", want if not ok else "")
    if not ok:
        fails.append(name)


choker = spec_mod.normalize({"kind": "choker", "band": {"width_cm": 2.0, "material": "leather"},
                             "pendant": {"item": "item_abc"}})
check("C1 pendant kept", choker.get("pendant"), {"item": "item_abc"})
check("C1 one link", [{k: v for k, v in link.items() if k != "size_mm"} for link in spec_mod.links(choker)],
      [{"role": "pendant", "index": 0, "item": "item_abc", "at_deg": 0.0, "mount": None, "drop_cm": 1.0}])
part = {"category": "outfit_piece", "outfit_piece": {"jewellery": {"kind": "charm", "charm": {"mount": "flat"}}}}
hang = {"category": "outfit_piece", "outfit_piece": {"jewellery": {"kind": "charm", "charm": {"mount": "hang"}}}}
first = spec_mod.links(choker)[0]
check("C1 mount = the part's", (accessory_parts.effective_mount(first, part, "choker"),
                                accessory_parts.effective_mount(first, hang, "choker"),
                                accessory_parts.effective_mount(first, None, "choker"),
                                accessory_parts.effective_mount(first, part, "necklace")),
      ("flat", "hang", spec_mod.CHARM_DEFAULTS["mount"], "hang"))
neck = spec_mod.normalize({"kind": "necklace", "pendant": {"item": "item_abc"}})
link = spec_mod.links(neck)[0]
check("C2 necklace link", (link["mount"], link["drop_cm"]), (None, 0.0))
strap = spec_mod.normalize({"kind": "strap", "pendant": {"item": "item_abc"}})
check("C3 strap no pendant", ("pendant" in strap, spec_mod.links(strap)), (False, []))
check("C3 host roles", accessory_parts.HOST_ROLES.get("choker"), ("pendant",))

plain = spec_mod.normalize({"kind": "choker", "band": {"material": "leather"}})
check("C4 leather preset", ab.piece_material(plain), ("#5b3a24", 0.75, 0.0))
black = spec_mod.normalize({"kind": "choker", "band": {"material": "leather"}, "color": "#101010"})
check("C4 leather own colour", ab.piece_material(black), ("#101010", 0.75, 0.0))
fab = spec_mod.normalize({"kind": "choker", "band": {"material": "fabric"}, "color": "#101010"})
check("C4 fabric own colour", ab.piece_material(fab), ("#101010", 0.85, 0.0))
img = spec_mod.normalize({"kind": "choker", "band": {"material": "from_image"}, "color": "#101010"})
check("C4 from_image own colour", ab.piece_material(img), ("#101010", 0.75, 0.0))
gold = spec_mod.normalize({"kind": "choker", "band": {"material": "metal"}, "metal": "gold", "color": "#101010"})
check("C4 metal ignores colour", ab.piece_material(gold), spec_mod.metal_material(
    spec_mod.normalize({"kind": "choker", "band": {"material": "metal"}, "metal": "gold"})))


def key(colour):
    item = {"id": "item_x", "outfit_piece": {"mesh_mode": "accessory", "slots": ["neck"],
                                             "jewellery": {"kind": "choker", "band": {"material": "leather"},
                                                           "color": colour}}}
    return ab.material_key(item)


check("C5 key moves", key("#101010") != key("#202020"), True)

ang = np.linspace(0, 2 * np.pi, 72, endpoint=False)
ring = np.stack([0.06 * np.sin(ang), np.full_like(ang, 1.45), 0.06 * np.cos(ang)], 1)
anchors = ab.link_anchors(ring, choker)
check("C6 anchor", [(a["role"], a["at"], a["out"]) for a in anchors],
      [("pendant", [0.0, 1.45, 0.06], [0.0, 0.0, 1.0])])

print("FAILED:" if fails else "all passed", fails or "")
sys.exit(1 if fails else 0)
