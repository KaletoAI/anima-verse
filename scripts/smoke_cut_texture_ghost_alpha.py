#!/usr/bin/env python3
"""Smoke: a GHOST-matte item picture is measured as the model sees it (on white).

Usage: ./.venv/bin/python scripts/smoke_cut_texture_ghost_alpha.py

Runs in a throwaway storage directory, no BiRefNet session, no server, no hub job.

The finding (K12, 2026-12-19, Ylva's silver chain bra): the item picture is a photo whose alpha keeps the BODY
half-transparent (alpha 128-254) around the chain — only 0.072 of its visible pixels are opaque. The kept-alpha cut
read the dark skin under the alpha as the fabric (66, 50, 43) and refused the faithful silver answer (ΔE00 56.6),
while the model was sent the picture flattened on white. ``garment_cut_texture.ghost_alpha`` decides by the share
of opaque (alpha >= 250) pixels among the visible (alpha > 0) ones, limit ``GHOST_ALPHA_OPAQUE_MIN`` = 0.2.

HAND-DERIVED EXPECTATIONS (100 x 100 pictures)

  [1] ghost_alpha
      a) the ghost: 40 x 50 = 2000 visible pixels at alpha 160, 0 opaque -> share 0.0 < 0.2 -> True;
      b) a clean cut-out: a 40 x 40 block at 255 (1600) with a one-pixel rim at 128 around it (42² − 40² = 164)
         -> 1600 / 1764 = 0.907 -> False;
      c) a fully opaque picture (no transparency: visible.all) -> False (the border-keyed path, nothing to decide);
      d) a fully transparent picture -> False;
      e) the edge: 100 visible pixels, 19 opaque -> 0.19 -> True; 20 opaque -> 0.20 (not < 0.2) -> False.
  [2] references() hands picture_reference the picture FLATTENED ON WHITE for the ghost: a pixel of colour
      (100, 78, 69) at alpha 160 becomes 100·160/255 + 255·95/255 = 157.75 -> PIL's paste rounds to 158, 78 -> 144,
      69 -> 138 (= c·a/255 + 255·(1 − a/255), rounded), alpha 255 everywhere; and the clean cut-out UNCHANGED
      (its block pixel stays (185, 181, 179) at alpha 255, its corner at alpha 0).
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
STORAGE = Path(tempfile.mkdtemp(prefix="ghost-alpha-smoke-"))
os.environ.setdefault("STORAGE_DIR", str(STORAGE))

from app.core import paths  # noqa: E402

paths.init(STORAGE)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from app.core import garment_cut_texture as gct  # noqa: E402

FAILURES = []
CHECKED = 0


def check(label, got, want):
    global CHECKED
    CHECKED += 1
    ok = got == want
    print(f"  {'✓' if ok else '✗'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILURES.append(label)


def picture(fill):
    px = np.zeros((100, 100, 4), np.uint8)
    fill(px)
    return px


def ghost(px):
    px[20:60, 20:70] = (100, 78, 69, 160)


def clean(px):
    px[29:71, 29:71] = (185, 181, 179, 128)
    px[30:70, 30:70] = (185, 181, 179, 255)


def edge(opaque):
    def fill(px):
        px[0:10, 0:10] = (200, 200, 200, 100)
        flat = px.reshape(-1, 4)
        idx = [r * 100 + c for r in range(10) for c in range(10)][:opaque]
        flat[idx, 3] = 255
    return fill


def main() -> int:
    print("\n[1] ghost_alpha")
    check("a) ghost", gct.ghost_alpha(picture(ghost)), True)
    check("b) clean cut-out", gct.ghost_alpha(picture(clean)), False)
    check("c) fully opaque", gct.ghost_alpha(np.full((100, 100, 4), 255, np.uint8)), False)
    check("d) fully transparent", gct.ghost_alpha(np.zeros((100, 100, 4), np.uint8)), False)
    check("e) 19 of 100 opaque", gct.ghost_alpha(picture(edge(19))), True)
    check("e) 20 of 100 opaque", gct.ghost_alpha(picture(edge(20))), False)

    print("\n[2] references() measures the ghost on white, a cut-out as it is")
    seen = []
    gct.cut_texture_post.picture_reference = lambda rgba, matte=None: (
        seen.append(np.asarray(rgba)) or {"colour": None, "detail": None, "detail_cloth": None, "fabric": None})
    gct._item_matte = lambda: None
    for name, fill in (("ghost", ghost), ("clean", clean)):
        path = STORAGE / f"{name}.png"
        Image.fromarray(picture(fill), "RGBA").save(path)
        gct._item_path = lambda _iid, p=path: p
        gct.references("Nobody", "item_x", False)
    g, c = seen
    check("ghost pixel on white", tuple(int(v) for v in g[30, 30]), (158, 144, 138, 255))
    check("ghost corner on white", tuple(int(v) for v in g[0, 0]), (255, 255, 255, 255))
    check("clean block unchanged", tuple(int(v) for v in c[50, 50]), (185, 181, 179, 255))
    check("clean corner unchanged", tuple(int(v) for v in c[0, 0]), (0, 0, 0, 0))

    print(f"\n{CHECKED - len(FAILURES)}/{CHECKED} checks passed")
    if FAILURES:
        print("FAILED:", ", ".join(FAILURES))
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        import shutil
        shutil.rmtree(STORAGE, ignore_errors=True)
