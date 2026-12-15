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
    projected piece carries ``view_clean`` (VIEW_CLEAN_VERSION 1), a "cut" piece's does not.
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
check("[4] VIEW_CLEAN_VERSION 1", gt.VIEW_CLEAN_VERSION == 1)
_orig = gt.VIEW_CLEAN_VERSION
gt.VIEW_CLEAN_VERSION = 2
moved_proj = gt.tsig(p_proj, **kw)
moved_cut = gt.tsig(p_cut, **kw)
gt.VIEW_CLEAN_VERSION = _orig
check("[4] a projected key follows VIEW_CLEAN_VERSION", moved_proj != gt.tsig(p_proj, **kw))
check("[4] a cut key does not", moved_cut == gt.tsig(p_cut, **kw))

print("\n" + ("all checks passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
