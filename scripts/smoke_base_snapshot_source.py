#!/usr/bin/env python3
"""Smoke: an outfit is put together on a base body whose unrigged checkpoint is missing (an exported world leaves
``model3d/unrigged`` out); the garment fits, which read that file, still refuse.

Expected, by hand from the rule above, on a temp world with a rigged base model and NO ``unrigged/<base>.glb``:
[1] ``_snapshot_base_model`` as the garment fits call it: OutfitError naming the unrigged source.
[2] with ``need_source=False``: the rigged bytes, ``unrigged`` None.
[3] ``build_outfit_model`` gets past the base: its next precondition (the base's front picture, missing here) is what
    it reports, not the unrigged source.
[4] with the checkpoint stored, both calls return its bytes.

Usage: ./.venv/bin/python scripts/smoke_base_snapshot_source.py
"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="smoke-base-source-"))
from app.core import paths  # noqa: E402

paths.init(str(TMP / "world"))
from app.core import db  # noqa: E402

db.init_schema()
from app.core import base_body, figure  # noqa: E402
from app.models.character import get_character_dir  # noqa: E402

NAME, BSIG = "Demo", "base1234abcd"
failed = []


def check(label, got, want):
    print(("  ok   " if got == want else "  FAIL ") + label + ("" if got == want else f": {got!r} != {want!r}"))
    if got != want:
        failed.append(label)


folder = get_character_dir(NAME) / "model3d"
folder.mkdir(parents=True, exist_ok=True)
(folder / f"{BSIG}.glb").write_bytes(b"rigged")
(folder / f"{BSIG}.json").write_text(json.dumps({"base": True, "rig": "mixamo"}))

try:
    base_body._snapshot_base_model(NAME, BSIG)
    refusal = ""
except base_body.OutfitError as exc:
    refusal = str(exc)
check("[1] the garment fits refuse", "no unrigged source" in refusal, True)
snap = base_body._snapshot_base_model(NAME, BSIG, need_source=False)
check("[2] the outfit gets the base", (snap["rigged"], snap["unrigged"]), (b"rigged", None))

with patch.object(base_body, "is_base_pipeline", return_value=True), \
        patch.object(base_body, "base_signature", return_value=BSIG), \
        patch.object(base_body, "_profile_of", return_value={}), \
        patch.object(figure, "delivered_figure", return_value=SimpleNamespace(shape="plain")), \
        patch.object(figure, "needs_plain_body", return_value=True):
    result = base_body.build_outfit_model(NAME, "0123456789ab")
check("[3] the build goes on to its next check", (result["ok"], result["error"]), (False, base_body.BASE_IMAGES_MISSING))

(folder / "unrigged").mkdir()
(folder / "unrigged" / f"{BSIG}.glb").write_bytes(b"source")
check("[4] a stored checkpoint is delivered", [base_body._snapshot_base_model(NAME, BSIG, need_source=need)["unrigged"]
                                              for need in (True, False)], [b"source", b"source"])
print("FAILED: " + "; ".join(failed) if failed else "ALL OK")
sys.exit(1 if failed else 0)
