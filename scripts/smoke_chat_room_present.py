#!/usr/bin/env python3
"""Smoke run for who counts as present in a room chat turn.

Pure: no world content, no LLM. Exercised is
``chat_engine._room_present_characters(character_name, room_stream)``, with
``perception.addressable_for`` patched. The responder is "Rosi".

Rule (from the helper's contract):
  a. speakers = row speaker or meta.speaker, not the responder, not the
     storyteller, deduplicated, stream order
  b. addressable_for raises -> speakers
  c. addressable_for non-empty -> that list without the responder,
     deduplicated, its own order (silent people count, people who left do not)
  d. addressable_for empty -> speakers

Expected, by hand:
  [1] stream Kai, <storyteller>, Rosi; roster [Kai, Liesa]   -> [Kai, Liesa]   (c: Liesa silent but present)
  [2] stream Kai, Karl; roster [Kai]                         -> [Kai]          (c: Karl left)
  [3] roster raises RuntimeError; stream Kai, Karl           -> [Kai, Karl]    (b)
  [4] roster []; stream Kai                                  -> [Kai]          (d)
  [5] roster [Rosi, Kai, Kai]; stream Kai                    -> [Kai]          (c: self + duplicate dropped)
  [6] roster []; speaker only in meta.speaker "Kai"          -> [Kai]          (a + d)

Usage:  ./.venv/bin/python scripts/smoke_chat_room_present.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="room-present-clips-")
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="room-present-storage-")
os.environ["INSTANCE_DIR"] = tempfile.mkdtemp(prefix="room-present-instance-")

from app.core import paths  # noqa: E402

paths.init(os.environ["STORAGE_DIR"])

from app.core import perception  # noqa: E402
from app.core.chat_engine import _room_present_characters  # noqa: E402
from app.core.perception import STORYTELLER_SPEAKER  # noqa: E402

RESPONDER = "Rosi"
FAILURES = []


def row(speaker=None, meta_speaker=None):
    """One perception row as the room stream delivers it."""
    r = {"content": "Hallo", "meta": {}}
    if speaker is not None:
        r["speaker"] = speaker
    if meta_speaker is not None:
        r["meta"]["speaker"] = meta_speaker
    return r


def run(name, stream, roster, expected):
    """Patch the roster, call the helper, compare."""
    def fake(character_name):
        assert character_name == RESPONDER, character_name
        if isinstance(roster, Exception):
            raise roster
        return list(roster)
    original = perception.addressable_for
    perception.addressable_for = fake
    try:
        actual = _room_present_characters(RESPONDER, stream)
    finally:
        perception.addressable_for = original
    ok = actual == expected
    print(f"  {'PASS' if ok else 'FAIL'} {name}: {actual!r}" + ("" if ok else f" != {expected!r}"))
    if not ok:
        FAILURES.append(name)


run("[1] silent person present",
    [row("Kai"), row(STORYTELLER_SPEAKER), row(RESPONDER)], ["Kai", "Liesa"], ["Kai", "Liesa"])
run("[2] speaker who left is gone",
    [row("Kai"), row("Karl")], ["Kai"], ["Kai"])
run("[3] roster error falls back to speakers",
    [row("Kai"), row("Karl")], RuntimeError("boom"), ["Kai", "Karl"])
run("[4] empty roster falls back to speakers",
    [row("Kai")], [], ["Kai"])
run("[5] self and duplicates dropped",
    [row("Kai")], [RESPONDER, "Kai", "Kai"], ["Kai"])
run("[6] speaker from meta",
    [row(meta_speaker="Kai")], [], ["Kai"])

if FAILURES:
    print(f"FAIL: {len(FAILURES)} case(s): {', '.join(FAILURES)}")
    sys.exit(1)
print("OK: all room-presence cases pass")
