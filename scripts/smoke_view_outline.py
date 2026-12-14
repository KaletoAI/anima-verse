"""Smoke: the outline gate of a piece-only view (``garment_template_views.outline_check``).

Usage:
    ./.venv/bin/python scripts/smoke_view_outline.py

No server, no world DB, no image job. ``outline_check`` does not exist at 7b54e0442 (a non-sheer view was judged on
"a piece was cut out" alone; Ragna's dress back came back as a tilted front crop and was used for her cut texture).

Hand-derived (masks on a 100 x 100 grid; OUTLINE_SIDE 96; limits IoU 0.5, tilt 20 degrees from ecc 0.3):
[O1] item = a 20 wide x 60 tall rectangle, view = the same -> IoU 1.0, tilt 0, ok.
     Item ecc: pixel variances (n^2 - 1) / 12 = 33.25 (x) and 299.92 (y) -> (299.92 - 33.25) / 333.17 = 0.800.
[O2] view = 60 wide x 20 tall: outlines 32 x 96 and 96 x 32, centred -> overlap 32 x 32 = 1024, union
     3072 + 3072 - 1024 = 5120 -> IoU 0.2; axes 90 degrees apart -> tilt 90 -> refused for both.
[O3] item = an L (a 20 x 60 bar, a 40 x 20 foot to the RIGHT at its bottom), view = the L mirrored (foot to the
     left) -> the mirrored comparison gives IoU 1.0, ok.
[O4] item = the 20 x 60 bar, view = the bar rotated 30 degrees about its centre -> tilt within 28..32, refused
     ("tilted"); a round item (a 40 x 40 square, ecc 0) with the same rotated bar as view is not judged on tilt.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILS = []


def check(label, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + label + ("" if ok else f" — {detail}"))
    if not ok:
        FAILS.append(label)


def main() -> int:
    import numpy as np
    from app.core.garment_template_views import outline_check

    def rect(x0, y0, w, h):
        m = np.zeros((100, 100), bool)
        m[y0:y0 + h, x0:x0 + w] = True
        return m

    bar = rect(40, 20, 20, 60)
    r = outline_check(bar, bar)
    check("[O1] same", r["ok"] and r["iou"] == 1.0 and r["tilt_deg"] == 0.0 and abs(r["item_ecc"] - 0.8) < 0.001,
          repr(r))
    r = outline_check(rect(20, 40, 60, 20), bar)
    check("[O2] turned", not r["ok"] and r["iou"] == 0.2 and r["tilt_deg"] == 90.0 and len(r["reasons"]) == 2,
          repr(r))
    ell = rect(30, 20, 20, 60) | rect(50, 60, 40, 20)
    mirrored = ell[:, ::-1]
    r = outline_check(mirrored, ell)
    check("[O3] mirrored", r["ok"] and r["iou"] == 1.0, repr(r))
    ys, xs = np.mgrid[0:100, 0:100]
    a = np.radians(30.0)
    u = (xs - 49.5) * np.cos(a) + (ys - 49.5) * np.sin(a)
    v = -(xs - 49.5) * np.sin(a) + (ys - 49.5) * np.cos(a)
    turned = (np.abs(u) <= 10) & (np.abs(v) <= 30)
    r = outline_check(turned, bar)
    check("[O4] tilted 30", not r["ok"] and 28 <= r["tilt_deg"] <= 32
          and any(x.startswith("tilted") for x in r["reasons"]), repr(r))
    r = outline_check(turned, rect(30, 30, 40, 40))
    check("[O4] round item: no tilt judged", not any(x.startswith("tilted") for x in r["reasons"]), repr(r))
    print("FAIL: " + ", ".join(FAILS) if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
