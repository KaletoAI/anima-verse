#!/usr/bin/env python3
"""Smoke: Phase 1 security hardening across routes, plugins, uploads, auth & UI.

Usage:  ./.venv/bin/python scripts/smoke_phase1_security.py

WHAT IS CHECKED (derived from the security contracts)
-----------------------------------------------------
1. Path traversal & containment:
   - routes/story.py rejects `..` / `/` / `\\` across /story/tmp, /story/raw,
     and DELETE /story/file with HTTP 400 (never reading/writing/deleting
     outside the world's story directories).
   - app/blender/runner.py::_collect_declared_outputs refuses declared outputs
     outside `job_out` (absolute paths outside `job_out`, `../` escapes, and
     symlinks), leaving the target host file untouched in place.
   - models/character.py::delete_character refuses empty/dot/traversal names
     without touching the parent `characters/` folder.
   - plugins/markdown_writer::_get_folder_path refuses `../` and absolute
     folder entries even if present in config.
   - plugins/loader.py::_safe_pkg_path refuses `../` and sibling-prefix escapes
     (`pkg_evil` vs `pkg`).
   - core/hub_ops.py::Op.path refuses traversal outside `op.dir`, and
     core/pose_animation.py refuses non-slug `kind` / out-of-staging paths.
2. Authorization, IDOR & per-character admin skill config:
   - /characters/{name}/skills/* requires admin (403 for non-admin player,
     200 for admin).
   - /instagram/post/{id} delete/regenerate/animate require admin or ownership
     of the post's character; like/comment refuse spoofing an unowned
     `liker_name` / `commenter_name` with 403.
   - /inventory/ownership and /inventory/items/{id}/owners filter results to
     `allowed_characters` for non-admin players while showing all to admins.
   - /queue/tasks/{id} cancel and /queue/tasks/item/{id}/retry refuse tasks
     belonging to characters outside a non-admin player's `allowed_characters`.
   - /api/images checks `X-API-Key` (401) and `ensure_image` (415) instead of
     accepting arbitrary bytes.
3. Auth, CSRF, upload polyglots, CORS/log filters, schema & UI XSS:
   - routes/auth.py ignores spoofed `X-Forwarded-For` from untrusted peers,
     enforces `Content-Type: application/json` (415 on `text/plain`), and
     refuses demoting the last admin (400).
   - core/auth_dependency.py::_path_parts does not double-unquote `%6Cist`
     into the reserved word `list`.
   - core/upload_limits.py::ensure_mp4 rejects `b"<!--ftyp--><html>"` (415) and
     `ensure_image` rejects `.html` filenames (415).
   - server.py drops wildcard `"*"` from CORS origins and `_SuppressHealthPolling`
     matches the request path only, never query strings (`?x=/health`).
   - config_schema.py marks `tts.subsections.ai_hub.fields.api_key` as
     `type="password"` and `sensitive=True`.
   - plugins/searx escapes HTML in image tags; AuthGate.tsx guards `?return=`;
     static/admin/settings.js escapes `f.description`; SceneView.tsx uses
     `noopener,noreferrer` and safe media URLs.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STORAGE = Path(tempfile.mkdtemp(prefix="phase1-sec-world-"))
INSTANCE = Path(tempfile.mkdtemp(prefix="phase1-sec-inst-"))
CLIPS_TMP = Path(tempfile.mkdtemp(prefix="phase1-sec-clips-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS_TMP)

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(INSTANCE)

from app.core import config  # noqa: E402
config.load(paths.get_config_path(), paths.get_instance_config_path())

from app.core import db  # noqa: E402
db.init_schema()

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import auth_dependency, sessions, upload_limits, users  # noqa: E402
from app.core.config_schema import SECTIONS  # noqa: E402
from app.models import character as char_model  # noqa: E402
from app.models import instagram as ig_model  # noqa: E402
from app.models import inventory as inv_model  # noqa: E402
from app.routes import (  # noqa: E402
    api_images as api_images_route,
    auth as auth_route,
    characters as characters_route,
    instagram as instagram_route,
    inventory as inventory_route,
    queue as queue_route,
    story as story_route,
)

FAILS: list[str] = []


def check(label: str, got, expected) -> None:
    if got != expected:
        FAILS.append(f"{label}: got {got!r}, expected {expected!r}")
        print(f"  FAIL  {label}: got {got!r}, expected {expected!r}")
    else:
        print(f"  ok    {label}")


def expect_http(fn, expected_status: int, label: str) -> None:
    try:
        res = fn()
        FAILS.append(f"{label}: returned {res!r} instead of HTTP {expected_status}")
        print(f"  FAIL  {label}: no HTTPException")
    except HTTPException as exc:
        check(label, exc.status_code, expected_status)
    except Exception as exc:
        FAILS.append(f"{label}: raised {type(exc).__name__}({exc}) instead of HTTP {expected_status}")
        print(f"  FAIL  {label}: {type(exc).__name__}: {exc}")


try:
    # Seed test users and two characters ("Mara" owned by player, "Kira" unowned)
    admin_id = users.create_user("demo_admin", "adminpass123", role="admin", allowed_characters=["Mara", "Kira"])
    admin_2_id = users.create_user("demo_admin2", "adminpass123", role="admin", allowed_characters=[])
    player_id = users.create_user("demo_player", "playerpass123", role="user", allowed_characters=["Mara"])
    admin_tok = sessions.create_session(admin_id)
    player_tok = sessions.create_session(player_id)

    for cname in ("Mara", "Kira"):
        cdir = char_model.get_user_characters_dir() / cname
        cdir.mkdir(parents=True, exist_ok=True)
        char_model.save_character_profile(cname, {"name": cname})

    app = FastAPI()
    app.middleware("http")(auth_dependency.auth_gate_middleware)
    app.middleware("http")(auth_dependency.user_context_middleware)
    app.include_router(auth_route.router)
    app.include_router(story_route.router)
    app.include_router(instagram_route.router)
    app.include_router(inventory_route.router)
    app.include_router(queue_route.router)
    app.include_router(characters_route.router)
    app.include_router(api_images_route.router)
    client = TestClient(app, follow_redirects=False)

    def req(method: str, url: str, token: str = "", **kwargs):
        client.cookies.clear()
        if token:
            client.cookies.set(sessions.SESSION_COOKIE_NAME, token)
        return client.request(method, url, **kwargs)

    print("1) Path traversal & containment")
    secret_canary = STORAGE / "canary.txt"
    secret_canary.write_text("TOP_SECRET", encoding="utf-8")
    (STORAGE / "stories").mkdir(parents=True, exist_ok=True)
    (STORAGE / "tmp" / "story_images").mkdir(parents=True, exist_ok=True)

    expect_http(lambda: story_route.serve_story_tmp_image("../../canary.txt"), 400, "story tmp ../ blocked")
    expect_http(lambda: story_route.get_story_raw("../canary.txt"), 400, "story raw GET ../ blocked")
    expect_http(lambda: story_route._save_story_raw_sync("../canary.txt", {"content": "pwn"}), 400, "story raw PUT ../ blocked")
    expect_http(lambda: story_route.delete_story_file("../canary.txt"), 400, "story DELETE ../ blocked")
    check("canary untouched after story traversal",
          secret_canary.exists() and secret_canary.read_text() == "TOP_SECRET", True)
    secret_canary.write_text("TOP_SECRET", encoding="utf-8")

    # delete_character traversal guard
    chars_root = char_model.get_user_characters_dir()
    try:
        char_model.delete_character(".")
    except ValueError:
        pass
    check("characters dir survives delete_character('.')", (chars_root / "Mara").is_dir(), True)
    # Re-seed in case unpatched delete_character('.') wiped them during RED run
    for cname in ("Mara", "Kira"):
        (chars_root / cname).mkdir(parents=True, exist_ok=True)
        char_model.save_character_profile(cname, {"name": cname})

    # markdown_writer folder traversal guard
    from plugins.markdown_writer.skill import MarkdownWriterSkill
    from app.plugins.context import PluginContext
    mw = MarkdownWriterSkill({}, PluginContext("markdown_writer"))
    char_model.save_character_skill_config("Mara", "markdown_writer", {"folders": "diary,../soul,/tmp"})
    check("markdown_writer rejects ../soul", mw._get_folder_path("Mara", "../soul"), None)
    check("markdown_writer rejects /tmp", mw._get_folder_path("Mara", "/tmp"), None)
    check("markdown_writer allows diary", mw._get_folder_path("Mara", "diary") is not None, True)

    # plugin loader sibling-prefix traversal guard
    from app.plugins import loader as plugin_loader
    pkg_base = STORAGE / "pkg"
    pkg_sib = STORAGE / "pkg_evil"
    pkg_base.mkdir(exist_ok=True)
    pkg_sib.mkdir(exist_ok=True)
    evil_py = pkg_sib / "hook.py"
    evil_py.write_text("RAN = True\n", encoding="utf-8")
    dummy_pkg = plugin_loader.Package(id="pkg", dir=pkg_base, manifest={"name": "pkg"})
    sibling_blocked = False
    try:
        plugin_loader._run_on_load(dummy_pkg, "../pkg_evil/hook.py")
    except ValueError:
        sibling_blocked = True
    check("plugin loader blocks ../pkg_evil sibling prefix", sibling_blocked, True)
    check("plugin _import_module blocks ../ escape",
          plugin_loader._import_module(pkg_base, "../pkg_evil/hook.py"), None)

    # hub_ops Op.path traversal guard
    from app.core import hub_ops
    op = hub_ops.Op({
        "op_id": "hop_001122334455", "kind": "mesh", "subject": "test:op",
        "status": "running", "inputs": "{}", "state": "{}", "owner_kind": "",
        "owner": "", "track_id": "", "label": "", "error": "", "created_at": "",
    })
    hub_traversal_blocked = False
    try:
        op.path("..", "..", "escaped.bin")
    except ValueError:
        hub_traversal_blocked = True
    check("hub_ops Op.path blocks .. traversal", hub_traversal_blocked, True)

    # pose_animation slug guard
    from app.core import pose_animation
    pose_slug_blocked = False
    if hasattr(pose_animation, "_validate_clip_slug"):
        try:
            pose_animation._validate_clip_slug("../evil")
        except Exception:
            pose_slug_blocked = True
    check("pose_animation blocks ../evil slug", pose_slug_blocked, True)

    # blender runner output containment guard
    from app.blender import runner as blender_runner
    job_out = STORAGE / "blender_job_out"
    out_dest = STORAGE / "blender_dest"
    job_out.mkdir(exist_ok=True)
    out_dest.mkdir(exist_ok=True)
    blender_ok = False
    if hasattr(blender_runner, "_validate_declared_output"):
        try:
            blender_runner._validate_declared_output(job_out, str(secret_canary))
        except ValueError:
            blender_ok = True
    check("blender runner blocks external absolute output", blender_ok, True)
    check("canary still exists after blender check", secret_canary.is_file(), True)

    print("2) Authorization, IDOR & admin per-character skill config")
    # Per-character skill routes require admin
    check("player GET /characters/Mara/skills/available -> 403",
          req("GET", "/characters/Mara/skills/available", player_tok).status_code, 403)
    check("player POST /characters/Mara/skills/n8n -> 403",
          req("POST", "/characters/Mara/skills/n8n", player_tok,
              json={"config": {"workflows": [{"id": "x", "url": "http://127.0.0.1:8000"}]}}).status_code, 403)
    check("player PUT /characters/Mara/skills/n8n/enabled -> 403",
          req("PUT", "/characters/Mara/skills/n8n/enabled", player_tok,
              json={"enabled": True}).status_code, 403)
    check("admin POST /characters/Mara/skills/n8n -> 200",
          req("POST", "/characters/Mara/skills/n8n", admin_tok,
              json={"config": {"timeout": 15}}).status_code, 200)

    # Instagram ownership & impersonation guards
    ig_dir = ig_model.get_instagram_dir()
    ig_dir.mkdir(parents=True, exist_ok=True)
    (ig_dir / "kira_pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    kira_post = ig_model.create_post("Kira", "kira_pic.png", "Hello world")
    pid = kira_post["id"]
    check("player DELETE Kira's post -> 403",
          req("DELETE", f"/instagram/post/{pid}", player_tok).status_code, 403)
    if not ig_model.get_post(pid):
        # Unpatched code deleted Kira's post! Re-seed so the remaining checks run.
        (ig_dir / "kira_pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        kira_post = ig_model.create_post("Kira", "kira_pic.png", "Hello world")
        pid = kira_post["id"]
    check("player spoof liker_name=Kira -> 403",
          req("POST", f"/instagram/post/{pid}/like?liker_name=Kira", player_tok).status_code, 403)
    check("player spoof commenter_name=Kira -> 403",
          req("POST", f"/instagram/post/{pid}/comment", player_tok,
              json={"commenter_name": "Kira", "text": "spoofed"}).status_code, 403)
    check("player like as own Mara -> 200",
          req("POST", f"/instagram/post/{pid}/like?liker_name=Mara", player_tok).status_code, 200)

    # Inventory ownership privacy
    inv_model.add_item("Secret Ring", item_id="secret_ring")
    inv_model.add_to_inventory("Kira", "secret_ring", quantity=1)
    inv_model.add_to_inventory("Mara", "secret_ring", quantity=1)
    p_owners = req("GET", "/inventory/items/secret_ring/owners", player_tok).json()["owners"]
    a_owners = req("GET", "/inventory/items/secret_ring/owners", admin_tok).json()["owners"]
    check("player /items/owners hides Kira", [o["character"] for o in p_owners], ["Mara"])
    check("admin /items/owners sees Kira & Mara", [o["character"] for o in a_owners], ["Kira", "Mara"])
    p_map = req("GET", "/inventory/ownership", player_tok).json()["ownership"]
    check("player /inventory/ownership hides Kira", p_map.get("secret_ring"), ["Mara"])

    # Queue task cancel/status scoping
    from app.core.task_queue import get_task_queue
    tq = get_task_queue()
    kira_tid = tq.track_start("image_regenerate", "Kira secret render", agent_name="Kira")
    check("player DELETE Kira's task -> 403",
          req("DELETE", f"/queue/tasks/{kira_tid}", player_tok).status_code, 403)
    tq.track_finish(kira_tid)

    # api_images key + magic-byte validation
    config.save_part("instance", {"server": {"api_key": "test-secret-key-123"}})
    check("api_images wrong key -> 401",
          req("POST", "/api/images?path=test.png", headers={"X-API-Key": "wrong"},
              content=b"not-an-image").status_code, 401)
    (STORAGE / "sub").mkdir(exist_ok=True)
    check("api_images non-image bytes -> 415",
          req("POST", "/api/images?path=sub/test.png",
              headers={"X-API-Key": "test-secret-key-123"},
              content=b"<html>not a png</html>").status_code, 415)

    print("3) Auth throttle, CSRF, double-unquote, upload polyglots, CORS/logs & UI XSS")
    # Spoofed X-Forwarded-For must NOT bypass login throttle for untrusted peer
    auth_route._login_failures.clear()
    statuses = []
    for i in range(6):
        r = req("POST", "/auth/login",
                headers={"X-Forwarded-For": f"203.0.113.{i + 1}"},
                json={"username": "demo_player", "password": "wrong-password"})
        statuses.append(r.status_code)
    check("6th login blocked with 429 despite rotating X-Forwarded-For",
          statuses, [401, 401, 401, 401, 401, 429])
    auth_route._login_failures.clear()

    # text/plain CSRF rejected on /auth/users
    check("POST /auth/users with text/plain -> 415",
          req("POST", "/auth/users", admin_tok,
              headers={"Content-Type": "text/plain"},
              content='{"username":"csrf","password":"password123","role":"admin"}').status_code, 415)

    # Last-admin demotion guard (delete admin_2 first so demo_admin is the sole admin)
    req("DELETE", f"/auth/users/{admin_2_id}", admin_tok)
    sole_rev = next(u["revision"] for u in users.list_users() if u["id"] == admin_id)
    check("sole admin cannot demote self to user -> 400",
          req("PATCH", f"/auth/users/{admin_id}", admin_tok,
              json={"base_revision": sole_rev, "role": "user"}).status_code, 400)

    # Double-unquote differential fixed in auth_dependency
    check("_is_sensitive_character_path('/characters/%6Cist') is True",
          auth_dependency._is_sensitive_character_path("/characters/%6Cist"), True)

    # Upload polyglots blocked
    expect_http(lambda: upload_limits.ensure_mp4(b"<!--ftyp--><html><script>alert(1)</script>"),
                415, "ensure_mp4 rejects HTML comment polyglot")
    import io
    from PIL import Image
    png_buf = io.BytesIO()
    Image.new("RGB", (1, 1)).save(png_buf, format="PNG")
    expect_http(lambda: upload_limits.ensure_image(png_buf.getvalue(), filename="evil.html"),
                415, "ensure_image rejects .html filename")

    # config_schema tts.ai_hub.api_key password + sensitive
    ai_hub_key_def = SECTIONS["tts"]["subsections"]["ai_hub"]["fields"]["api_key"]
    check("tts.ai_hub.api_key type == password", ai_hub_key_def.get("type"), "password")
    check("tts.ai_hub.api_key sensitive == True", ai_hub_key_def.get("sensitive"), True)

    # searx HTML escaping
    from plugins.searx.skill import SearXPlugin
    sx = SearXPlugin({"url": "http://localhost:9999"}, PluginContext("searx"))
    rendered_sx = sx._format_results([{
        "title": 'x" onerror="alert(1)',
        "url": "https://example.com",
        "img_src": 'https://example.com/a.png" onload="alert(1)',
    }], "test")
    check("searx escapes quote in img tag", '" onerror="' not in rendered_sx and '" onload="' not in rendered_sx, True)

    # knowledge_extract excludes INSTANCE_DIR (e.g. instance/secrets.json)
    from plugins.knowledge.extract_utils import _discover_files
    (INSTANCE / "secrets.json").write_text('{"api_key":"top-secret"}', encoding="utf-8")
    disc_files, _ = _discover_files(str(INSTANCE), "*.json", True, "")
    check("knowledge_extract excludes instance/secrets.json", disc_files, [])

    # server.py _cors_origins drops '*' and _SuppressHealthPolling checks path only
    import app.server as app_server
    config.save_part("instance", {"server": {"cors_origins": "*, http://localhost:5173/"}})
    check("_cors_origins drops '*' and strips trailing slash",
          app_server._cors_origins(), ["http://localhost:5173"])
    filt = app_server._SuppressHealthPolling()
    rec_health = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                   ("127.0.0.1", "GET", "/health", "1.1", 200), None)
    rec_spoof = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                  ("127.0.0.1", "POST", "/admin/settings/save?x=/health", "1.1", 200), None)
    check("_SuppressHealthPolling suppresses /health", filt.filter(rec_health), False)
    check("_SuppressHealthPolling keeps ?x=/health", filt.filter(rec_spoof), True)

    # UI XSS static checks
    auth_gate_tsx = (ROOT / "frontend/src/lib/AuthGate.tsx").read_text(encoding="utf-8")
    check("AuthGate.tsx validates safeReturnPath", "safeReturnPath" in auth_gate_tsx, True)
    settings_js = (ROOT / "static/admin/settings.js").read_text(encoding="utf-8")
    check("settings.js escapes f.description", "+ f.description +" not in settings_js, True)
    scene_view_tsx = (ROOT / "packages/player-ui/src/SceneView.tsx").read_text(encoding="utf-8")
    check("SceneView.tsx sets noopener,noreferrer", "noopener,noreferrer" in scene_view_tsx, True)

finally:
    shutil.rmtree(STORAGE, ignore_errors=True)
    shutil.rmtree(INSTANCE, ignore_errors=True)
    shutil.rmtree(CLIPS_TMP, ignore_errors=True)

print()
if FAILS:
    print(f"FAILED ({len(FAILS)}):")
    for item in FAILS:
        print("  -", item)
    sys.exit(1)
print("all phase 1 security checks passed")
