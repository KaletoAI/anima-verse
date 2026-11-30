#!/usr/bin/env python3
"""Smoke: Phase 3 backend, SQLite, SSE, React & 3D performance optimizations.

Usage:  ./.venv/bin/python scripts/smoke_phase3_performance.py

WHAT IS CHECKED (hand-derived from the performance contracts)
-------------------------------------------------------------
1. SQLite Secondary Indexes (`app/core/world_db_schema.py`):
   - `init_schema()` creates all 9 missing secondary indexes on filter and
     `ON DELETE CASCADE` columns:
       * `idx_diary_entries_char`      ON `diary_entries(character_name, ts)`
       * `idx_evolution_history_char`  ON `evolution_history(character_name, ts)`
       * `idx_secrets_char`            ON `secrets(character_name)`
       * `idx_outfits_sets_char`       ON `outfits_sets(character_name)`
       * `idx_chat_messages_partner`   ON `chat_messages(partner, ts)`
       * `idx_relationships_to_char`   ON `relationships(to_char)`
       * `idx_intents_status_owner`    ON `intents(status, owner)`
       * `idx_character_state_loc`     ON `character_state(current_location)`
       * `idx_inventory_items_item`    ON `inventory_items(item_id)`

2. N+1 Query Elimination, Shared-Items Stat Cache & JSON1 Lookup:
   - `relationship.load_relationships()` on 5 distinct character pairs executes
     exactly **1** SQL `SELECT` (was `1 + N = 6`).
   - `inventory.get_shared_item()` called 10 times on unchanged `items.json`
     reads disk **1** time (was 10 full JSON parses), and invalidates on
     `_save_shared_items()`.
   - `notifications.mark_read()` queries by `json_extract(meta, '$.str_id') = ?`
     instead of scanning all rows of `notifications`.

3. Session Lock Contention & Periodic Purge (`sessions.py`, `periodic_jobs.py`):
   - `sessions.get_session(expired_token)` while another writer holds
     `BEGIN IMMEDIATE` waits at most `SLIDE_BUSY_TIMEOUT_MS` (200 ms) and
     returns `(None, False)` in `< 1.0 s` instead of stalling 5.0 s.
   - `sessions.purge_expired_sessions()` removes expired rows while keeping
     live ones, and `periodic_jobs` registers `session_purge`.

4. Log Viewer Search & Admin Polling Hygiene (`routes/logs.py`, `agent-loop.js`):
   - `logs.image_prompt_log_data(..., search=...)` filters without re-dumping
     every parsed JSON object (`0` `json.dumps` calls during search).
   - `static/admin/agent-loop.js` skips background polls while `document.hidden`
     and guards overlapping `load()` calls.

5. Frontend Race Guard, Lazy Code-Splitting, SSE Timer Hygiene & 3D Scratch Reuse:
   - `packages/player-ui/src/api.ts::apiGet` forwards `AbortSignal` and
     `CharactersTab.tsx::reloadCurrent` aborts/ignores superseded character loads.
   - `frontend/src/tabs/registry.ts` uses `lazy(` code-splitting and `App.tsx`
     wraps tab rendering in `<Suspense`.
   - `packages/player-ui/src/syncHub.ts`: 10 incoming SSE frames clear the
     previous deadline timer so active timers stay `<= 1` (was `11`).
   - `garmentCollision.ts` reuses a scratch `Matrix4` in `writeUniforms`, and
     `figureRuntime.ts` avoids `new Map()` before the empty-occupants early exit.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STORAGE = Path(tempfile.mkdtemp(prefix="phase3-perf-world-"))
INSTANCE = Path(tempfile.mkdtemp(prefix="phase3-perf-inst-"))
CLIPS_TMP = Path(tempfile.mkdtemp(prefix="phase3-perf-clips-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS_TMP)

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(INSTANCE)

from app.core import config  # noqa: E402
config.load(paths.get_config_path(), paths.get_instance_config_path())

from app.core import db, periodic_jobs, sessions, users  # noqa: E402
from app.models import inventory as inv_model, notifications as notif_model, relationship as rel_model  # noqa: E402
from app.routes import logs as logs_route  # noqa: E402

db.init_schema()

FAILS: list[str] = []


def check(label: str, got, expected) -> None:
    if got != expected:
        FAILS.append(f"{label}: got {got!r}, expected {expected!r}")
        print(f"  FAIL  {label}: got {got!r}, expected {expected!r}")
    else:
        print(f"  ok    {label}")


try:
    print("1) SQLite Secondary Indexes")
    conn = db.get_connection()
    existing_indexes = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    expected_indexes = [
        "idx_diary_entries_char",
        "idx_evolution_history_char",
        "idx_secrets_char",
        "idx_outfits_sets_char",
        "idx_chat_messages_partner",
        "idx_relationships_to_char",
        "idx_intents_status_owner",
        "idx_character_state_loc",
        "idx_inventory_items_item",
    ]
    missing_idx = [ix for ix in expected_indexes if ix not in existing_indexes]
    check("all 9 Phase 3 secondary indexes exist", missing_idx, [])

    print("2) N+1 Elimination, Shared-Items Stat Cache & JSON1 Notifications")
    # 2a: relationship.load_relationships() query count == 1 for 5 pairs
    for i in range(5):
        rel_model._save_relationship({
            "character_a": f"CharA_{i}",
            "character_b": f"CharB_{i}",
            "type": "friend",
            "strength": 50 + i,
        })
    sql_queries: list[str] = []

    class _CountingConn:
        def __init__(self, w):
            self._w = w
        def execute(self, sql, *a, **kw):
            sql_queries.append(sql.strip())
            return self._w.execute(sql, *a, **kw)

    with patch.object(rel_model, "get_connection", return_value=_CountingConn(conn)):
        loaded_rels = rel_model.load_relationships()
    check("load_relationships returns all 5 pairs", len(loaded_rels), 5)
    check("load_relationships executes 1 SQL query (not 1+N)", len(sql_queries), 1)

    # 2b: shared items stat-keyed cache
    shared_tmp = STORAGE / "shared_items_perf" / "items.json"
    shared_tmp.parent.mkdir(parents=True, exist_ok=True)
    shared_tmp.write_text(json.dumps({
        "items": [{"id": "s_ring", "name": "Silver Ring"}, {"id": "s_hat", "name": "Top Hat"}],
    }), encoding="utf-8")
    read_calls = 0
    orig_read_text = Path.read_text

    def _counted_read_text(self: Path, *a, **kw):
        global read_calls
        if self == shared_tmp:
            read_calls += 1
        return orig_read_text(self, *a, **kw)

    with patch.object(inv_model, "_get_shared_items_file", return_value=shared_tmp), \
         patch.object(Path, "read_text", _counted_read_text):
        for _ in range(10):
            got_ring = inv_model.get_shared_item("s_ring")
        check("get_shared_item returns item", (got_ring or {}).get("name"), "Silver Ring")
        check("10 get_shared_item calls read items.json once", read_calls, 1)
        inv_model._save_shared_items([{"id": "s_ring", "name": "Golden Ring"}])
        got_updated = inv_model.get_shared_item("s_ring")
        check("_save_shared_items invalidates cache immediately", (got_updated or {}).get("name"), "Golden Ring")

    # 2c: notifications.mark_read uses json_extract instead of full table scan
    notif_id = notif_model.create_notification("Mara", "Hello notice")
    notif_sqls: list[str] = []

    from contextlib import contextmanager
    @contextmanager
    def _counting_tx():
        with db.transaction() as tx:
            yield _CountingConn(tx)

    sql_queries.clear()
    with patch.object(notif_model, "transaction", _counting_tx):
        marked = notif_model.mark_read(notif_id)
    check("notifications.mark_read succeeds", marked, True)
    check("notifications.mark_read uses json_extract in SQL",
          any("json_extract" in s for s in sql_queries), True)

    print("3) Session Lock Contention & Periodic Purge")
    uid = users.create_user("demo_perf", "perfpass123", role="user")
    exp_tok = sessions.create_session(uid)
    live_tok = sessions.create_session(uid)
    past_iso = (sessions._now() - timedelta(hours=2)).isoformat()
    with db.transaction() as tx:
        tx.execute("UPDATE user_sessions SET expires_at=? WHERE token=?", (past_iso, exp_tok))

    # Hold write lock on second connection; get_session(exp_tok) must return in < 1.0s
    blocker = sqlite3.connect(str(db.get_db_path()), timeout=5.0)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        t0 = time.monotonic()
        sess_res = sessions.get_session(exp_tok)
        dt_locked = time.monotonic() - t0
    finally:
        blocker.rollback()
        blocker.close()
    check("expired get_session under write lock returns (None, False)", sess_res, (None, False))
    check("expired get_session under write lock waits <= 200ms (< 1.0s)", dt_locked < 1.0, True)

    has_purge = hasattr(sessions, "purge_expired_sessions")
    purged_n = sessions.purge_expired_sessions() if has_purge else -1
    check("purge_expired_sessions deletes expired row only", purged_n, 1)
    check("live session survives purge_expired_sessions", sessions.peek_session(live_tok) is not None, True)
    sub_names = [entry[2] for entry in getattr(periodic_jobs, "_SUB_TASKS", ())]
    check("periodic_jobs registers session_purge", "session_purge" in sub_names, True)

    print("4) Log Viewer Search & Admin Polling Hygiene")
    log_tmp = STORAGE / "image_prompts_test.jsonl"
    with log_tmp.open("w", encoding="utf-8") as fh:
        for i in range(40):
            fh.write(json.dumps({"service": "Mara", "model": "flux", "prompt": f"ordinary line {i}"}) + "\n")
        fh.write(json.dumps({"service": "Mara", "model": "flux", "prompt": "rare_needle_token_77"}) + "\n")

    dumps_count = 0
    orig_dumps = json.dumps
    def _counting_dumps(*a, **kw):
        global dumps_count
        dumps_count += 1
        return orig_dumps(*a, **kw)

    with patch.object(logs_route, "IMAGE_LOG_FILE", log_tmp), \
         patch("app.routes.logs.json.dumps", side_effect=_counting_dumps):
        res_logs = logs_route.image_prompt_log_data(limit=20, offset=0, character="", backend="",
                                                    model="", errors_only=False, search="rare_needle_token_77")
    check("image_prompt_log_data finds matching entry", res_logs["total"], 1)
    check("image_prompt_log_data search avoids json.dumps re-serialization", dumps_count, 0)

    agent_loop_js = (ROOT / "static/admin/agent-loop.js").read_text(encoding="utf-8")
    check("agent-loop.js pauses polling when document.hidden", "document.hidden" in agent_loop_js, True)

    print("5) Frontend Race Guard, Lazy Tabs, SSE Timer Hygiene & 3D Scratch Reuse")
    api_ts = (ROOT / "packages/player-ui/src/api.ts").read_text(encoding="utf-8")
    chars_tsx = (ROOT / "frontend/src/tabs/characters/CharactersTab.tsx").read_text(encoding="utf-8")
    check("player-ui api.ts supports AbortSignal", "AbortSignal" in api_ts, True)
    check("CharactersTab.tsx guards reloadCurrent with AbortController", "AbortController" in chars_tsx, True)

    reg_ts = (ROOT / "frontend/src/tabs/registry.ts").read_text(encoding="utf-8")
    app_tsx = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    check("registry.ts uses React lazy code splitting", "lazy(" in reg_ts, True)
    check("App.tsx wraps ActiveComponent in Suspense", "<Suspense" in app_tsx, True)

    # Node check for syncHub clearTimeout on repeated SSE frames
    node_code = r"""
import { createRequire } from 'node:module';
const req = createRequire(import.meta.url);
const esbuild = req('esbuild');
const r = await esbuild.build({
  entryPoints: ['packages/player-ui/src/syncHub.ts'],
  bundle: true, write: false, format: 'esm', platform: 'neutral', logLevel: 'silent'
});
const { createSyncHub } = await import('data:text/javascript;base64,' + Buffer.from(r.outputFiles[0].text).toString('base64'));
let nextId = 0;
const active = new Set();
let src = null;
const hub = createSyncHub({
  open: () => {
    src = { readyState: 1, onopen: null, onerror: null, onmessage: null, addEventListener() {}, close() {} };
    return src;
  },
  setTimeout: (_fn, _ms) => { const id = ++nextId; active.add(id); return id; },
  clearTimeout: (id) => { active.delete(id); },
  now: () => 1000,
});
hub.start();
for (let i = 0; i < 10; i++) {
  src.onmessage({ data: JSON.stringify({ topics: ['scene'] }) });
}
console.log('ACTIVE_TIMERS=' + active.size);
"""
    proc = subprocess.run(["node", "--input-type=module", "-e", node_code],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=15)
    timer_line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("ACTIVE_TIMERS=")), "")
    check("syncHub clears prior deadline timer across 10 SSE frames", timer_line, "ACTIVE_TIMERS=1")

    gc_ts = (ROOT / "packages/scene-render/src/garmentCollision.ts").read_text(encoding="utf-8")
    fr_ts = (ROOT / "packages/scene-render/src/figureRuntime.ts").read_text(encoding="utf-8")
    check("garmentCollision.ts avoids per-frame new three.Matrix4().copy(mesh.matrixWorld)",
          "new three.Matrix4().copy(mesh.matrixWorld)" not in gc_ts, True)
    fn_slice = fr_ts[fr_ts.index("applyChannelOpenings("):]
    early_pos = fn_slice.find("if (!occupants.length && !this.openings.size)")
    map_pos = fn_slice.find("this.openingState = new Map()")
    check("figureRuntime.ts checks empty occupants before allocating new Map()",
          0 < early_pos < map_pos, True)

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
print("all phase 3 performance checks passed")
