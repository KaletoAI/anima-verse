"""Smoke: the drape views are cleaned before the projection bake (``garment_template.clean_view``, 2026-12-15 —
Ylva's wolf-fur cloak: white bands over the shoulders and the hem, a flat grey patch where the matte cut the clasp out).

Usage:
    ./.venv/bin/python scripts/smoke_view_clean.py

No server, no world DB, no Blender. A synthetic 100 x 100 RGBA view, every number by hand from the constants
(HALO_SHARE 0.008, HALO_PCT 90, HALO_MARGIN 10, HOLE_MAX_SHARE 0.015):

    the piece: rows / cols 20..79 opaque grey 100 (3600 px); its outermost ring white 250 (60 x 4 - 4 = 236 px);
    a small hole rows / cols 40..43 (16 px), and rows 46..49 of the same columns coloured (50, 60, 70); a large hole
    rows / cols 60..67 (64 px).

[1] holes: the piece has 3600 - 16 - 64 = 3520 opaque px; the limit 0.015 x 3520 = 52.8 -> the 16 px hole is filled,
    the 64 px one stays transparent (a real gap). The small hole is filled from itself shifted down by its height 4
    + 2 = 6 rows (rows 46..49, wholly on the piece) -> colour (50, 60, 70), alpha 255. ``holes`` 1, ``hole_px`` 16.
[2] the rim: band = max(2, round(0.008 x 100)) = 2 px; the fabric further in has the 90th luminance percentile 100
    (+ 10 = limit 110) — the white ring (250) is over it: its 236 px take the colour of the nearest pixel further in
    (100). Rim pixels round the large hole are grey 100, under the limit: unchanged. ``halo_px`` 236.
[3] a light piece (all 240, its ring 250): the limit 240 + 10 = 250, the ring is not over it -> nothing changes.
[4] wiring: ``prepare_view`` cleans only the drape's views (``open_mask`` given) and reports ``cleaned``; the tsig of a
    projected piece carries ``view_clean`` (VIEW_CLEAN_VERSION 2), a "cut" piece's does not.
[5] the bleed image (``bleed_view``; BLEED_DEPTH 3): a 100 x 100 view, rows / cols 20..79 opaque, red = the row index.
    band 2 -> the core is every opaque pixel farther than 3 x 2 = 6 px from a transparent one: rows / cols 26..73
    (row 26 lies 7 px from row 19). An outside pixel takes its mirror image across the nearest core pixel:
    (10, 50) -> core (26, 50) -> mirror (42, 50): red 42; (0, 50) -> (52, 50): 52; (99, 50) -> core (73, 50) -> mirror
    (47, 50): 47; the corner (0, 0) -> core (26, 26) -> mirror (52, 52): 52. Opaque pixels keep their colour; alpha
    255 everywhere.
[6] wiring of the bleed: ``prepare_view`` writes ``<view>_bleed.png`` for the drape's views, ``run_drape`` hands it to
    Blender as the input ``<side>_bleed``, the build passes it to ``bake_views``, ``load_view`` reads it, and the bake
    mirrors a point beyond the picture's border back inside (``_mirror_into``) on a bleed view; faces pointing up or
    down sample INSET_M (0.03) into the piece.
"""
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

paths.init(tempfile.mkdtemp(prefix="smoke_view_clean_"))
from app.core import garment_template as gt  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  ({info})"))
    if not cond:
        FAILS.append(name)


def view(fill=100, ring=250):
    px = np.zeros((100, 100, 4), np.uint8)
    px[20:80, 20:80] = (fill, fill, fill, 255)
    px[20, 20:80, :3] = ring
    px[79, 20:80, :3] = ring
    px[20:80, 20, :3] = ring
    px[20:80, 79, :3] = ring
    return px


px = view()
px[40:44, 40:44] = 0
px[46:50, 40:44, :3] = (50, 60, 70)
px[60:68, 60:68] = 0
out, info = gt.clean_view(px)
check("[1] one hole filled, 16 px", info["holes"] == 1 and info["hole_px"] == 16, info)
check("[1] filled from 6 rows down", (out[40:44, 40:44, :3] == (50, 60, 70)).all() and (out[40:44, 40:44, 3] == 255).all())
check("[1] the large hole stays", (out[60:68, 60:68, 3] == 0).all())
check("[2] halo 236 px", info["halo_px"] == 236, info)
ring = np.zeros((100, 100), bool)
ring[20, 20:80] = ring[79, 20:80] = True
ring[20:80, 20] = ring[20:80, 79] = True
check("[2] ring now grey 100", (out[ring][:, :3] == 100).all(), np.unique(out[ring][:, :3]))
check("[2] round the large hole unchanged", (out[58:70, 58][:, :3] == 100).all())
check("[2] input untouched", (px[20, 30, :3] == 250).all())
light, li = gt.clean_view(view(240, 250))
check("[3] a light piece unchanged", li["halo_px"] == 0 and (light == view(240, 250)).all(), li)

src = (ROOT / "app/core/garment_template.py").read_text(encoding="utf-8")
check("[4] prepare_view cleans the drape views", "px, cleaned = clean_view(px)" in src and 'out["cleaned"] = cleaned' in src)
p_proj = gt.validate_params({"kind": "skirt"})[0]
p_cut = gt.validate_params({"kind": "skirt", "texture": "cut"})[0]
kw = {"base_sha": "a" * 64, "texture_sha": "t", "lower": []}
check("[4] VIEW_CLEAN_VERSION 2", gt.VIEW_CLEAN_VERSION == 2)
_orig = gt.VIEW_CLEAN_VERSION
gt.VIEW_CLEAN_VERSION = 3
moved_proj = gt.tsig(p_proj, **kw)
moved_cut = gt.tsig(p_cut, **kw)
gt.VIEW_CLEAN_VERSION = _orig
check("[4] a projected key follows VIEW_CLEAN_VERSION", moved_proj != gt.tsig(p_proj, **kw))
check("[4] a cut key does not", moved_cut == gt.tsig(p_cut, **kw))

bv = np.zeros((100, 100, 4), np.uint8)
bv[20:80, 20:80, 3] = 255
bv[20:80, 20:80, 0] = np.arange(20, 80, dtype=np.uint8)[:, None]
bl = gt.bleed_view(bv)
check("[5] BLEED_DEPTH 3", gt.BLEED_DEPTH == 3)
check("[5] (10, 50) mirrors to row 42", int(bl[10, 50, 0]) == 42, int(bl[10, 50, 0]))
check("[5] (0, 50) mirrors to row 52", int(bl[0, 50, 0]) == 52, int(bl[0, 50, 0]))
check("[5] (99, 50) mirrors to row 47", int(bl[99, 50, 0]) == 47, int(bl[99, 50, 0]))
check("[5] the corner (0, 0) mirrors to row 52", int(bl[0, 0, 0]) == 52, int(bl[0, 0, 0]))
check("[5] opaque pixels unchanged", (bl[20:80, 20:80, 0] == bv[20:80, 20:80, 0]).all())
check("[5] alpha 255 everywhere", (bl[..., 3] == 255).all())
check("[5] input untouched", int(bv[0, 0, 3]) == 0)

bsrc = (ROOT / "app/blender/scripts/garment_template_build.py").read_text(encoding="utf-8")
dsrc = (ROOT / "app/blender/scripts/garment_template_drape.py").read_text(encoding="utf-8")
check("[6] prepare_view writes the bleed image", "Image.fromarray(bleed_view(px)).save(bleed_path(dst))" in src)
check("[6] run_drape hands it to Blender", 'inputs[f"{side}_bleed"] = bleed_path(views[side])' in src)
check("[6] the build passes it on", '"bleed_front": inp.get("front_bleed")' in bsrc)
check("[6] bake_views -> load_view", 'load_view(a[f"view_{side}"], a.get(f"open_{side}"), a.get(f"bleed_{side}"))' in dsrc)
check("[6] the bake mirrors on a bleed view", 'if view.get("bleed"):' in dsrc and "_mirror_into(su," in dsrc)
check("[6] INSET_M 0.03", "INSET_M = 0.03" in dsrc and "sz * (pos[:, 2] + inset[t]) + oz" in dsrc)

print("\n" + ("all checks passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
