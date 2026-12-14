"""Smoke: a covered extension part pressed flat under cloth (``drape_collider.flatten``,
``app/blender/scripts/_part_press.press_flat``) and the declaration that asks for it.

Usage:
    ./.venv/bin/python scripts/smoke_part_press.py

No Blender, no server, no world DB. ``_part_press`` does not exist at c959a64fb. Dario's trousers (2026-12-14): the part
under them stood 12 cm forward and hung 3 cm below the crotch; the drape reproduced the shape in the cloth, and the
seat bridge tore the fork at the crotch (stretch 1056 at flatten 0.3 without the floor, 1.0 with it).

Hand-derived (drape world: z up, the figure faces -y; ATTACH_BAND_M = 0.01):
  P = (0, -.04, .90), (0, -.10, .95), (0, -.16, .83), (.01, -.045, .92); flatten 0.3.
  back = max y = -.04; attach patch y > -.05 -> P0, P3 -> floor = min(.90, .92) = .90.
  y' = -.04 + (y + .04) * .3 -> -.04, -.058, -.076, -.0415; z' = max(z, .90) -> .90, .95, .90, .92.
[P1] the four points as above (x unchanged).
[P2] flatten 1.0 -> unchanged (also no floor: P2 keeps z .83).
[P3] no points -> shape (0, 3).
[R1] RigSpec drape_collider {inflate .003, flatten .3} -> {inflate .003, radius None, flatten .3};
     {inflate .003} -> flatten 1.0; flatten .05 (< .1) and 1.5 (> 1) and "x" rejected.
[T1] body_token([{group g, inflate .003, radius None, flatten .3}]) -> "body:g:0.003:-:0.3:v2".
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "blender" / "scripts"))
FAILS = []


def check(label, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + label + ("" if ok else f" — {detail}"))
    if not ok:
        FAILS.append(label)


def close(a, b, tol=1e-9):
    import numpy as np
    a, b = np.asarray(a, float), np.asarray(b, float)
    return a.shape == b.shape and bool(np.all(np.abs(a - b) <= tol))


def main() -> int:
    import numpy as np
    from _part_press import press_flat
    from app.core.garment_template import body_token
    from app.plugins.registry import RigSpec

    pts = [(0, -.04, .90), (0, -.10, .95), (0, -.16, .83), (.01, -.045, .92)]
    want = [(0, -.04, .90), (0, -.058, .95), (0, -.076, .90), (.01, -.0415, .92)]
    got = press_flat(pts, 0.3)
    check("[P1] pressed", close(got, want), repr(got.tolist()))
    check("[P2] flatten 1 unchanged", close(press_flat(pts, 1.0), pts))
    check("[P3] no points", press_flat([], 0.3).shape == (0, 3))

    rig = {"id": "g", "op": "attached_part_bone", "chains": [[{"bone": "mixamorig:G", "parent": "Hips"}]]}
    parsed = RigSpec.parse({**rig, "drape_collider": {"inflate": 0.003, "flatten": 0.3}}, covered_by=["bottom"])
    check("[R1] flatten parsed", parsed.drape_collider == {"inflate": 0.003, "radius": None, "flatten": 0.3},
          repr(parsed.drape_collider))
    plain = RigSpec.parse({**rig, "drape_collider": {"inflate": 0.003}}, covered_by=["bottom"])
    check("[R1] flatten default 1", plain.drape_collider == {"inflate": 0.003, "radius": None, "flatten": 1.0},
          repr(plain.drape_collider))
    for bad in (0.05, 1.5, "x"):
        try:
            RigSpec.parse({**rig, "drape_collider": {"inflate": 0.003, "flatten": bad}}, covered_by=["bottom"])
            check(f"[R1] flatten {bad!r} rejected", False, "parsed")
        except ValueError:
            check(f"[R1] flatten {bad!r} rejected", True)

    token = body_token([{"group": "g", "inflate": 0.003, "radius": None, "flatten": 0.3}])
    check("[T1] token", token == "body:g:0.003:-:0.3:v2", repr(token))
    print("FAIL: " + ", ".join(FAILS) if FAILS else "all checks passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
