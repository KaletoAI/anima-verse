#!/usr/bin/env python3
"""Smoke: item mesh records left at "running" by a server restart are recovered at boot.

Usage:
    ./.venv/bin/python scripts/smoke_item_mesh_recover.py

Runs without the server: STORAGE_DIR and INSTANCE_DIR point at a temp directory before
any app module is imported. item_mesh.ensure_world_assets is replaced by a recorder.

Hand-derived expectations for item_mesh.recover_interrupted():
[a] world-placeable item, model.json {"status": "running", "started_at": X}, no model.glb
    -> status "none", interrupted_at set, started_at gone, no auto_error; ensure_world_assets
    called once for it (it is placeable and has no mesh).
[b] placeable item with model.glb + model.json running (an interrupted reduce)
    -> status "done", other keys kept ("tris": 123), model.glb bytes unchanged; no ensure call.
[c] non-placeable item, running, no glb -> status "none"; no ensure call.
[d] placeable item without glb whose record carries auto_error -> untouched, no ensure call.
[e] placeable item with a "done" record and a glb -> model.json byte-identical, no ensure call.
[f] placeable item with no record at all and no glb -> ensure called (a mesh is missing).
    Returned counts: reset == 3 ([a], [b], [c]); requeued == 2 ([a], [f]; the recorder
    answers "queued").
"""
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES = []


def check(label, actual, expected):
    ok = actual == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {actual!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="item-mesh-recover-") as tmp:
        os.environ["STORAGE_DIR"] = tmp
        os.environ["INSTANCE_DIR"] = tmp
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")
        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)
        from app.core.db import init_schema
        init_schema()
        logging.disable(logging.INFO)

        from app.core import item_mesh
        from app.imagegen import base as imagegen_base
        from app.models.inventory import add_item

        # No automatic run may start while the fixtures are created.
        with patch.object(imagegen_base, "media_generation_enabled", return_value=False):
            a = add_item(name="Recover A", world_placeable=True)["id"]
            b = add_item(name="Recover B", world_placeable=True)["id"]
            c = add_item(name="Recover C", world_placeable=False)["id"]
            d = add_item(name="Recover D", world_placeable=True)["id"]
            e = add_item(name="Recover E", world_placeable=True)["id"]
            f = add_item(name="Recover F", world_placeable=True)["id"]

        def write(item_id, meta, glb=None):
            glb_path, meta_path = item_mesh.mesh_paths(item_id)
            meta_path.parent.mkdir(parents=True, exist_ok=True)
            if meta is not None:
                meta_path.write_text(json.dumps(meta), encoding="utf-8")
            if glb is not None:
                glb_path.write_bytes(glb)
            return glb_path, meta_path

        running = {"status": "running", "started_at": "2026-12-08T11:45:24+00:00"}
        write(a, dict(running))
        b_glb, _ = write(b, {**running, "tris": 123}, glb=b"GLB-B")
        write(c, dict(running))
        write(d, {"status": "none", "auto_error": "image failed"})
        _, e_meta = write(e, {"status": "done", "tris": 5}, glb=b"GLB-E")
        e_before = e_meta.read_bytes()

        calls = []

        def fake_ensure(item_id):
            calls.append(item_id)
            return "queued"

        with patch.object(item_mesh, "ensure_world_assets", side_effect=fake_ensure):
            counts = item_mesh.recover_interrupted()

        def meta_of(item_id):
            return json.loads(item_mesh.mesh_paths(item_id)[1].read_text(encoding="utf-8"))

        print("[a] placeable, running, no glb")
        ma = meta_of(a)
        check("[a] status", ma.get("status"), "none")
        check("[a] interrupted_at set", bool(ma.get("interrupted_at")), True)
        check("[a] started_at dropped", "started_at" in ma, False)
        check("[a] no auto_error", "auto_error" in ma, False)
        print("[b] running with a published glb")
        mb = meta_of(b)
        check("[b] status", mb.get("status"), "done")
        check("[b] tris kept", mb.get("tris"), 123)
        check("[b] glb unchanged", b_glb.read_bytes(), b"GLB-B")
        print("[c] non-placeable, running")
        check("[c] status", meta_of(c).get("status"), "none")
        print("[d] auto_error stays")
        check("[d] auto_error kept", meta_of(d).get("auto_error"), "image failed")
        print("[e] done record untouched")
        check("[e] byte-identical", e_meta.read_bytes(), e_before)
        print("[f] calls and counts")
        check("ensure calls", sorted(calls), sorted([a, f]))
        check("counts", counts, {"reset": 3, "requeued": 2})

    if FAILURES:
        print(f"FAIL: {len(FAILURES)} check(s) failed: {FAILURES}")
        return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
