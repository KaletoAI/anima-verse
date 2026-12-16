#!/usr/bin/env python3
"""Smoke: the strand record version is ONE number in three places.

Usage:  ./.venv/bin/python scripts/smoke_strand_record_version.py      (no server, no world, no storage)

WHY
---
A client uses a strand record only when its ``version`` equals the version the client reads; any other record
is dropped and the hair stays on its skin — silently, by design (an old client must not misread a new record).
So a version bump on the server alone switches the hair simulation off everywhere, with no error anywhere:
d04577af9 (2026-12-12) raised ``hair_strands.RECORD_VERSION`` to 3 while both clients still read 2, and no
HairDeck, HAAR or SAFE-Hair hair moved until 2026-12-16.

THE EXPECTATION, BY HAND
------------------------
``docs/schnittstellen-3d.md`` "Hair strands" documents record v3 (``{"version": 3, …``). Hence:
  [1] app/core/hair_strands.py                    RECORD_VERSION == 3
  [2] packages/scene-render/src/hairSimMath.ts    export const STRAND_RECORD_VERSION = 3
  [3] native/Core/Figures/StrandSim.cs            public const int RecordVersion = 3;
  [4] the document's JSON sample says "version": 3
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

EXPECTED = 3


def _one(path: str, pattern: str) -> int:
    hits = re.findall(pattern, (REPO / path).read_text(encoding="utf-8"), flags=re.M)
    if len(hits) != 1:
        raise AssertionError(f"{path}: {len(hits)} matches of {pattern!r}, expected exactly 1")
    return int(hits[0])


def main() -> int:
    from app.core import hair_strands
    found = {
        "[1] app/core/hair_strands.py RECORD_VERSION": int(hair_strands.RECORD_VERSION),
        "[2] hairSimMath.ts STRAND_RECORD_VERSION": _one("packages/scene-render/src/hairSimMath.ts",
                                                         r"^export const STRAND_RECORD_VERSION = (\d+)$"),
        "[3] StrandSim.cs RecordVersion": _one("native/Core/Figures/StrandSim.cs",
                                               r"^\s*public const int RecordVersion = (\d+);"),
        "[4] docs/schnittstellen-3d.md record sample": _one(
            "docs/schnittstellen-3d.md", r'^\{"version": (\d+), "item_id", "fsig", "mode": "hairdeck" \| "haar"'),
    }
    bad = 0
    for name, value in found.items():
        ok = value == EXPECTED
        bad += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name} == {EXPECTED}" + ("" if ok else f"   [got {value}]"))
    print("PASS: one strand record version everywhere" if not bad else f"FAILED: {bad} of {len(found)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
