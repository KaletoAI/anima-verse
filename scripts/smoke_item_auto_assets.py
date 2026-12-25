#!/usr/bin/env python3
"""Smoke: "Make image and mesh" of a world-placeable item (``item_mesh.ensure_world_assets``); a save starts nothing.

Usage:
    ./.venv/bin/python scripts/smoke_item_auto_assets.py

Runs without the server: STORAGE_DIR and INSTANCE_DIR are pointed at a temp directory
before importing any app module. Never touches worlds/, instance/, or shared/.

Hand-derived expectations:
Every item here is saved as the editor does it (make_assets=False).
[a] add_item(world_placeable=True) makes 0 calls. ensure_world_assets on it (no image) starts one daemon thread
    named "item-assets-<id[:8]>" which calls generate_item_image_sync(id) once and then start_generate(id) once with
    the defaults, in this order: [("image", id), ("mesh", id, None, None)].
[b] When the item already has an image on disk, ensure_world_assets renders none -> [("mesh", id, None, None)].
[c] A non-placeable item, an unknown or invalid id and a process without a world return "skipped" with 0 calls and
    never raise.
[d] update_item flipping world_placeable False -> True, and every later update -> 0 calls.
[e] When model.glb already exists on disk, ensure_world_assets returns "present" and
    makes 0 image / mesh calls (including when update_item flips False -> True).
[f] When media_generation_enabled() returns False, ensure_world_assets returns "skipped" with 0 image / mesh calls
    and writes no auto_error.
[g] When generate_item_image_sync returns False (or raises), start_generate is called
    0 times, model.json records non-empty auto_error and auto_failed_at (with status "none"),
    and a second ensure_world_assets tries again ("queued", image and mesh), as it does after a mesh of status "error"
    or "failed": it is asked for by hand.
    A manual start_generate drops auto_error and auto_failed_at when writing running meta.
[h] Two concurrent ensure_world_assets(id) calls synchronized at a barrier produce
    sorted results ["queued", "running"], spawn 1 worker thread, call
    generate_item_image_sync 1 time, and call start_generate 1 time. While the image renders the mesh record reads
    "running" (step "image"); afterwards the mark is gone (the fake mesh job writes none of its own -> "none").
"""
import json
import logging
from functools import partial
import os
import struct
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES = []

# Minimal 1x1 transparent PNG (67 bytes).
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def check(label, actual, expected):
    ok = actual == expected
    status = "OK  " if ok else "FAIL"
    print(f"  {status} {label}: {actual!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def build_triangle_glb() -> bytes:
    """Build a minimal valid glTF 2.0 GLB with 1 triangle."""
    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 0.2, 0.0, 0.0, 0.0, 0.1, 0.05)
    idx_bytes = struct.pack("<3H", 0, 1, 2)
    bin_chunk = pos_bytes + idx_bytes
    bin_chunk += b"\x00" * (-len(bin_chunk) % 4)

    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(idx_bytes), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [0.2, 0.1, 0.05],
            },
            {
                "bufferView": 1,
                "componentType": 5123,
                "count": 3,
                "type": "SCALAR",
            },
        ],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_chunk += b" " * (-len(json_chunk) % 4)

    body = (
        struct.pack("<II", len(json_chunk), 0x4E4F534A)
        + json_chunk
        + struct.pack("<II", len(bin_chunk), 0x004E4942)
        + bin_chunk
    )
    return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body


def join_threads(prefix: str, timeout_s: float = 10.0) -> None:
    """Join all active worker threads matching ``prefix``."""
    for th in list(threading.enumerate()):
        if th is not threading.current_thread() and th.name.startswith(prefix):
            th.join(timeout=timeout_s)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="item-auto-assets-") as tmp:
        os.environ["STORAGE_DIR"] = tmp
        os.environ["INSTANCE_DIR"] = tmp
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")

        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)

        from app.core.db import init_schema
        init_schema()

        logging.disable(logging.INFO)

        from app.core import item_images, item_mesh
        from app.imagegen import base as imagegen_base, service as imagegen_service
        from app.models.inventory import _get_item_dir
        from app.models import inventory
        # the save of the editor; what a package makes: smoke_item_patch_revision.py [9]
        add_item = partial(inventory.add_item, make_assets=False)
        update_item = partial(inventory.update_item, make_assets=False)

        glb_fixture = build_triangle_glb()
        events = []
        events_lock = threading.Lock()
        worker_names = []
        state = {
            "media_enabled": True,
            "image_ok": True,
            "entered_event": None,
            "release_event": None,
        }

        def fake_media_enabled() -> bool:
            return bool(state["media_enabled"])

        def fake_generate_image(item_id: str, overrides=None, *, raise_errors: bool = False, track: bool = True) -> bool:
            entered = state["entered_event"]
            release = state["release_event"]
            if entered is not None:
                entered.set()
            if release is not None:
                release.wait(timeout=5.0)
            with events_lock:
                events.append(("image", item_id))
                worker_names.append(threading.current_thread().name)
            return bool(state["image_ok"])

        def fake_start_generate(item_id: str, face_num=None, texture_px=None):
            with events_lock:
                events.append(("mesh", item_id, face_num, texture_px))
                worker_names.append(threading.current_thread().name)
            return {"status": "queued"}

        with (
            patch.object(imagegen_base, "media_generation_enabled", side_effect=fake_media_enabled),
            patch.object(item_images, "generate_item_image_sync", side_effect=fake_generate_image),
            patch.object(item_mesh, "start_generate", side_effect=fake_start_generate),
        ):
            # [a] add_item(world_placeable=True) without image -> image fake once, then start_generate once, both only when asked
            print("[a] placeable item without image")
            events.clear()
            worker_names.clear()
            it_a = add_item(name="Clay Amphora", description="Tall clay vessel", world_placeable=True)
            join_threads("item-assets-")
            check("[a] the save starts nothing", events, [])
            item_mesh.ensure_world_assets(it_a["id"])
            join_threads("item-assets-")
            check("[a] image then start_generate called once", events, [("image", it_a["id"]), ("mesh", it_a["id"], None, None)])
            check("[a] daemon thread name", worker_names[0] if worker_names else "", f"item-assets-{it_a['id'][:8]}")

            # [b] with image -> only start_generate
            print("[b] Item with existing image triggers only start_generate")
            it_b = add_item(name="Iron Brazier", description="Wrought iron brazier", world_placeable=False)
            b_dir = _get_item_dir(it_b["id"], create=True)
            (b_dir / "image.png").write_bytes(TINY_PNG)
            update_item(it_b["id"], {"image": "image.png"})
            events.clear()
            update_item(it_b["id"], {"world_placeable": True})
            item_mesh.ensure_world_assets(it_b["id"])
            join_threads("item-assets-")
            check("[b] only start_generate called", events, [("mesh", it_b["id"], None, None)])

            # [c] not placeable -> nothing (and missing item / no world -> skipped)
            print("[c] Non-placeable item triggers nothing")
            events.clear()
            it_c = add_item(name="Folded Note", description="Plain paper note", world_placeable=False)
            join_threads("item-assets-")
            check("[c] add_item non-placeable -> 0 calls", events, [])
            check("[c] ensure_world_assets non-placeable -> skipped", item_mesh.ensure_world_assets(it_c["id"]), "skipped")
            check("[c] ensure_world_assets unknown id -> skipped", item_mesh.ensure_world_assets("item_unknown_999"), "skipped")
            check("[c] ensure_world_assets invalid id -> skipped", item_mesh.ensure_world_assets("../bad"), "skipped")
            with patch.object(paths, "get_storage_dir", side_effect=paths.StorageNotInitialised("no world")):
                check("[c] shared/any item without world -> skipped", item_mesh.ensure_world_assets(it_a["id"]), "skipped")
            check("[c] still 0 calls", events, [])

            # [d] no update starts anything
            print("[d] update_item starts nothing")
            events.clear()
            it_d = add_item(name="Stone Sundial", description="Garden sundial", world_placeable=False)
            check("[d] initial false -> 0 calls", events, [])
            update_item(it_d["id"], {"world_placeable": True})
            join_threads("item-assets-")
            check("[d] False->True -> 0 calls", events, [])

            events.clear()
            update_item(it_d["id"], {"description": "Weathered garden sundial", "world_placeable": True})
            update_item(it_d["id"], {"description": "Mossy garden sundial"})
            join_threads("item-assets-")
            check("[d] True->True updates -> 0 new calls", events, [])

            # [e] existing model.glb -> "present", no calls
            print("[e] Existing model.glb returns 'present' with 0 calls")
            it_e = add_item(name="Bronze Statue", description="Small bronze statue", world_placeable=False)
            glb_e, _ = item_mesh.mesh_paths(it_e["id"])
            glb_e.parent.mkdir(parents=True, exist_ok=True)
            glb_e.write_bytes(glb_fixture)
            events.clear()
            update_item(it_e["id"], {"world_placeable": True})
            join_threads("item-assets-")
            check("[e] update_item with existing GLB -> 0 calls", events, [])
            check("[e] ensure_world_assets -> 'present'", item_mesh.ensure_world_assets(it_e["id"]), "present")
            check("[e] still 0 calls", events, [])

            # [f] media disabled -> "skipped"
            print("[f] Media generation disabled returns 'skipped'")
            events.clear()
            state["media_enabled"] = False
            it_f = add_item(name="Brass Compass", description="Pocket compass", world_placeable=True)
            join_threads("item-assets-")
            check("[f] add_item while disabled -> 0 calls", events, [])
            check("[f] ensure_world_assets while disabled -> 'skipped'", item_mesh.ensure_world_assets(it_f["id"]), "skipped")
            check("[f] no model.json written while disabled", item_mesh.mesh_meta(it_f["id"]), None)
            state["media_enabled"] = True

            # [g] image fake returns False -> auto_error recorded; the next click tries again
            print("[g] A failed attempt records auto_error; the next click tries again")
            events.clear()
            state["image_ok"] = False
            it_g = add_item(name="Cracked Astrolabe", description="Ancient astrolabe", world_placeable=True)
            item_mesh.ensure_world_assets(it_g["id"])
            join_threads("item-assets-")
            check("[g] image attempted once, start_generate not called", events, [("image", it_g["id"])])
            meta_g = item_mesh.mesh_meta(it_g["id"]) or {}
            check("[g] auto_error recorded", bool(meta_g.get("auto_error")), True)
            check("[g] auto_failed_at recorded", bool(meta_g.get("auto_failed_at")), True)
            check("[g] status stays 'none'", meta_g.get("status"), "none")

            events.clear()
            state["image_ok"] = True
            check("[g] second ensure_world_assets -> 'queued'", item_mesh.ensure_world_assets(it_g["id"]), "queued")
            join_threads("item-assets-")
            both = lambda it: [("image", it["id"]), ("mesh", it["id"], None, None)]  # noqa: E731
            check("[g] second ensure_world_assets -> image and mesh", events, both(it_g))

            # nor does the mesh's own error / failed status stop it
            it_g_err = add_item(name="Glass Prism", description="Optical prism", world_placeable=True)
            _, meta_g_err_path = item_mesh.mesh_paths(it_g_err["id"])
            item_mesh._write_meta(meta_g_err_path, {"status": "error", "error": "gateway rejected"})
            events.clear()
            check("[g] mesh status 'error' -> 'queued'", item_mesh.ensure_world_assets(it_g_err["id"]), "queued")
            join_threads("item-assets-")
            item_mesh._write_meta(meta_g_err_path, {"status": "failed", "error": "gateway failed"})
            check("[g] mesh status 'failed' -> 'queued'", item_mesh.ensure_world_assets(it_g_err["id"]), "queued")
            join_threads("item-assets-")
            check("[g] mesh error/failed -> both twice", events, both(it_g_err) * 2)

            # [h] two concurrent ensure_world_assets calls -> one thread / one start_generate
            print("[h] Two concurrent ensure_world_assets calls deduplicate in flight")
            it_h = add_item(name="Carved Hourglass", description="Wooden hourglass", world_placeable=True)

            entered_ev = threading.Event()
            release_ev = threading.Event()
            state["entered_event"] = entered_ev
            state["release_event"] = release_ev
            events.clear()
            worker_names.clear()

            barrier = threading.Barrier(2)
            results = [None, None]

            def call_ensure(idx: int) -> None:
                barrier.wait(timeout=5.0)
                results[idx] = item_mesh.ensure_world_assets(it_h["id"])

            t1 = threading.Thread(target=call_ensure, args=(0,))
            t2 = threading.Thread(target=call_ensure, args=(1,))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

            check("[h] worker entered image step", entered_ev.wait(timeout=5.0), True)
            rec = item_mesh.mesh_meta(it_h["id"]) or {}
            check("[h] the record while the image renders", (rec.get("status"), rec.get("step")), ("running", "image"))
            check("[h] concurrent return values", sorted(results), ["queued", "running"])
            check("[h] third call while in flight -> 'running'", item_mesh.ensure_world_assets(it_h["id"]), "running")

            release_ev.set()
            join_threads("item-assets-")
            state["entered_event"] = None
            state["release_event"] = None

            check(
                "[h] exactly one image + one start_generate call",
                events,
                [("image", it_h["id"]), ("mesh", it_h["id"], None, None)],
            )
            rec = item_mesh.mesh_meta(it_h["id"]) or {}
            check("[h] the mark is gone", (rec.get("status"), "step" in rec), ("none", False))
            check("[h] single worker thread ran", len(set(worker_names)), 1)

        # Manual start_generate clears auto_error and auto_failed_at from model.json
        print("[g2] Manual start_generate clears auto_error and auto_failed_at")
        g_dir = _get_item_dir(it_g["id"], create=True)
        (g_dir / "image.png").write_bytes(TINY_PNG)
        update_item(it_g["id"], {"image": "image.png"})

        hold_mesh = threading.Event()

        class FakeMeshService:
            def generate_mesh(self, source_image_path, output_path, **kwargs):
                hold_mesh.wait(timeout=5.0)
                Path(output_path).write_bytes(glb_fixture)
                return {"ok": True, "path": output_path, "backend": "fake-mesh", "routing": {}}

        with (
            patch.object(imagegen_base, "media_generation_enabled", return_value=True),
            patch.object(imagegen_service, "get_image_service", return_value=FakeMeshService()),
        ):
            q_res = item_mesh.start_generate(it_g["id"])
            check("[g2] manual start_generate queued", q_res, {"status": "queued"})
            _, meta_g_path = item_mesh.mesh_paths(it_g["id"])
            running_meta = item_mesh._read_meta(meta_g_path)
            check("[g2] running status written", running_meta.get("status"), "running")
            check("[g2] auto_error cleared on running meta", "auto_error" in running_meta, False)
            check("[g2] auto_failed_at cleared on running meta", "auto_failed_at" in running_meta, False)
            hold_mesh.set()
            join_threads("item-mesh-")
            done_meta = item_mesh.mesh_meta(it_g["id"]) or {}
            check("[g2] manual generate completed", done_meta.get("status"), "done")
            check("[g2] auto_error absent after done", "auto_error" in done_meta, False)

    if FAILURES:
        print(f"\nFAIL: {len(FAILURES)} check(s) failed: {FAILURES}")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
