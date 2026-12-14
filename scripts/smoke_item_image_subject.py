"""Smoke: an item picture's subject (``item_images.item_subject``) — footwear asks for ONE shoe.

Usage:
    ./.venv/bin/python scripts/smoke_item_image_subject.py

No server, no world DB, no image job. ``item_subject`` does not exist at 4893d20f0 (the subject was built inline,
the same for every item). Liv's Worn Leather Shoes (2026-12-14): "worn leather shoes" drew a pair, one shoe in front
of the other; the empty-shoe edit of the mesh source kept both and the fit saw skin through the second shoe.

TAIL = ", isolated object on green background, product photography, sharp focus, realistic"
[S1] own-mesh shoe (outfit_piece, slots ["feet"], mesh_mode own_mesh), prompt_fragment "worn leather shoes", no
     image_prompt -> "worn leather shoes, only one shoe, seen from the side" + TAIL.
[S2] the same shoe with image_prompt "a pair of red sneakers" -> "a pair of red sneakers" + TAIL (written, kept).
[S3] a coat (slots ["outer"], own_mesh) -> "a long coat" + TAIL (no shoe clause).
[S4] a ring (category "item", no outfit piece), name only "Silver Ring" -> "Silver Ring" + TAIL.
[S5] boots worn as a template piece (slots ["feet", "legs"]) — not footwear -> "tall boots" + TAIL.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILS = []
TAIL = ", isolated object on green background, product photography, sharp focus, realistic"


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def main() -> int:
    from app.core.item_images import item_subject

    def piece(slots, mode, **kw):
        return {"category": "outfit_piece", "outfit_piece": {"slots": slots, "mesh_mode": mode}, **kw}

    shoe = piece(["feet"], "own_mesh", prompt_fragment="worn leather shoes", name="Worn Leather Shoes")
    check("[S1] shoe", item_subject(shoe, "x"), "worn leather shoes, only one shoe, seen from the side" + TAIL)
    check("[S2] written image_prompt", item_subject({**shoe, "image_prompt": "a pair of red sneakers"}, "x"),
          "a pair of red sneakers" + TAIL)
    check("[S3] coat", item_subject(piece(["outer"], "own_mesh", prompt_fragment="a long coat"), "x"),
          "a long coat" + TAIL)
    check("[S4] ring", item_subject({"category": "item", "name": "Silver Ring"}, "x"), "Silver Ring" + TAIL)
    check("[S5] boots over two slots", item_subject(piece(["feet", "legs"], "template", prompt_fragment="tall boots"),
                                                    "x"), "tall boots" + TAIL)
    print("FAIL: " + ", ".join(FAILS) if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
