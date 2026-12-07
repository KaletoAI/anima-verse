"""The template dialog's preview draws a cape from the builder's numbers (``garment_preview._cape``,
``garment_template.cape_front_half_w``), not as a top.

Usage: ./.venv/bin/python scripts/smoke_cape_preview.py   (no server, no world, no files)

Before: a cape fell through ``shapes`` to the top / skirt outline (``gt.outline``) with a "fit 0.30" mark — a cape
has no fit. Hand-derived on the measures M of ``smoke_preview_sweetheart_a231.py`` (shoulder_y 1.40, shoulder_w 0.40,
neck_y 1.47, neck_c 0.33, arm_len 0.50, arm_c [[0.05, 0.30], [0.97, 0.16]], wrist_c 0.16, band_c 0.86, waist 1.05 /
0.70, hip 0.90 / 0.96, torso rows 0.68 .. 1.40 at 0.80) and the test registration px = (x * 1000, (2 - y) * 1000).

Cape length 0.55, sweep 0.75 (``cape_spec``): top_y = 1.40 + SHOULDER_TOP_M 0.045 = 1.445, hem_y = 1.445 - 0.55 =
0.895, neck_r = 0.33 / (2 pi) + NECK_CLEAR_M 0.012 = 0.064521.
* the neck point (x0 + neck_r, neck_y) -> px (64.521, 530).
* station 0 (y = top_y 1.445): drop = max(0, 1.40 - 1.445) = 0 -> along 0 -> x_arm = (0.40 - 0.08) / 2 = 0.16; the arm
  girth at share 0 is the first sample 0.30 -> r_arm = 0.30 / (2 pi) + CAPE_ROW_CLEAR_M 0.02 = 0.067746; torso: band_c
  0.86 only (no row at or above 1.445) -> r_torso = 0.156873; half width max(0.156873, 0.227746) = 0.227746 (> half
  the shoulders 0.20) -> px (227.746, 555).
* station 8 (y = hem_y 0.895): drop 0.505 -> along = min(0.50 + CAPE_HAND_LEN_M 0.08, 0.505 / sin 72deg 0.951057 =
  0.530988) = 0.530988 >= arm_len -> wrist_c 0.16 -> r_arm = 0.045465; x_arm = 0.16 + 0.530988 x cos 72deg 0.309017
  = 0.324085; r_torso = hip_c 0.96 / (2 pi) + 0.02 = 0.172789 -> half width 0.369550 -> px (369.550, 1105).
* the sides widen downward (the hull's running maximum): every station's half width >= the one above.
* the open front: a cut (0, 530) -> (+-FRONT_GAP 0.02 / 2 = 0.01 -> px +-10, 1105).
* marks: "55 cm" (the length), "sweep 0.75", the fabric "flowing"; no "fit" mark.
* a short cape (0.15 m, sweep 0.5) is raised by ``cape_spec`` to clear the arms: its sweep mark reads
  "sweep 0.50 → <the raised sweep, 2 decimals> (clears the arms)".
* a collar layer (cape 0.90, sweep 0.75, collar 0.30; ``cape_spec``: collar hem_y = 1.445 - 0.30 = 1.145, neck_r =
  0.064521 + CAPE_COLLAR_GAP_M 0.012 = 0.076521): two "collar" fills either side of the open front, the right one
  (0, 530) -> (76.521, 530) -> station 0 at top_y: the cape's 0.227746 + 0.012 = 0.239746 -> (239.746, 555) ...
  station 8 at 1.145: drop 0.255 -> along = 0.255 / 0.951057 = 0.268123 (< arm_len) -> the arm girth at share
  0.536246 between (0.05, 0.30) and (0.97, 0.16) = 0.226006 -> r_arm = 0.055970, x_arm = 0.16 + 0.268123 x 0.309017
  = 0.242855 -> 0.298825; torso band_c 0.86 (rows above 1.145 at 0.80) -> 0.156873; + 0.012 = 0.310825 ->
  (310.825, 855) -> the front gap at its hem 0.01 x 0.30 / 0.90 = 0.003333 -> (3.333, 855); the left one mirrored;
  a mark "collar 30 cm".
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="cape-preview-smoke-")
os.environ.setdefault("STORAGE_DIR", _tmp)
os.environ.setdefault("INSTANCE_DIR", _tmp)
from app.core import paths  # noqa: E402

paths.init(_tmp)
from app.core import garment_preview as gp  # noqa: E402
from app.core import garment_template as gt  # noqa: E402

FAILS = []


def check(name, got, want, tol=1e-3):
    if isinstance(want, (list, tuple)) and all(isinstance(w, (int, float)) for w in want):
        ok = len(got) == len(want) and all(abs(a - b) <= tol for a, b in zip(got, want))
    elif isinstance(want, (int, float)) and not isinstance(want, bool):
        ok = abs(got - want) <= tol
    else:
        ok = got == want
    print(("ok  " if ok else "FAIL"), name, got, "want", want)
    if not ok:
        FAILS.append(name)


M = {"height": 1.70, "floor_y": 0.0, "waist_y": 1.05, "waist_c": 0.70, "hip_y": 0.90, "hip_c": 0.96,
     "band_y": 1.275, "band_c": 0.86, "shoulder_y": 1.40, "shoulder_w": 0.40, "neck_y": 1.47, "neck_c": 0.33,
     "arm_len": 0.50, "arm_c": [[0.05, 0.30], [0.97, 0.16]], "upper_arm_c": 0.28, "wrist_c": 0.16,
     "torso": [[round(0.68 + 0.02 * i, 3), 0.80] for i in range(37)],
     "joints": {"leftarm": [0.16, 1.40, 0.0], "rightarm": [-0.16, 1.40, 0.0], "neck": [0.0, 1.47, 0.0],
                "spine2": [0.0, 1.25, 0.0], "leftupleg": [0.09, 0.86, 0.0]}}


class Reg:
    x0 = 0.0
    exact = True

    def px(self, x, y):
        return [x * 1000.0, (2.0 - y) * 1000.0]

    def body_half(self, y, cap_m):
        return 0.17, 0.17

    def joint_arm_axis(self, side):
        return (side * 0.16, 1.40), (float(side), 0.0)


params = gt.validate_params({"kind": "cape", "length_m": 0.55, "cape_sweep": 0.75, "fabric": "flowing"})[0]
drawn = gp.shapes(params, M, Reg())
by_role = {s["role"]: s for s in drawn["shapes"]}
check("roles", sorted(by_role), ["body", "front"])
body = by_role["body"]["points"]
check("body is a fill", by_role["body"]["kind"], "fill")
check("neck point", body[0], (64.521, 530.0))
check("station 0 (shoulder top)", body[1], (227.746, 555.0))
check("station 8 (hem corner)", body[1 + gp.CAPE_STATIONS], (369.550, 1105.0))
right = body[1:2 + gp.CAPE_STATIONS]
check("sides widen downward", all(b[0] >= a[0] - 1e-9 for a, b in zip(right, right[1:])), True)
check("left side mirrors the right", body[-1], (-64.521, 530.0))
check("front cut", by_role["front"]["kind"], "cut")
check("front cut points", [c for q in by_role["front"]["points"] for c in q], (0.0, 530.0, 10.0, 1105.0, -10.0, 1105.0))
texts = [m["text"] for m in drawn["marks"]]
check("marks", texts, ["55 cm", "sweep 0.75", "flowing"])
check("no fit mark", any(t.startswith("fit") for t in texts), False)

short = gt.validate_params({"kind": "cape", "length_m": 0.15, "cape_sweep": 0.5})[0]
raised = gt.cape_spec(short, M)["cape"]
check("the short cape is raised", bool(raised.get("sweep_raised")) and raised["sweep"] > 0.5, True)
check("raised sweep mark", [m["text"] for m in gp.shapes(short, M, Reg())["marks"]][1],
      f"sweep 0.50 → {raised['sweep']:.2f} (clears the arms)")

collared = gt.validate_params({"kind": "cape", "length_m": 0.90, "cape_sweep": 0.75, "cape_collar_m": 0.30})[0]
drawn_c = gp.shapes(collared, M, Reg())
halves = [s_["points"] for s_ in drawn_c["shapes"] if s_["role"] == "collar"]
check("two collar fills", [s_["kind"] for s_ in drawn_c["shapes"] if s_["role"] == "collar"], ["fill", "fill"])
right_c = halves[0]
check("collar centre at the neck", right_c[0], (0.0, 530.0))
check("collar neck ring", right_c[1], (76.521, 530.0))
check("collar station 0", right_c[2], (239.746, 555.0))
check("collar station 8", right_c[2 + gp.CAPE_STATIONS], (310.825, 855.0))
check("collar hem at the front gap", right_c[-1], (3.333, 855.0))
check("the left half mirrors the right", [[-x, y] for x, y in halves[1]], right_c)
check("collar mark", "collar 30 cm" in [m_["text"] for m_ in drawn_c["marks"]], True)
check("no collar without cape_collar_m", [s_["role"] for s_ in drawn["shapes"]].count("collar"), 0)

print("FAILED:" if FAILS else "all passed", FAILS or "")
sys.exit(1 if FAILS else 0)
