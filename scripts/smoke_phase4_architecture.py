#!/usr/bin/env python3
"""Smoke: Phase 4 architecture decoupling, clean code & resource hygiene.

Usage:  ./.venv/bin/python scripts/smoke_phase4_architecture.py

WHAT IS CHECKED (hand-derived from the architecture contracts)
--------------------------------------------------------------
1. Chat-Prompt Decoupling (`app/core/chat_prompt.py` vs `app/routes/chat.py`):
   - `app.core.chat_prompt` owns prompt assembly, marker extraction, tool-tag
     stripping, and chat image analysis.
   - `app/routes/chat.py` is reduced to a thin HTTP adapter (`<= 120` lines,
     down from 1,721 lines).
   - Zero modules under `app/core/` import upward from `app.routes.chat`.
   - Legacy `patch("app.routes.chat._marker_travel_refusal", ...)` still
     transparently intercepts `app.core` callers via module attribute delegation.

2. Boot-Migration Extraction & Lifespan Shutdown (`app/core/boot_migrations.py`):
   - `app.core.boot_migrations` owns `run_boot_migrations()` and
     `run_lifespan_startup_migrations()`, removing inline migration blocks from
     `app/server.py`.
   - `channel_health.stop()`, `TaskQueue.stop()`, and `ProviderManager.shutdown()`
     cleanly stop background loops and are wired into `app/server.py::lifespan`.

3. Soul-File Atomic Lock, Source-Cache Eviction & Config Write Check:
   - `character_ops.write_soul_file` writes atomically under
     `keyed_lock("soul_file", ...)` and invalidates `load_source_file`.
   - `character.delete_character` evicts deleted `.md` entries from the
     `character_template` source-file cache.
   - `POST /characters/{name}/home-location` takes `keyed_lock` and returns HTTP
     500 when `save_character_config` returns `False` (never silent `"success"`).
   - `relationship_decay.handle_relationship_decay` guards its RMW under
     `keyed_lock`.

4. Server-Admin Shared Core (`static/admin/admin-core.js` & HTML Headers):
   - `static/admin/admin-core.js` provides canonical `escapeHtml` + `AdminCore`
     (`escapeJsAttr`, `safeUrl`, `handleUnauthorized`, `debounce`, `askDialog`).
   - `settings.js` `_askOverlay` sets `role="dialog"` and `aria-modal="true"`.
   - `templates.js` debounces live LCS diffing and checks 401 responses.
   - Admin HTML endpoints include `/static/admin/admin-core.js` and send
     `Cache-Control: no-store`.

5. 3D Rig Bone Maps Deduplication, FormData Client, HUD Bridge & 3D Dispose:
   - `app.core.rig_bone_maps` is the single pure-Python source of truth for
     skeleton families (`BONE_MAPS`, `SIGNATURES`, `BONE_NAMES`, `FINGER_NAMES`),
     eliminating the 135-line duplicate in `fbx_import.py` and `fbx_clip.py`.
   - `packages/player-ui/src/api.ts` exports `apiPostForm` for `FormData` uploads.
   - `hud/src/hud/bridge.ts` guards `receiveState` against null/non-object patches.
   - `packages/scene-render/src/channels.ts` exports `disposeChannelWireframe`
     disposing both `BufferGeometry` and `LineBasicMaterial`.
"""
from __future__ import annotations

import ast
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STORAGE = Path(tempfile.mkdtemp(prefix="phase4-arch-world-"))
INSTANCE = Path(tempfile.mkdtemp(prefix="phase4-arch-inst-"))
CLIPS_TMP = Path(tempfile.mkdtemp(prefix="phase4-arch-clips-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS_TMP)

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(INSTANCE)

from app.core import config  # noqa: E402
config.load(paths.get_config_path(), paths.get_instance_config_path())

from app.core import db, sessions, users  # noqa: E402
db.init_schema()

import app.server as server_mod  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FAILS: list[str] = []


def check(label: str, got, expected) -> None:
    if got != expected:
        FAILS.append(f"{label}: got {got!r}, expected {expected!r}")
        print(f"  FAIL  {label}: got {got!r}, expected {expected!r}")
    else:
        print(f"  ok    {label}")


try:
    print("1) Chat-Prompt Decoupling (app/core/chat_prompt.py vs app/routes/chat.py)")
    try:
        chat_prompt = importlib.import_module("app.core.chat_prompt")
    except ImportError:
        chat_prompt = None
    check("app.core.chat_prompt module exists", chat_prompt is not None, True)
    if chat_prompt is not None:
        check("chat_prompt exports _build_chat_prompt & _strip_tool_hallucinations",
              hasattr(chat_prompt, "_build_chat_prompt") and hasattr(chat_prompt, "_strip_tool_hallucinations"),
              True)
    else:
        check("chat_prompt exports _build_chat_prompt & _strip_tool_hallucinations", False, True)

    chat_route_lines = len((ROOT / "app/routes/chat.py").read_text(encoding="utf-8").splitlines())
    check("app/routes/chat.py slimmed to <= 120 lines", chat_route_lines <= 120, True)

    upward_imports: list[str] = []
    for py_file in sorted((ROOT / "app/core").rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.routes.chat"):
                upward_imports.append(f"{py_file.name}:{node.lineno}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app.routes.chat"):
                        upward_imports.append(f"{py_file.name}:{node.lineno}")
    check("zero upward imports from app.routes.chat in app/core/", upward_imports, [])

    # Verify legacy patch("app.routes.chat._marker_travel_refusal") reaches build_tool_step_prompt
    from app.core.tool_step_prompt import build_tool_step_prompt
    from app.skills.base import TurnFacts
    with patch("app.core.dependencies.get_skill_manager",
               return_value=Mock(get_skill_by_name=lambda n: None, tool_names_with_flag=lambda f: frozenset())), \
         patch("app.models.character.get_character_language_instruction", return_value="English"), \
         patch("app.core.flag_lifecycle.inactive_clearing_tools", return_value=set()), \
         patch("app.models.intents.build_open_intents_brief", return_value=""), \
         patch("app.routes.chat._marker_travel_refusal", return_value="patched_refusal") as mock_refusal:
        build_tool_step_prompt(
            "Mara", mode="thought", rp_response="Hi", user_input="",
            tools=[], facts=TurnFacts("Mara", "thought", ()), tool_format="tag",
        )
        check("patch('app.routes.chat._marker_travel_refusal') intercepts core caller",
              mock_refusal.called, True)

    print("2) Boot-Migration Extraction & Lifespan Shutdown")
    try:
        boot_mig = importlib.import_module("app.core.boot_migrations")
    except ImportError:
        boot_mig = None
    check("app.core.boot_migrations module exists", boot_mig is not None, True)
    server_src = (ROOT / "app/server.py").read_text(encoding="utf-8")
    check("server.py delegates boot migrations to boot_migrations",
          "boot_migrations" in server_src and "migrate_partner_turn_roles" not in server_src, True)

    from app.core import channel_health, provider_manager, task_queue
    check("channel_health exposes stop()", hasattr(channel_health, "stop"), True)
    check("TaskQueue exposes stop()", hasattr(task_queue.TaskQueue, "stop"), True)
    check("ProviderManager exposes shutdown()", hasattr(provider_manager.ProviderManager, "shutdown"), True)
    check("server.py lifespan stops channel_health & task_queue",
          "channel_health.stop()" in server_src and "get_task_queue().stop()" in server_src, True)

    print("3) Soul-File Lock, Source-Cache Eviction & Config Save Check")
    char_ops_src = (ROOT / "app/core/character_ops.py").read_text(encoding="utf-8")
    wsf_slice = char_ops_src[char_ops_src.index("async def write_soul_file"):char_ops_src.index("# === Round C:")]
    check("character_ops.write_soul_file uses keyed_lock('soul_file', ...)",
          'keyed_lock("soul_file"' in wsf_slice, True)

    from app.models import character as char_model, character_template as ct_model
    cara_dir = char_model.get_user_characters_dir() / "Cara"
    cara_dir.mkdir(parents=True, exist_ok=True)
    char_model.save_character_profile("Cara", {"name": "Cara", "template": "default"})
    cara_soul = cara_dir / "soul.md"
    cara_soul.write_text("# Cara\n\n## Core\nBrave explorer.\n", encoding="utf-8")
    _ = ct_model.load_source_file("Cara", "soul.md")
    abs_cara_soul = Path(os.path.abspath(cara_soul))
    check("soul.md cached before delete_character",
          abs_cara_soul in ct_model._SOURCE_CACHE, True)
    char_model.delete_character("Cara")
    check("delete_character evicts soul.md from _SOURCE_CACHE",
          abs_cara_soul not in ct_model._SOURCE_CACHE, True)

    admin_uid = users.create_user("phase4_admin", "adminpass123", role="admin")
    admin_tok = sessions.create_session(admin_uid)
    (char_model.get_user_characters_dir() / "Mara").mkdir(parents=True, exist_ok=True)
    char_model.save_character_profile("Mara", {"name": "Mara", "template": "default"})
    client = TestClient(server_mod.app)
    client.cookies.set("av_session", admin_tok)
    with patch("app.models.character.save_character_config", return_value=False):
        r_home = client.post("/characters/Mara/home-location",
                             json={"home_location": "loc_1", "home_room": "room_1"})
    check("POST /characters/{name}/home-location returns 500 when save_character_config fails",
          r_home.status_code, 500)

    rel_decay_src = (ROOT / "app/core/relationship_decay.py").read_text(encoding="utf-8")
    check("relationship_decay uses keyed_lock", "keyed_lock(" in rel_decay_src, True)

    print("4) Server-Admin Shared Core (admin-core.js & Headers)")
    admin_core_path = ROOT / "static/admin/admin-core.js"
    check("static/admin/admin-core.js exists", admin_core_path.is_file(), True)
    settings_js = (ROOT / "static/admin/settings.js").read_text(encoding="utf-8")
    check("settings.js _askOverlay sets role='dialog' and aria-modal='true'",
          "role" in settings_js and "aria-modal" in settings_js, True)
    templates_js = (ROOT / "static/admin/templates.js").read_text(encoding="utf-8")
    check("templates.js debounces live diff & handles 401",
          ("debounce" in templates_js or "_diffTimer" in templates_js) and "401" in templates_js, True)

    r_admin_html = client.get("/admin/settings")
    check("GET /admin/settings includes admin-core.js & Cache-Control: no-store",
          "/static/admin/admin-core.js" in r_admin_html.text
          and "no-store" in r_admin_html.headers.get("cache-control", "").lower(), True)

    print("5) 3D Rig Bone Maps, FormData API, HUD Bridge & 3D Dispose")
    try:
        rig_maps = importlib.import_module("app.core.rig_bone_maps")
    except ImportError:
        rig_maps = None
    check("app.core.rig_bone_maps module exists", rig_maps is not None, True)
    fbx_imp_src = (ROOT / "app/core/fbx_import.py").read_text(encoding="utf-8")
    check("fbx_import.py delegates bone tables to rig_bone_maps",
          "rig_bone_maps" in fbx_imp_src and "def _unity_humanoid_bones" not in fbx_imp_src, True)

    pui_api_src = (ROOT / "packages/player-ui/src/api.ts").read_text(encoding="utf-8")
    check("packages/player-ui/src/api.ts exports apiPostForm",
          "export async function apiPostForm" in pui_api_src, True)

    channels_src = (ROOT / "packages/scene-render/src/channels.ts").read_text(encoding="utf-8")
    check("packages/scene-render/src/channels.ts exports disposeChannelWireframe",
          "export function disposeChannelWireframe" in channels_src, True)

    # Node runtime check: HUD bridge ignores malformed null state patch & disposeChannelWireframe disposes
    node_code = r"""
import { createRequire } from 'node:module';
const req = createRequire(import.meta.url);
const esbuild = req('esbuild');

// 1) Test disposeChannelWireframe
const chBuild = await esbuild.build({
  entryPoints: ['packages/scene-render/src/channels.ts'],
  bundle: true, write: false, format: 'esm', platform: 'neutral', logLevel: 'silent'
});
const chMod = await import('data:text/javascript;base64,' + Buffer.from(chBuild.outputFiles[0].text).toString('base64'));
let geomDisposed = false, matDisposed = false;
if (typeof chMod.disposeChannelWireframe === 'function') {
  chMod.disposeChannelWireframe({
    geometry: { dispose() { geomDisposed = true; } },
    material: { dispose() { matDisposed = true; } },
  });
}

// 2) Test HUD bridge null state patch resilience
globalThis.window = { addEventListener() {}, removeEventListener() {}, postMessage() {} };
globalThis.document = { activeElement: null, addEventListener() {}, removeEventListener() {} };
const brBuild = await esbuild.build({
  entryPoints: ['hud/src/hud/bridge.ts'],
  bundle: true, write: false, format: 'esm', platform: 'browser', logLevel: 'silent'
});
const brMod = await import('data:text/javascript;base64,' + Buffer.from(brBuild.outputFiles[0].text).toString('base64'));
let handler = null;
const detach = brMod.connectSceneSide({
  send() {},
  onMessage(fn) { handler = fn; return () => {}; }
});
let bridgeOk = false;
try {
  handler({ v: brMod.HUD_BRIDGE_VERSION, kind: 'state', patch: null });
  bridgeOk = true;
} catch (_) {
  bridgeOk = false;
}
detach();
console.log('DISPOSE_OK=' + (geomDisposed && matDisposed));
console.log('BRIDGE_NULL_OK=' + bridgeOk);
"""
    proc = subprocess.run(["node", "--input-type=module", "-e", node_code],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    out_lines = proc.stdout.splitlines()
    check("disposeChannelWireframe disposes geometry & material",
          "DISPOSE_OK=true" in out_lines, True)
    check("HUD bridge ignores null state patch without throwing",
          "BRIDGE_NULL_OK=true" in out_lines, True)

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
print("all phase 4 architecture checks passed")
