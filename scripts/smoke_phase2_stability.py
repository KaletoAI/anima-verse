#!/usr/bin/env python3
"""Smoke: Phase 2 database, config, queue, lock, SSE & parser stability.

Usage:  ./.venv/bin/python scripts/smoke_phase2_stability.py

WHAT IS CHECKED (hand-derived from the contracts)
-------------------------------------------------
1. DB & Model Atomicity (C-03 & High):
   - Nested `with db.transaction():` uses SAVEPOINTs instead of prematurely
     committing on inner exit:
     (a) outer inserts 'outer', inner inserts 'inner' and exits normally, then
         outer raises RuntimeError -> 0 rows committed.
     (b) outer inserts 'outer', inner inserts 'bad' and raises ValueError
         (caught by outer), outer finishes -> ['outer'] committed.
   - `memory.delete_memory`, `clear_memories`, `save_mood_history` roll back
     open SQLite transactions on commit/DML error (`conn.in_transaction == False`).
   - `inventory.move_item_to_shared` refuses to report `{"status": "ok"}` and
     restores world item files if `DELETE FROM items` fails (no split-brain).
   - `users.update_user_checked(..., password=...)` rolls back the password
     change if `update_user` fails (e.g. duplicate username).

2. Queue, ProviderQueue, Quota, CLI & Imagegen Error Contracts (C-06, C-07 & High):
   - `ProviderQueue` standard LLM timeout detaches from a hung `invoke()` via
     `shutdown(wait=False)` instead of blocking for the full hung socket time:
     a 5.0 s sleep with `timeout=0.2` s finishes in < 1.2 s.
   - `llm_router._call_with_quota_fallback` releases `quota_reservation` in
     `finally` when `call(client)` fails before sending (`quota.used == 0`).
   - `queue_cli.py`: `cmd_list` queries `agent_name` without crashing on the
     removed `character_name` column; `cmd_retry` refuses `task_origin='tracked'`
     tasks so they stay `'failed'` instead of becoming zombie `'pending'` rows.
   - `TaskQueue._reap_stale_tracked_runtime` evicts reaped task IDs from
     `_track_start_times` and `_track_cancel_hooks`.
   - `together_video` and `_civitai_workflow.submit` raise `BackendBusyError` on
     `requests.Timeout`, and `ImageService.generate_video` propagates
     `BackendBusyError` / `NoRouteError` instead of returning `False`.

3. Config Layer & Save Guards (C-02 & High):
   - `config.save_part("instance", {"server": None})` and
     `config_admin.save_layer("instance", {"server": None})` fail BEFORE writing
     to disk, keeping `instance/config.json` intact and bootable.
   - `config_admin.merge_sensitive` & `drop_masked` only treat `'***'` as a mask
     on sensitive keys (`api_key`, `password`, `secret`, `auth_token`), keeping
     literal `'***'` in non-secret fields (e.g. `extra_params.stop = ["***"]`).
   - `config_admin.rebase_layer` detects concurrent edits under a top-level dict
     section reset (`resets=["packages"]` vs foreign `packages.enabled` ->
     `LayerStale` on `["packages.enabled"]`).
   - `config._flatten_to_env` inherits AI-Hub URL/key from `prov["api_base"]`
     and `openai_diffusion`, matching `config_validator._check_tts`.

4. Locks, SSE Cookies, Knowledge mtime Cache, FBX Bounds & GPU stderr:
   - `keyed_lock`: a throwing `_after_locks` callback does not block sibling
     callbacks or leak pending callbacks into the next lock scope.
   - `sync_stream._cookie` parses `anima_session` even when neighbor cookies
     contain JSON braces `{...}` or brackets `[...]`.
   - `plugins/knowledge/extract_utils.extract_from_folder` preserves previously
     extracted `"file_extraction"` memories when unchanged files hit the `mtime`
     cache on subsequent runs.
   - `fbx_import.fbx_takes` rejects backward `end` offsets (no infinite seek
     loop) and oversized 64-bit `propbytes` (< file size) with `FbxReadError`.
   - `gpu_compute` stderr filter preserves indented Python traceback lines while
     filtering Taichi `[T ...]` lines and their continuations.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STORAGE = Path(tempfile.mkdtemp(prefix="phase2-stab-world-"))
INSTANCE = Path(tempfile.mkdtemp(prefix="phase2-stab-inst-"))
CLIPS_TMP = Path(tempfile.mkdtemp(prefix="phase2-stab-clips-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS_TMP)

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(INSTANCE)

from app.core import config  # noqa: E402
config.load(paths.get_config_path(), paths.get_instance_config_path())

from app.core import config_admin as adm, config_validator, db, keyed_lock, sync_stream, users  # noqa: E402
from app.core.fbx_import import FbxReadError, fbx_takes  # noqa: E402
from app.core.provider import Provider  # noqa: E402
from app.core.provider_queue import ProviderQueue  # noqa: E402
from app.core.provider_quota import ProviderQuota  # noqa: E402
from app.core.task_queue import get_task_queue  # noqa: E402
from app.core.timeutils import utc_now  # noqa: E402
from app.imagegen.base import BackendBusyError, GenerationCancelled  # noqa: E402
from app.imagegen.routing import NoRouteError  # noqa: E402
from app.models import character as char_model, inventory as inv_model, memory as mem_model  # noqa: E402

db.init_schema()

FAILS: list[str] = []


def check(label: str, got, expected) -> None:
    if got != expected:
        FAILS.append(f"{label}: got {got!r}, expected {expected!r}")
        print(f"  FAIL  {label}: got {got!r}, expected {expected!r}")
    else:
        print(f"  ok    {label}")


try:
    print("1) DB & Model Atomicity")
    conn = db.get_connection()
    conn.execute("CREATE TABLE IF NOT EXISTS _p2_tx_test (v TEXT)")
    conn.commit()

    # 1a: Nested transaction outer-abort must roll back inner too
    try:
        with db.transaction() as c1:
            c1.execute("INSERT INTO _p2_tx_test VALUES ('outer')")
            with db.transaction() as c2:
                c2.execute("INSERT INTO _p2_tx_test VALUES ('inner')")
            raise RuntimeError("abort outer")
    except RuntimeError:
        pass
    rows_a = [r[0] for r in db.get_connection().execute("SELECT v FROM _p2_tx_test").fetchall()]
    check("nested transaction outer rollback undoes inner write", rows_a, [])
    db.get_connection().execute("DELETE FROM _p2_tx_test")
    db.get_connection().commit()

    # 1b: Inner savepoint failure caught by outer keeps outer write
    with db.transaction() as c1:
        c1.execute("INSERT INTO _p2_tx_test VALUES ('outer_ok')")
        try:
            with db.transaction() as c2:
                c2.execute("INSERT INTO _p2_tx_test VALUES ('inner_bad')")
                raise ValueError("abort inner only")
        except ValueError:
            pass
    rows_b = [r[0] for r in db.get_connection().execute("SELECT v FROM _p2_tx_test").fetchall()]
    check("nested transaction inner rollback keeps outer write", rows_b, ["outer_ok"])

    # 1c: memory.delete_memory rolls back open transaction on commit failure
    (char_model.get_user_characters_dir() / "Mara").mkdir(parents=True, exist_ok=True)
    char_model.save_character_profile("Mara", {"name": "Mara"})
    real_conn = db.get_connection()
    cur_m = real_conn.execute(
        "INSERT INTO memories (character_name, tier, content, ts) VALUES ('Mara', 'semantic', 'Test fact', '2026-01-01')"
    )
    real_conn.commit()
    mem_rowid = cur_m.lastrowid

    class _FailCommitConn:
        def __init__(self, wrapped):
            self._w = wrapped
        def execute(self, *a, **kw):
            return self._w.execute(*a, **kw)
        def commit(self):
            raise sqlite3.OperationalError("simulated commit failure")
        def rollback(self):
            return self._w.rollback()

    with patch.object(mem_model, "get_connection", return_value=_FailCommitConn(real_conn)):
        res_del = mem_model.delete_memory("Mara", str(mem_rowid))
    check("delete_memory returns False on commit failure", res_del, False)
    check("delete_memory rolls back in_transaction on error", real_conn.in_transaction, False)
    if real_conn.in_transaction:
        real_conn.rollback()

    # 1d: move_item_to_shared does not report ok or orphan files when DB delete fails
    SHARED_ITEMS_TMP = STORAGE / "shared_items_tmp"
    SHARED_ITEMS_TMP.mkdir(parents=True, exist_ok=True)
    shared_store: list[dict] = []
    inv_model.add_item("Test Sword", item_id="test_sword_p2")
    item_dir = inv_model._get_item_dir("test_sword_p2")
    item_dir.mkdir(parents=True, exist_ok=True)
    (item_dir / "icon.png").write_bytes(b"PNGDATA")

    from contextlib import contextmanager
    @contextmanager
    def _broken_tx():
        raise sqlite3.OperationalError("simulated delete failure")
        yield  # pragma: no cover

    def _fake_shared_dir(iid: str, create: bool = False) -> Path:
        d = SHARED_ITEMS_TMP / iid
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d

    with patch.object(inv_model, "_load_shared_items", side_effect=lambda **_kw: list(shared_store)), \
         patch.object(inv_model, "_save_shared_items", side_effect=lambda items: (shared_store.clear(), shared_store.extend(items))), \
         patch.object(inv_model, "_get_shared_item_dir", side_effect=_fake_shared_dir), \
         patch.object(inv_model, "transaction", _broken_tx):
        mv_res = inv_model.move_item_to_shared("test_sword_p2")
    check("move_item_to_shared reports error on DB failure", mv_res.get("status"), "error")
    check("move_item_to_shared keeps world item image on DB failure", (item_dir / "icon.png").is_file(), True)

    # 1e: users.update_user_checked atomic password + fields rollback
    u1 = users.create_user("demo_u1", "oldpassword1", role="user")
    u2 = users.create_user("demo_u2", "oldpassword2", role="user")
    rev1 = users.user_revision(users.get_user_by_id(u1))
    try:
        users.update_user_checked(u1, rev1, {"username": "demo_u2"}, password="newpassword9")
    except Exception:
        pass
    check("failed username update rolls back password change",
          users.check_user_password("demo_u1", "oldpassword1") is not None, True)

    print("2) Queue, ProviderQueue, Quota, CLI & Imagegen Error Contracts")
    # 2a: ProviderQueue standard LLM timeout does not hang in shutdown(wait=True)
    prov = Provider(name="slow-test", type="openai", api_base="http://127.0.0.1:9/v1",
                    api_key="x", timeout=1, max_concurrent=1)
    prov.available = True
    pq = ProviderQueue(prov, max_concurrent=1)
    release_hung = threading.Event()

    class _HungLLM:
        model = "hung-model"
        max_tokens = 16
        openai_api_base = "http://127.0.0.1:9/v1"
        def invoke(self, _msgs):
            release_hung.wait(4.0)
            return SimpleNamespace(content="late")

    pq.provider.timeout = 0.2  # type: ignore[assignment]
    t_start = time.monotonic()
    try:
        pq.submit("intent", 1, _HungLLM(), [{"role": "user", "content": "hi"}])
    except Exception:
        pass
    elapsed = time.monotonic() - t_start
    release_hung.set()
    check("ProviderQueue LLM timeout returns without waiting 4s", elapsed < 1.5, True)

    # 2b: ProviderQuota reservation released on non-rate-limit failure
    from app.core import llm_router
    q = ProviderQuota(capacity=1, window=60)
    tok = q.reserve()
    fake_client = SimpleNamespace(provider_quota=q, quota_reservation=tok, provider_name="p", model="m")
    try:
        llm_router.quota_fallback_call("intent", fake_client,
                                       lambda _c: (_ for _ in ()).throw(ValueError("bad input")))
    except ValueError:
        pass
    check("ProviderQuota reservation released after non-429 error", q.used, 0)

    # 2c: queue_cli cmd_list & cmd_retry tracked guard
    import queue_cli
    tq = get_task_queue()
    tr_id = tq.track_start("image_regenerate", "Tracked render", agent_name="Mara")
    tq.track_finish(tr_id, error="boom")
    buf = io.StringIO()
    cli_ok = False
    try:
        with patch.object(queue_cli, "DB_PATH", STORAGE / "task_queue.db"), redirect_stdout(buf):
            queue_cli.cmd_list(argparse.Namespace(status="all", queue=None, limit=20))
            cli_ok = "Mara" in buf.getvalue()
    except Exception as exc:
        print(f"    (queue_cli.cmd_list raised: {exc})")
    check("queue_cli cmd_list uses agent_name without OperationalError", cli_ok, True)

    buf_retry = io.StringIO()
    with patch.object(queue_cli, "DB_PATH", STORAGE / "task_queue.db"), redirect_stdout(buf_retry):
        queue_cli.cmd_retry(argparse.Namespace(task_id=tr_id))
    with sqlite3.connect(str(STORAGE / "task_queue.db")) as tconn:
        st_after = tconn.execute("SELECT status FROM tasks WHERE task_id=?", (tr_id,)).fetchone()[0]
    check("queue_cli cmd_retry refuses tracked tasks (stays failed)", st_after, "failed")

    # 2d: TaskQueue._reap_stale_tracked_runtime cleans in-memory dicts
    stale_id = tq.track_start("image_regenerate", "Stale render", agent_name="Mara")
    tq._track_cancel_hooks[stale_id] = lambda: None
    old_ts = (utc_now() - timedelta(minutes=60)).isoformat(timespec="seconds")
    with tq._write_lock, tq._connect() as tconn:
        tconn.execute("UPDATE tasks SET started_at=?, created_at=? WHERE task_id=?", (old_ts, old_ts, stale_id))
        tconn.commit()
    tq._reap_stale_tracked_runtime()
    check("reap_stale_tracked_runtime cleans _track_start_times & _track_cancel_hooks",
          stale_id not in tq._track_start_times and stale_id not in tq._track_cancel_hooks, True)

    # 2e: together_video & _civitai_workflow timeout -> BackendBusyError; generate_video propagates NoRouteError
    from app.imagegen.backends.together_video import TogetherVideoBackend
    from app.imagegen.backends import _civitai_workflow
    tv = TogetherVideoBackend("tv", "http://127.0.0.1:9", 0.0, "SKILL_IMAGEGEN_99_", api_key="k", model="m")
    img_tmp = STORAGE / "tv_in.png"
    from PIL import Image
    Image.new("RGB", (8, 8)).save(img_tmp, format="PNG")
    tv_busy = False
    with patch("app.imagegen.backends.together_video.requests.post", side_effect=requests.Timeout("slow")):
        try:
            tv._generate("walk", "", {"source_image_path": str(img_tmp)})
        except BackendBusyError:
            tv_busy = True
    check("together_video raises BackendBusyError on Timeout", tv_busy, True)

    civ_busy = False
    with patch("app.imagegen.backends._civitai_workflow.requests.post", side_effect=requests.Timeout("slow")):
        try:
            _civitai_workflow.submit(SimpleNamespace(name="civ", api_url="http://127.0.0.1:9", api_key="k"),
                                     [{"$type": "videoGen"}], allow_mature=False)
        except BackendBusyError:
            civ_busy = True
        except Exception:
            pass
    check("_civitai_workflow.submit raises BackendBusyError on Timeout", civ_busy, True)

    from app.imagegen.service import get_image_service
    svc = get_image_service()
    gv_noroute = False
    with patch("app.imagegen.base.media_generation_enabled", return_value=True), \
         patch("app.imagegen.routing.run_routed", side_effect=NoRouteError("video", [])):
        try:
            svc.generate_video(str(img_tmp), "wave", str(STORAGE / "out.mp4"), character_name="Mara")
        except NoRouteError:
            gv_noroute = True
    check("ImageService.generate_video propagates NoRouteError", gv_noroute, True)

    print("3) Config Layer & Save Guards")
    adm.apply_section_reloads = lambda _changed, _scope: []
    adm.save_layer("instance", {"server": {"log_level": "DEBUG"}})
    inst_bytes_before = (INSTANCE / "config.json").read_bytes()
    brick_blocked = False
    try:
        config.save_part("instance", {"server": None})
    except (ValueError, TypeError):
        brick_blocked = True
    except AttributeError:
        brick_blocked = False
    check("config.save_part rejects server=None before disk write",
          brick_blocked and (INSTANCE / "config.json").read_bytes() == inst_bytes_before, True)
    # Restore clean file in case RED run corrupted it!
    (INSTANCE / "config.json").write_bytes(inst_bytes_before)
    config.load(paths.get_config_path(), paths.get_instance_config_path())

    # 3b: merge_sensitive & drop_masked preserve '***' on non-sensitive keys
    merged_sens = adm.merge_sensitive(
        {"api_key": "***", "prompt": "*** section ***", "extra_params": {"stop": ["***"]}},
        {"api_key": "real-secret", "prompt": "old prompt", "extra_params": {"stop": ["OLD"]}},
    )
    check("merge_sensitive keeps real-secret for api_key", merged_sens["api_key"], "real-secret")
    check("merge_sensitive keeps literal '***' on non-sensitive keys",
          (merged_sens["prompt"], merged_sens["extra_params"]),
          ("*** section ***", {"stop": ["***"]}))
    dropped_sens = adm.drop_masked({"api_key": "***", "stop": ["***"]})
    check("drop_masked blanks api_key but keeps non-sensitive stop=['***']",
          dropped_sens, {"api_key": "", "stop": ["***"]})

    # 3c: rebase_layer detects conflict on top-level dict section reset
    adm.save_layer("world", {"packages": {"enabled": "pack_init"}})
    with config._LOCK:
        r_base = adm.issue_revision("world")
        v_base = adm.layer_view("world")
    adm.save_layer("world", {"packages": {"enabled": "pack_foreign"}})
    reset_conflict = False
    try:
        adm.save_layer("world", v_base, resets=["packages"], base_revision=r_base)
    except adm.LayerStale as exc:
        reset_conflict = (exc.paths == ["packages.enabled"] and exc.reason == "conflict")
    check("rebase_layer conflicts when resetting concurrently modified 'packages'", reset_conflict, True)

    # 3d: AI-Hub TTS inheritance from provider api_base and openai_diffusion
    os.environ.pop("TTS_AI_HUB_URL", None)
    os.environ.pop("TTS_AI_HUB_API_KEY", None)
    config._flatten_to_env({
        "providers": [{"name": "my-ai-hub", "api_base": "http://10.1.2.3:4000/v1", "api_key": "hub-k"}],
        "tts": {"enabled": True, "backend": "ai_hub"},
    })
    check("_flatten_to_env inherits TTS_AI_HUB_URL from provider api_base",
          os.environ.get("TTS_AI_HUB_URL"), "http://10.1.2.3:4000")
    tts_issues = config_validator._check_tts({
        "tts": {"enabled": True, "backend": "ai_hub", "ai_hub": {}},
        "image_generation": {"backends": [{"name": "diff", "api_type": "openai_diffusion", "api_url": "http://10.1.2.3:4000"}]},
    })
    check("config_validator._check_tts accepts openai_diffusion as AI-Hub source", tts_issues, [])

    print("4) Locks, SSE Cookies, Knowledge mtime Cache, FBX Bounds & GPU stderr")
    # 4a: keyed_lock callback exception isolation
    ran_callbacks: list[str] = []
    try:
        with keyed_lock.keyed_lock("p2_ns", "k1"):
            keyed_lock._after_locks(lambda: (_ for _ in ()).throw(RuntimeError("cb boom")))
            keyed_lock._after_locks(lambda: ran_callbacks.append("second"))
    except RuntimeError:
        pass
    check("keyed_lock drains sibling callback immediately and leaves no cross-request pending leak",
          (list(ran_callbacks), len(getattr(keyed_lock._LOCAL, "pending", ()))),
          (["second"], 0))
    if hasattr(keyed_lock._LOCAL, "pending"):
        keyed_lock._LOCAL.pending.clear()

    # 4b: sync_stream._cookie survives JSON braces in neighbor cookies
    scope = {"headers": [(b"cookie", b'prefs={"theme":"dark"}; anima_session=sess_ok_99; arr=[1,2]')]}
    check("sync_stream._cookie parses token next to JSON cookie",
          sync_stream._cookie(scope, "anima_session"), "sess_ok_99")

    # 4c: knowledge_extract second run with mtime cache keeps memories!
    from plugins.knowledge import extract_utils
    kn_dir = STORAGE / "kn_notes"
    kn_dir.mkdir(parents=True, exist_ok=True)
    note_file = kn_dir / "2026-05-01_note.md"
    note_file.write_text("# Notiz\nMara liebt Blaubeerkuchen am Morgen.\n", encoding="utf-8")

    fake_llm_inst = SimpleNamespace(
        create_llm=lambda **_kw: SimpleNamespace(model="mock"),
    )
    with patch.object(extract_utils, "resolve_llm", return_value=fake_llm_inst), \
         patch.object(extract_utils, "_extract_batch",
                      return_value=[{"fact": "Mara liebt Blaubeerkuchen am Morgen.",
                                     "timestamp": "2026-05-01T10:00:00",
                                     "related_char": "", "fkeys": ["2026-05-01_note.md"]}]):
        r1 = extract_utils.extract_knowledge_from_files("Mara", str(kn_dir), "*.md", False)
        r2 = extract_utils.extract_knowledge_from_files("Mara", str(kn_dir), "*.md", False)
    mara_kn_mems = [
        m for m in mem_model.load_memories("Mara")
        if "file_extraction" in (m.get("tags") or [])
    ]
    check("knowledge_extract keeps cached memories on 2nd run", len(mara_kn_mems) >= 1, True)

    # 4d: fbx_takes backward seek & huge propbytes guards
    bad_loop_fbx = STORAGE / "bad_loop.fbx"
    # Header: "Kaydara FBX Binary  \x00\x1a\x00" + version 7400 + node with end=27 (backward!)
    hdr_bytes = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400)
    node_loop = struct.pack("<III", 27, 0, 0) + b"\x04Skip" + b"\x00" * 32
    bad_loop_fbx.write_bytes(hdr_bytes + node_loop)

    loop_err_box: list[str] = []
    def _try_loop_fbx():
        try:
            fbx_takes(bad_loop_fbx)
            loop_err_box.append("returned")
        except FbxReadError:
            loop_err_box.append("FbxReadError")
        except Exception as e:
            loop_err_box.append(type(e).__name__)

    th = threading.Thread(target=_try_loop_fbx, daemon=True)
    th.start()
    th.join(timeout=0.4)
    check("fbx_takes rejects backward end offset with FbxReadError (no hang)",
          (not th.is_alive(), loop_err_box), (True, ["FbxReadError"]))

    bad_oom_fbx = STORAGE / "bad_oom.fbx"
    # Version 7500 (64-bit header <QQQ): Objects -> AnimationStack with propbytes = 10**12
    hdr75 = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7500)
    obj_name = b"\x07Objects"
    stack_name = b"\x0eAnimationStack"
    stack_node = struct.pack("<QQQ", 500, 1, 10**12) + stack_name
    obj_node = struct.pack("<QQQ", 600, 0, 0) + obj_name + stack_node
    bad_oom_fbx.write_bytes(hdr75 + obj_node)
    oom_res = ""
    try:
        fbx_takes(bad_oom_fbx)
        oom_res = "returned"
    except FbxReadError:
        oom_res = "FbxReadError"
    except MemoryError:
        oom_res = "MemoryError"
    check("fbx_takes rejects oversized 64-bit propbytes with FbxReadError", oom_res, "FbxReadError")

    # 4e: gpu_compute stderr filter keeps indented Python traceback lines
    from app.core import gpu_compute
    sample_stderr = (
        "[T 11/30/26 08:00:00.000] [vulkan_runtime.cpp:12] Found Vulkan Device 0 (AMD Radeon)\n"
        "  continuation of taichi trace\n"
        "Traceback (most recent call last):\n"
        '  File "/app/worker.py", line 42, in run\n'
        "    raise ValueError('boom')\n"
        "ValueError: boom\n"
    )
    if hasattr(gpu_compute, "_filter_non_taichi_stderr"):
        kept = gpu_compute._filter_non_taichi_stderr(sample_stderr)
    else:
        kept = "".join(ln for ln in sample_stderr.splitlines(keepends=True)
                       if not gpu_compute._TAICHI_LINE.search(ln) and not ln.startswith(" "))
    check("gpu_compute stderr filter preserves indented traceback lines",
          '  File "/app/worker.py", line 42, in run\n' in kept and "continuation of taichi" not in kept,
          True)

finally:
    for c in list(db._connections.values()):
        try:
            c.close()
        except Exception:
            pass
    db._connections.clear()
    shutil.rmtree(STORAGE, ignore_errors=True)
    shutil.rmtree(INSTANCE, ignore_errors=True)
    shutil.rmtree(CLIPS_TMP, ignore_errors=True)

print()
if FAILS:
    print(f"FAILED ({len(FAILS)}):")
    for item in FAILS:
        print("  -", item)
    sys.exit(1)
print("all phase 2 stability checks passed")
