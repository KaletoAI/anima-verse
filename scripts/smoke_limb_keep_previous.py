"""A refit no worse than the accepted fit it replaces passes the limb gate (``garment_source.no_worse_than``).

Usage: ./.venv/bin/python scripts/smoke_limb_keep_previous.py

Expected numbers, by hand from the rule (``LIMB_KEEP_EPS`` = 0.01):
- Glut's thigh boots 2026-12-13: source left thigh 0.0002, accepted fit 0.0997, refit 0.101. ``limb_gate`` refuses
  (0.101 - 0.0002 = 0.1008 > 0.10); against the accepted fit 0.101 - 0.0997 = 0.0013 <= 0.01, so it passes.
- The same refit at 0.115: 0.115 - 0.0997 = 0.0153 > 0.01, so it is refused.
- A previous fit without a number for the refused segment (None) never lets the refit pass.
- No previous fit at all (None): refused.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.garment_source import LIMB_KEEP_EPS, limb_gate, no_worse_than  # noqa: E402

failures = []


def check(cond, label):
    print(("OK   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


source = {"left_leg": {"off": [0.0002, 0.0138]}, "right_leg": {"off": [0.0, 0.0027]}}
previous = {"left_leg": {"off": [0.0997, 0.0416]}, "right_leg": {"off": [0.0021, 0.0211]}}

check(LIMB_KEEP_EPS == 0.01, "LIMB_KEEP_EPS is 0.01")
gate = limb_gate({"left_leg": {"off": [0.101, 0.0415]}, "right_leg": {"off": [0.0022, 0.0211]}}, source)
check(not gate["ok"] and gate["failing"] == [["left_leg", 0]], "limb_gate refuses the left thigh (0.1008 > 0.10)")
check(no_worse_than(gate, previous), "0.101 against the accepted 0.0997 passes (+0.0013)")

worse = limb_gate({"left_leg": {"off": [0.115, 0.0415]}, "right_leg": {"off": [0.0022, 0.0211]}}, source)
check(not no_worse_than(worse, previous), "0.115 against the accepted 0.0997 is refused (+0.0153)")

check(not no_worse_than(gate, {"left_leg": {"off": [None, 0.04]}}), "a previous fit without the segment's number never passes")
check(not no_worse_than(gate, None), "without a previous fit the refusal stands")
check(not no_worse_than({"ok": True, "failing": []}, previous), "a gate that refused nothing is not 'kept'")

if failures:
    print(f"FAILED: {len(failures)}")
    sys.exit(1)
print("ALL OK")
