"""Smoke: "texture from cut" post-processing (``app/core/cut_texture_post.py``, plan Task 7).

Usage:
    ./.venv/bin/python scripts/smoke_cut_texture_post.py

No server, no world DB, no hub job, no BiRefNet session: pure numpy + PIL on synthetic pictures. ``colour_match`` gets
a matte stub (``matte=None``: the plain key cut of ``garment_matte.cut``), so nothing loads a model. Every
expectation is derived by hand below.

Frame: arrays are (rows, cols), row 0 at the TOP (the template / atlas frame). "Foreground" = a pixel whose largest
channel distance from white exceeds ``WHITE_TOL`` (24); the synthetic answers paint grey 190 (distance 65).

[1] Register. mask = the rectangle cols 100..499, rows 100..699 (400 x 600 = 240 000 px) in a 1024 x 1024 frame.
    (a) The answer is the same picture rendered at 1072 x 976 (the 2144 x 1952-for-2300 x 2080 kind of answer: scales
        1072/1024 = 1.046875 and 976/1024 = 0.953125). Resizing it back to the mask frame undoes that by itself; the
        rectangle edges may smear by one pixel on each side, so the registered IoU is at least
        (398 * 598) / (402 * 602) = 238 004 / 242 004 = 0.9835.
    (b) The answer is the rectangle shrunk by 0.97 about its own centre (300, 400): 0.97 * 400 = 388 wide
        (cols 106..493), 0.97 * 600 = 582 high (rows 109..690), at 1024 x 1024 — the model drawing the islands a little
        small. Before registration it lies inside the mask: IoU = 388 * 582 / 240 000 = 225 816 / 240 000 = 0.9409.
        After ``resample_register`` the IoU is >= 0.98 and the map template -> answer has the scales 0.97 +- 0.01 per
        axis (u = sx * x + ox: the answer is 0.97 times the template).
    (c) The box fit is not the answer: two islands (cols 100..299 and 400..599, rows 100..399; 2 * 60 000 =
        120 000 px), the answer draws them 1.03 times larger about (0, 0) and 12 px right / 8 px up
        (u = 1.03 x + 12, v = 1.03 y - 8), plus a stray 20 x 20 blob at rows 450..469, cols 330..349 (a label the model added below the islands).
        The blob stretches the answer's box from rows 95..404 down to row 469 (375 instead of 309 px high: the box
        fit's y scale is 1.25, not 1.03 — inside SCALE_LIMIT 1.6 of it), so the box fit is off (its IoU is lower). The search
        finds the true map: the mapped mask then covers the drawn islands up to edge rounding, and the only
        foreground outside it is the blob (400 px): IoU >= (123 600 - 2 * 2 * (206 + 309)) / (123 600 + 400)
        = 121 540 / 124 000 = 0.98 on the islands' own pixels; checked as >= 0.97 against the full mask after
        resampling, the scales 1.03 +- 0.01.
        Since POST_VERSION 4 (``drop_strays``) the blob shares no pixel with the mask while the drawn islands cover
        most of it (>= 0.5), so it is dropped BEFORE the box fit: ``strays`` = 400 / 120 000 = 0.0033 and the box fit
        is then already the true map (box IoU >= 0.99, the search keeps it).
[2] Gate coverage. Two equal islands (labels 1 and 2, 100 x 100 each, 20 000 px of mask), the answer fills only
    island 1: coverage = 10 000 / 20 000 = 0.50 < 0.97 -> rejected; the reason (the first failing gate in the order
    coverage, island_coverage, iou, spill) reads exactly "coverage 0.50 < 0.97".
[3] Gate spill. One 400 x 600 island (cols 100..499, rows 100..699) filled, plus a strip painted OUTSIDE its right
    (long) side, rows 100..699. px_per_cm = 10 -> the spill zone starts 1 cm = 10 px out. A 20 px strip
    (cols 500..519): 10 * 600 = 6 000 px lie beyond the 10 px dilation -> spill = 6 000 / 240 000 = 0.025 <= 0.03 ->
    passes (coverage 1.00, iou = 240 000 / 252 000 = 0.952 >= 0.90). A 30 px strip: 20 * 600 / 240 000 = 0.05 > 0.03
    -> rejected with "spill 0.05 > 0.03" (iou 240 000 / 258 000 = 0.930 still passes).
[4] Bleed. A 100 x 50 mask (cols 50..149, rows 40..89) in a 200 x 200 frame, bleed 4, erode 0: an 8-neighbour
    dilation 4 times grows the rectangle by 4 px on every side, square corners -> (100 + 8) * (50 + 8) = 6 264 filled
    px, the rest white. The island's left column is red (220, 30, 30), the rest blue (30, 30, 220). Since POST_VERSION
    11 the bleed MIRRORS the core across its border: a pixel k px outside takes the pixel k px inside the border
    (nearest core pixel q, then q + (q - p)), so the left bleed (cols 46..49, rows 45..84) mirrors cols 54..51 — blue,
    the red edge column is never carried outward — and the right bleed (cols 150..153) mirrors cols 148..145, blue.
    With erode 3 the outline ring (3 px) is cut away first and mirrored from the core (cols 53..146): the filled area
    is unchanged (6 264; chessboard reach 3 + 4 = 7 from the core) and cols 46..53 are blue.
[4b] Mirror, not rays: the same mask over a horizontal ramp (R = column index, G = B = 0), erode 0, bleed 4: on row
    60 the bleed pixel at col 50 - k (k = 1..4) holds R = 50 + k (51, 52, 53, 54) and the one at col 149 + k holds
    R = 149 - k (148 .. 145). The ray regrow before (mean of filled neighbours) gave the edge value 50 / 149 to all.
[5] Colour match. A uniform island (200, 60, 60) and a uniform item fabric (150, 40, 40) (64 x 64 on white, key cut).
    sigma = 0 on both sides; the atlas floor 1.0 makes the transfer a pure mean shift. That shift is
    dE76((200,60,60), (150,40,40)) = 16.53 < 25 (not clamped) -> the island becomes (150, 40, 40) +-1 per channel,
    ``de_before`` = 16.53 (+-0.05), ``de_after`` <= 0.5, ``clamped`` False, no NaN anywhere; outside the mask the
    pixels are unchanged.
[5b] Empty answer: an all-white answer -> ``resample_register`` returns ``registered`` False, ``iou`` 0.0;
    ``gate`` rejects with "coverage 0.00 < 0.97"; nothing raises.
[6] dE anchor: sRGB grey 128 -> linear 0.2158605 -> Y = 0.2158605 -> f = 0.6000 -> L* = 116 * 0.6000 - 16 = 53.59,
    a* = b* = 0. dE76(white, grey 128) = 100 - 53.59 = 46.41 (+-0.05).
[7] Clamp: island (250, 250, 250) against item (20, 20, 20): L* 98.27 against 7.0, a shift of ~91 > 25 -> clamped to
    25 along the shift (greys: only L* moves), ``clamped`` True, the island's L* = L*(250) - 25 = 73.27 (+-0.5).
[8] Seam continuity: an atlas whose left half is (200, 60, 60), right half white, lower-right quarter grey 128.
    Seam 0: three pairs, both points in the red half -> median 0.0. Seam 1: three pairs, white against grey 128 ->
    median 46.41 (+-0.05). Overall median over the six pairs = (0 + 46.41) / 2 = 23.21 (+-0.05).
[9] The answer's own foreground threshold (``answer_white_tol``, live run 2026-11-21: Tilda's cream back painted
    lighter than the pre-fill read "coverage 0.79"). 400 x 400 canvas, mask rows/cols 100..299 (200 x 200 = 40 000).
    BG_AWAY 0.03 * 400 = 12 px -> the background is outside the square 88..311 (224 x 224): 160 000 - 50 176 =
    109 824 px.
    a) white background (255), the island light cream (248, 244, 238) — distance from white 17 < WHITE_TOL 24: the
       background's 99th percentile 0 + BG_MARGIN 6 = 6 -> clamped up to MIN_WHITE_TOL 8. ``gate`` with tol 8:
       coverage 1.00 (17 > 8); with the old fixed 24: coverage 0.00. ``resample_register`` reports ``white_tol`` 8
       and registers onto the mask (IoU 1.0).
    b) the same plus a grey (225) band over rows 0..5, the whole width: 2 400 px = 2.19 % of the background > 1 % ->
       the 99th percentile is 30 -> 36 -> clamped down to WHITE_TOL 24 (a shadowed background keeps the old rule).
    c) a mask over the whole canvas (no background left) -> WHITE_TOL 24.
[10] The gain never adds contrast (``SIGMA_GAIN_MAX`` 1, POST_VERSION 10; Lirien's leather 2026-11-22: a 7.7 x gain
    over a plain answer). The [5] island split into a left half grey 100 and a right half grey 110, the item fabric
    half grey 60 / half grey 200 (its L* sigma ~30, the island's ~2: the old transfer multiplied the halves' gap ~15
    x). Now gain L* = 1 (a*, b*: sigma 0 on both sides, the floor 1 on the atlas -> 0 / 1 = 0); the halves' L* gap
    stays L*(110) - L*(100) = 46.11 - 42.37 = 3.74 (+-0.8: each half is rounded to uint8 once, one sRGB step is
    ~0.4 L* there); ``by`` "mean".
[11] Base onto base: the [5] island (200, 60, 60) with ``base`` = (item {lab [40, 30, 20], plain 0.3}, answer {lab
    [45, 35, 25], plain 0.9}) and the item fabric (150, 40, 40): the shift is item - answer = (-5, -5, -5), NOT the
    means' (which would land on (150, 40, 40)); the island's Lab = Lab(200, 60, 60) + (-5, -5, -5) (+-0.6 per
    channel after the uint8 round trip); ``by`` "base", ``de_before`` = |(-5, -5, -5)| = 8.66, ``de_after`` 0.0 (not clamped). With
    the item's ``plain`` 0.03 (< FABRIC_MIN_PLAIN 0.05: an all-over pattern) -> ``by`` "mean" as in [5].
[13] A motif keeps its colour (POST_VERSION 13; Liv's leaves 2026-12-25). Cloth (230, 222, 196) with a green block
    (90, 140, 70), the item's plain cloth uniform in the same cloth colour, both bases equal: shift 0; the item's sigma is
    0, so the gain on the cloth is 0 (the cloth is uniform, it stays), but the green lies > 24 from the cloth in a*b*
    (a* -31 / b* 32 against -1 / 13: 35) -> gain 1 -> unchanged. The gain over all pixels flattened it onto the mean.
[12] A thin island painted a hair too wide (``EDGE_CM`` 0.25; Ylva's narrow briefs 2026-12-24). A 400 x 20 strip (8 000 px)
    at 20 px/cm -> the free rim is 5 px, the spill zone starts at 20 px. Painted 2 px (1 mm) too wide all round:
    404 x 24 = 9 696 px -> iou 8 000 / 9 696 = 0.825 as before, iou_edge 1.0 -> passes. Painted 8 px (4 mm) too wide:
    416 x 36 = 14 976 px, of them 410 x 30 = 12 300 within the rim -> 2 676 px count -> iou_edge = 8 000 / 10 676 =
    0.749 -> rejected with "iou 0.75 < 0.90" (spill 0).
"""
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="smoke_cut_post_")
os.environ.setdefault("STORAGE_DIR", _TMP)
os.environ.setdefault("INSTANCE_DIR", _TMP)

from app.core import cut_texture_post as ctp  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILS.append(name)


def iou(a, b):
    return float((a & b).sum() / max(1, (a | b).sum()))


GREY = 190

# [1] register
mask = np.zeros((1024, 1024), bool)
mask[100:700, 100:500] = True
pic = np.full((1024, 1024, 3), 255, np.uint8)
pic[mask] = GREY
big = Image.fromarray(pic).resize((1072, 976), Image.NEAREST)
img_a, info_a = ctp.resample_register(big, mask)
iou_a = iou(ctp.foreground(img_a), mask)
check("[1a] answer at 1072x976 -> registered IoU >= 0.9835", info_a["registered"] and iou_a >= 0.9835,
      f"iou {iou_a:.4f}, info iou {info_a['iou']}")
check("[1a] image back in the mask frame", img_a.shape == (1024, 1024, 3) and img_a.dtype == np.uint8,
      str(img_a.shape))
small = np.full((1024, 1024, 3), 255, np.uint8)
small[109:691, 106:494] = GREY
before = iou(ctp.foreground(small), mask)
check("[1b] before registration IoU = 0.9409", abs(before - 0.9409) < 0.0005, f"{before:.4f}")
img_b, info_b = ctp.resample_register(Image.fromarray(small), mask)
iou_b = iou(ctp.foreground(img_b), mask)
sx, ox, sy, oy = info_b["map"]
check("[1b] after resample_register IoU >= 0.98", iou_b >= 0.98, f"{iou_b:.4f}")
check("[1b] map scales 0.97 +- 0.01", abs(sx - 0.97) <= 0.01 and abs(sy - 0.97) <= 0.01, f"{sx:.4f} {sy:.4f}")
check("[1b] info iou = measured IoU", abs(info_b["iou"] - iou_b) < 1e-3, f"{info_b['iou']} vs {iou_b:.4f}")

mask_c = np.zeros((1024, 1024), bool)
mask_c[100:400, 100:300] = True
mask_c[100:400, 400:600] = True
pic_c = np.full((1024, 1024, 3), 255, np.uint8)
yy, xx = np.mgrid[0:1024, 0:1024]
src = np.zeros((1024, 1024), bool)
xs_, ys_ = ((xx + 0.5) - 12) / 1.03, ((yy + 0.5) + 8) / 1.03
inside = (xs_ >= 0) & (xs_ < 1024) & (ys_ >= 0) & (ys_ < 1024)
src[inside] = mask_c[np.floor(ys_[inside]).astype(int), np.floor(xs_[inside]).astype(int)]
pic_c[src] = GREY
pic_c[450:470, 330:350] = GREY
img_c, info_c = ctp.resample_register(Image.fromarray(pic_c), mask_c)
check("[1c] the blob is dropped before the box fit (strays 0.0033, box IoU >= 0.99)",
      info_c["strays"] == 0.0033 and info_c["box_iou"] >= 0.99, str(info_c))
check("[1c] registered IoU >= 0.97 despite the stray blob", info_c["iou"] >= 0.97, str(info_c))
check("[1c] map scales 1.03 +- 0.01", abs(info_c["map"][0] - 1.03) <= 0.01 and abs(info_c["map"][2] - 1.03) <= 0.01,
      str(info_c["map"]))

# [2] gate coverage
labels = np.zeros((300, 300), np.uint8)
labels[50:150, 20:120] = 1
labels[50:150, 180:280] = 2
m2 = labels > 0
out2 = np.full((300, 300, 3), 255, np.uint8)
out2[labels == 1] = GREY
ok2, met2, why2 = ctp.gate(out2, m2, labels, 10.0)
check("[2] one of two islands -> coverage 0.50, rejected", (not ok2) and abs(met2["coverage"] - 0.5) < 1e-6,
      str(met2))
check("[2] reason text", why2 == "coverage 0.50 < 0.97", repr(why2))

# [3] gate spill
lab3 = np.zeros((800, 700), np.uint8)
lab3[100:700, 100:500] = 1
m3 = lab3 > 0
for width, want_ok, want_spill in ((20, True, 0.025), (30, False, 0.05)):
    out3 = np.full((800, 700, 3), 255, np.uint8)
    out3[m3] = GREY
    out3[100:700, 500:500 + width] = GREY
    ok3, met3, why3 = ctp.gate(out3, m3, lab3, 10.0)
    check(f"[3] strip {width} px -> spill {want_spill}", abs(met3["spill"] - want_spill) < 1e-6
          and ok3 is want_ok, f"{met3}, {why3!r}")
    if not want_ok:
        check("[3] reason text", why3 == "spill 0.05 > 0.03", repr(why3))
    else:
        check("[3] passing gate has an empty reason", why3 == "", repr(why3))

# [4] bleed
m4 = np.zeros((200, 200), bool)
m4[40:90, 50:150] = True
img4 = np.full((200, 200, 3), 255, np.uint8)
img4[40:90, 50:150] = (30, 30, 220)
img4[40:90, 50] = (220, 30, 30)
b4 = ctp.cut_and_bleed(img4, m4, 4, erode_px=0)
filled = (b4 != 255).any(-1)
check("[4] bleed 4 -> 6264 filled px", int(filled.sum()) == 6264, str(int(filled.sum())))
check("[4] filled area is the grown rectangle", bool(filled[36:94, 46:154].all()), "")
check("[4] left bleed mirrors the interior: blue", bool((b4[45:85, 46:50] == (30, 30, 220)).all()), str(b4[60, 46]))
check("[4] right bleed = blue edge colour", bool((b4[45:85, 150:154] == (30, 30, 220)).all()), str(b4[60, 152]))
check("[4] inside unchanged", bool((b4[40:90, 50:150] == img4[40:90, 50:150]).all()), "")
b4e = ctp.cut_and_bleed(img4, m4, 4, erode_px=3)
filled_e = (b4e != 255).any(-1)
check("[4] erode 3 + bleed 4 -> still 6264 filled px", int(filled_e.sum()) == 6264, str(int(filled_e.sum())))
check("[4] erode 3: the eroded red column is regrown blue", bool((b4e[45:85, 46:54] == (30, 30, 220)).all()),
      str(b4e[60, 50]))

# [4b] mirror
img4b = np.full((200, 200, 3), 255, np.uint8)
img4b[40:90, 50:150, 0] = np.arange(50, 150, dtype=np.uint8)[None, :]
img4b[40:90, 50:150, 1:] = 0
b4b = ctp.cut_and_bleed(img4b, m4, 4, erode_px=0)
check("[4b] left bleed: R = 50 + k at col 50 - k", [int(b4b[60, 50 - k, 0]) for k in range(1, 5)] == [51, 52, 53, 54],
      str([int(b4b[60, 50 - k, 0]) for k in range(1, 5)]))
check("[4b] right bleed: R = 149 - k at col 149 + k",
      [int(b4b[60, 149 + k, 0]) for k in range(1, 5)] == [148, 147, 146, 145],
      str([int(b4b[60, 149 + k, 0]) for k in range(1, 5)]))

# [5] colour match
item = np.zeros((96, 96, 4), np.uint8)
item[..., :3] = 255
item[..., 3] = 255
item[16:80, 16:80, :3] = (150, 40, 40)
m5 = np.zeros((128, 128), bool)
m5[20:100, 30:90] = True
img5 = np.full((128, 128, 3), 255, np.uint8)
img5[m5] = (200, 60, 60)
out5, inf5 = ctp.colour_match(img5, m5, item, matte=None)
diff = np.abs(out5[m5].astype(int) - np.array([150, 40, 40])).max()
check("[5] island becomes (150,40,40) +-1", diff <= 1, f"max diff {diff}, {out5[m5][0]}")
check("[5] de_before 16.53", abs(inf5["de_before"] - 16.53) <= 0.05, str(inf5))
check("[5] de_after <= 0.5, not clamped", inf5["de_after"] <= 0.5 and inf5["clamped"] is False, str(inf5))
check("[5] no NaN", not any(isinstance(v, float) and np.isnan(v) for v in inf5.values()), str(inf5))
check("[5] outside the mask unchanged", bool((out5[~m5] == 255).all()), "")

# [5b] empty answer
white = Image.new("RGB", (1072, 976), (255, 255, 255))
img_w, inf_w = ctp.resample_register(white, mask)
check("[5b] empty answer -> registered False, iou 0.0", inf_w["registered"] is False and inf_w["iou"] == 0.0,
      str(inf_w))
okw, metw, whyw = ctp.gate(img_w, mask, mask.astype(np.uint8), 19.59)
check("[5b] gate rejects 'coverage 0.00 < 0.97'", (not okw) and whyw == "coverage 0.00 < 0.97", repr(whyw))

# [6] dE anchor
L128 = ctp.srgb_to_lab(np.array([128, 128, 128], float))
check("[6] L*(grey 128) = 53.59, a* = b* = 0", abs(L128[0] - 53.59) <= 0.01 and abs(L128[1]) < 1e-3
      and abs(L128[2]) < 1e-3, str(L128))
de6 = ctp.delta_e((255, 255, 255), (128, 128, 128))
check("[6] dE(white, grey128) = 46.41", abs(de6 - 46.41) <= 0.05, f"{de6:.3f}")

# [7] clamp
item7 = item.copy()
item7[16:80, 16:80, :3] = (20, 20, 20)
img7 = np.full((128, 128, 3), 255, np.uint8)
img7[m5] = (250, 250, 250)
out7, inf7 = ctp.colour_match(img7, m5, item7, matte=None)
L7 = ctp.srgb_to_lab(out7[m5].astype(float))[:, 0].mean()
want7 = ctp.srgb_to_lab(np.array([250, 250, 250], float))[0] - 25.0
check("[7] clamped", inf7["clamped"] is True, str(inf7))
check("[7] island L* = L*(250) - 25", abs(L7 - want7) <= 0.5, f"{L7:.2f} vs {want7:.2f}")

# [8] seam continuity
atlas = np.full((200, 200, 3), 255, np.uint8)
atlas[:, :100] = (200, 60, 60)
atlas[100:, 100:] = 128
seams = [{"seam": 0, "a": "front", "uv_a_px": [10.5 + k, 20.5], "b": "back", "uv_b_px": [60.5, 30.5 + k]}
         for k in range(3)]
seams += [{"seam": 1, "a": "front", "uv_a_px": [150.5, 20.5 + k], "b": "back", "uv_b_px": [150.5, 150.5 + k]}
          for k in range(3)]
sc = ctp.seam_continuity(atlas, seams)
check("[8] seam 0 median 0.0", abs(sc["per_seam"]["0"]) < 1e-6, str(sc))
check("[8] seam 1 median 46.41", abs(sc["per_seam"]["1"] - 46.41) <= 0.05, str(sc))
check("[8] overall median 23.21", abs(sc["median"] - 23.21) <= 0.05 and sc["pairs"] == 6, str(sc))
check("[8] no seams -> median None", ctp.seam_continuity(atlas, [])["median"] is None, "")

# [9] the answer's own foreground threshold
m9 = np.zeros((400, 400), bool)
m9[100:300, 100:300] = True
lab9 = m9.astype(np.uint8)
a9 = np.full((400, 400, 3), 255, np.uint8)
a9[m9] = (248, 244, 238)
check("[9a] clean white background -> tol 8", ctp.answer_white_tol(a9, m9) == 8, str(ctp.answer_white_tol(a9, m9)))
ok9, met9, _ = ctp.gate(a9, m9, lab9, 10.0, 8)
ok9o, met9o, _ = ctp.gate(a9, m9, lab9, 10.0)
check("[9a] light cream: coverage 1.00 with tol 8, 0.00 with the fixed 24",
      ok9 and met9["coverage"] == 1.0 and met9o["coverage"] == 0.0, f"{met9['coverage']} / {met9o['coverage']}")
reg9, info9 = ctp.resample_register(Image.fromarray(a9), m9)
check("[9a] resample_register: white_tol 8, IoU 1.0", info9.get("white_tol") == 8 and info9.get("iou") == 1.0,
      str({k: info9.get(k) for k in ("white_tol", "iou")}))
b9 = a9.copy()
b9[0:6, :] = 225
check("[9b] a 2.19 % grey band in the background -> tol 24", ctp.answer_white_tol(b9, m9) == 24,
      str(ctp.answer_white_tol(b9, m9)))
check("[9c] no background -> WHITE_TOL", ctp.answer_white_tol(a9, np.ones((400, 400), bool)) == ctp.WHITE_TOL)

# [10] the gain never adds contrast
img10 = img5.copy()
img10[20:100, 30:60] = (100, 100, 100)
img10[20:100, 60:90] = (110, 110, 110)
item10 = item.copy()
item10[16:80, 16:48, :3] = (60, 60, 60)
item10[16:80, 48:80, :3] = (200, 200, 200)
out10, inf10 = ctp.colour_match(img10, m5, item10, matte=None)
gap10 = ctp.srgb_to_lab(out10[60, 70].astype(float))[0] - ctp.srgb_to_lab(out10[60, 40].astype(float))[0]
check("[10] L* gap of the halves kept 3.74 +-0.8", abs(gap10 - 3.74) <= 0.8, f"{gap10:.2f}")
check("[10] gain [1, 0, 0], by mean", inf10["gain"] == [1.0, 0.0, 0.0] and inf10["by"] == "mean", str(inf10))
check("[10] SIGMA_GAIN_MAX 1.0", ctp.SIGMA_GAIN_MAX == 1.0, str(ctp.SIGMA_GAIN_MAX))

# [11] base onto base
base_i, base_a = {"lab": [40.0, 30.0, 20.0], "plain": 0.3}, {"lab": [45.0, 35.0, 25.0], "plain": 0.9}
out11, inf11 = ctp.colour_match(img5, m5, item, matte=None, base=(base_i, base_a))
got11 = ctp.srgb_to_lab(out11[60, 60].astype(float))
want11 = ctp.srgb_to_lab(np.array([200, 60, 60], float)) - 5.0
check("[11] island = Lab(200,60,60) - 5 per channel (+-0.6)", bool(np.all(np.abs(got11 - want11) <= 0.6)),
      f"{got11} vs {want11}")
# [13] a motif keeps its colour under a base-onto-base match
img13 = np.full((200, 200, 3), 255, np.uint8)
m13 = np.zeros((200, 200), bool)
m13[20:180, 20:180] = True
img13[20:180, 20:180] = (230, 222, 196)
img13[80:120, 60:140] = (90, 140, 70)
base13 = {"lab": list(ctp.srgb_to_lab(np.array([230, 222, 196], float))), "plain": 0.5}
out13, inf13 = ctp.colour_match(img13, m13, None, matte=None, base=(base13, base13),
                                fabric=np.tile(np.array([[230, 222, 196]], np.uint8), (500, 1)))
check("[13] equal bases: the green motif and the cloth stay (+-1)",
      bool((np.abs(out13[100, 100].astype(int) - (90, 140, 70)) <= 1).all()
           and (np.abs(out13[40, 40].astype(int) - (230, 222, 196)) <= 1).all()), f"{out13[100, 100]} {out13[40, 40]}")
check("[11] by base, de_before 8.66, de_after 0", inf11["by"] == "base" and abs(inf11["de_before"] - 8.66) <= 0.01
      and inf11["de_after"] == 0.0, str(inf11))
_, inf11b = ctp.colour_match(img5, m5, item, matte=None, base=({**base_i, "plain": 0.03}, base_a))
check("[11] an all-over item (plain 0.03) -> by mean, de_before 16.53", inf11b["by"] == "mean"
      and abs(inf11b["de_before"] - 16.53) <= 0.05, str(inf11b))

# [12] a thin island painted a hair too wide
m12 = np.zeros((500, 500), bool)
m12[240:260, 50:450] = True
for grow, want_ok, want_iou, want_edge, want_why in ((2, True, 0.825, 1.0, ""), (8, False, 0.534, 0.749, "iou 0.75 < 0.90")):
    a12 = np.full((500, 500, 3), 255, np.uint8)
    a12[240 - grow:260 + grow, 50 - grow:450 + grow] = GREY
    ok12, met12, why12 = ctp.gate(a12, m12, m12.astype(np.uint8), 20.0)
    check(f"[12] {grow} px too wide -> {'passes' if want_ok else want_why}", ok12 is want_ok and why12 == want_why
          and abs(met12["iou"] - want_iou) <= 0.001 and abs(met12["iou_edge"] - want_edge) <= 0.001
          and met12["spill"] == 0.0, f"{why12!r} {met12}")

print()
if FAILS:
    print(f"{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1)
print("ALL PASS")
