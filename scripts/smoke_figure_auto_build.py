#!/usr/bin/env python3
"""Build automatically — today's triggers run the Build, a mode change only
marks (plan docs/superpowers/plans/2026-11-12-unified-worn-pieces.md Task 8,
rulings 7a/7b; ``app/core/figure_build.py`` ``auto_build_on`` / ``request`` /
``wearers`` / ``set_auto_build``, ``model_refs.schedule_outfit_render``'s
Build timer, ``garments.after_base_model`` / ``base_body.after_mesh_item_ready``
as requests, the routes ``POST /characters/{c}/figure/auto-build``,
``GET /inventory/items/{id}/wearers``, ``POST /inventory/items/{id}/build-wearers``).

Usage:
    ./.venv/bin/python scripts/smoke_figure_auto_build.py

Runs against a THROWAWAY storage + instance directory — no world, no hub, no
GPU, no server. The "world" part uses the real resolver, the real plan, the
real queue of ``figure_build.start`` and the real inventory; only the Build's
run body (``figure_build._run``) is a recorder (it can be held in flight per
character), the render threads (``model_refs._fire_kinds``,
``model_refs.trigger_now``) are recorders and the debounce is 0.1 s. Kira and
Kai are on the base-body pipeline with nothing of their outfits built, so their
real plan always has steps an automatic Build runs; their plain body counts as
current (``base_body.base_refresh_plan`` stubbed: section [9] covers outdated
and missing bases). (Mara, a human with the pipeline switch
off, left with Task 11h — that state no longer exists.)

Expected, by hand from the brief:

[1] Auto on (no ``figure_auto_build`` key = on): Kira equips the blouse (by hand; a change nobody made by hand waits 10
    minutes, ``smoke_everyday_changes``) →
    after the debounce ONE run, ``(Kira, "outfit_change", automatic)``; the
    reference renders fired for Kira are none (the T-pose is the Build's, the
    default pose is made on demand only; no ``trigger_now(("tpose",))``).
[2] Auto off (``set_auto_build(Kira, False)``): Kira equips the skirt → no
    run after the debounce; ``figure.pending_changes(Kira)`` is not empty; a
    manual ``start`` → "started", run ``(Kira, "manual", manual)``; a manual
    run held in flight, auto switched ON and OFF again meanwhile → the run is
    still going (``state.running``) and ends once released. ``auto_build_on``
    is False also with auto on while the world switch
    (``model_ref_renders_enabled``) is off.
[3] ``garments.after_base_model(Kira)`` → ``request(Kira, "body_change")``;
    ``base_body.after_mesh_item_ready(Kira, blouse)`` (worn) →
    ``request(Kira, "piece_ready")``; for an item Kira does not wear → no
    request. With auto off both answer False and no run starts.
[4] Review Focus 1: the blouse (in_body) is worn by Kai and Kira; Kai's Build
    is in flight. Before: each wearer has a pending change ``blouse`` wanted
    ``in_body`` (left off: no body shape yet — A224, it used to be painted and
    delivered). ``update_item(blouse, outfit_piece.mesh_mode="own_mesh")``
    → no new run, no render invalidation, Kai still running with 0
    follow-ups; each wearer keeps the same change keys and the ``blouse``
    change now wants ``own_mesh``. ``GET …/wearers`` (admin) → both,
    each ``changes >= 1``, mode ``own_mesh``, each row with its own
    ``hub_jobs`` and ``steps`` (labels) whose sum is the total (T9; None
    when one is unknown); ``POST …/build-wearers`` →
    ``{Kai: "queued", Kira: "started"}``.
[5] An item nobody wears → ``wearers == []``, GET cost ``hub_jobs == 0``.
[6] Auth through the real gate (stubbed session): a player allowed to see
    Kira → 403 on GET wearers, POST build-wearers and POST
    …/figure/auto-build; admin POST auto-build ``{enabled: false}`` →
    ``{"auto_build": false}`` and the profile key stored False.
[7] Ruling 7a (the stubbed world of ``smoke_figure_build_plan``: hair wanted
    HairDeck, its chain failed for its fsig, the model built as delivered; the
    hair step is named after the worn hairstyle — the fixture's item "Hair" —
    since plan 2026-11-12-unified-worn-pieces Task 13, and a Build no longer
    makes a hair item in its hair step: ``ensure_hairstyle`` runs before the
    plan, stubbed by ``smoke_figure_build_plan``):
    ``plan(explicit=False)`` (automatic) = ``[hair]`` with ``failed`` set, label "… — failed — Retry",
    jobs 1 — what its retry spends (the stubbed HairDeck estimate 1; Ruling A25, T15-F1: a manual Build runs
    it) → cost of that plan 1, of what an automatic Build runs (``_runnable``) 0; an automatic ``start`` → "current"; GET status
    ``failed``, hair row ``failed``; ``plan(explicit=True)`` (the default:
    the Build button's plan) = hair, fits, assemble; a manual Build runs ``run_queued(…, explicit=True)``, then the
    refit and the assembly. While it retries the chain its track label reads
    "Build · Kira (1/3 Hair · Hair (HairDeck) — retrying)" (step 1 of hair, fits,
    assemble; T8 concern 7 — not "… — failed — Retry"), and
    ``running_label(False)`` keeps the plan label (an automatic Build never
    runs it). The cached hair failure next to other work (the
    outfit's views missing, no outfit model), automatic: the views (copies),
    the model and the assembly run, the hair chain does NOT run, ``failed["hair"]`` is the
    cached error. (Was: base older there, the plain body ran — ruling 8a.)
[9] Ruling 8a (amended 2026-11-28, decision E1) — an automatic Build never
    refreshes an outdated stored plain body, and builds a missing plain body
    like a manual one (the stubbed world of ``smoke_figure_build_plan``; plain
    body 6 hub jobs = views 4 + mesh + rig):
    (a) base older (``older_prompts``), the outfit's views missing
        (they read the stale base): the manual plan = plain_body (6, manual
        "Base body outdated — Build to refresh"), views (0: copies, A224),
        assemble (0) → 6; the automatic plan
        lists the same plain_body (the UI's pending change) then views
        (0), assemble (0); its runnable steps are
        views + assemble. ``request(Kira, "outfit_change")`` (auto on) →
        True; the run calls dressed, model, schedule — NO base_images /
        base_model; failed {}, skipped []. GET: status "changes", cost
        steps[0] = plain_body with that manual note and jobs 6, hub_jobs 6;
        the body change's note (``figure.BASE_OUTDATED``) is the same text.
        A manual ``start`` then → base_images, base_model, model, schedule
        (the copies the automatic run made count for the stub; the assembly
        copies what is missing itself, ``ensure_figure_views``).
    (b) no base (``missing``), the outfit's views missing, no model: both the
        automatic and the manual plan = [plain_body (6, manual ""), views (0),
        assemble (0)] → 6; ``start(automatic=True)`` → "started", and after
        ``wait_idle`` the producer calls (without "slot") are
        ``["base_images", "base_model", "dressed", "model no-prepare",
        "schedule"]`` (derived by hand from ``smoke_figure_build_plan``'s
        fixture: ``views=()`` puts ``views`` in the plan, so step 1
        ``plain_body`` runs ``base_images`` + ``base_model``, step 2 ``views``
        runs ``dressed``, and step 3 ``assemble`` runs ``model no-prepare`` +
        ``schedule``; in [9a]'s manual follow-up ``dressed`` had already run in
        the prior automatic pass and put the key in ``W.views`` / ``W.made``).
    (c) fresh missing-base world with Build automatically on:
        ``request(Kira, "outfit_change")`` → True and the same producer calls
        ``["base_images", "base_model", "dressed", "model no-prepare",
        "schedule"]``.
[8] Fails on the old code: at 8076597d ``figure_build.py`` has no
    ``def request(`` / ``def wearers(``, ``routes/inventory.py`` no
    ``/wearers`` route, ``schedule_outfit_render`` no Build timer, and
    ``garments.after_base_model`` enqueues chains itself. At e949c4e1 (before
    ruling 8a) ``_runnable`` knows no ``manual`` step. At d170100b7 (before
    decision E1) ``plan(explicit=False)`` returned early after ``plain_body``
    (``if no_base and not explicit:\n            return steps``) with
    ``manual=figure.BASE_MISSING if no_base else figure.BASE_OUTDATED``.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

BASELINE = "8076597d"
RULING_8A_BASE = "e949c4e1"
E1_BASE = "d170100b7"
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"[:300]))
    if not ok:
        FAILS.append(label)


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def setup(root: Path):
    os.environ["STORAGE_DIR"] = str(root / "world")
    os.environ["INSTANCE_DIR"] = str(root / "instance")
    os.environ["ANIMATION_CLIPS_DIR"] = str(root / "clips")
    os.environ["ANIMATION_RIG_FILE"] = str(root / "reference.fbx")
    from app.core import paths
    paths.init(root / "world")
    paths.init_instance(root / "instance")
    paths.get_config_path().write_text(json.dumps({"packages": {"enabled": "human"}}))
    from app.core import config
    config.load(paths.get_config_path(), instance_path=root / "instance/config.json")
    from app.core import db
    db.init_schema()
    plugins = root / "plugins"
    shutil.copytree(ROOT / "plugins" / "human", plugins / "human")
    from app.plugins.loader import discover_packages
    discover_packages(plugins, force=True)


# --- The world part (real plan, real queue, a recording run body) ----------------------------

RUNS = []                 # (name, reason, "auto" | "manual")
HOLD = {}                 # name -> (entered Event, release Event)
FIRED = []                # (name, kinds) of the render threads
NOW = []                  # trigger_now calls (name, kinds)
REQUESTS = []             # (name, trigger, result)


def install_world_stubs():
    from app.core import figure_build as fb, model_refs

    def run(name, reason, *, automatic=False):
        RUNS.append((name, reason, "auto" if automatic else "manual"))
        hold = HOLD.get(name)
        if hold:
            hold[0].set()
            hold[1].wait(10)
    fb._run = run
    model_refs._fire_kinds = lambda name, kinds, force=False, tpose_view=None: FIRED.append((name, tuple(kinds)))
    model_refs.trigger_now = lambda name, kinds=None, **kw: NOW.append((name, kinds))
    model_refs._debounce_seconds = lambda: 0.1
    real_request = fb.request

    def request(name, trigger):
        result = real_request(name, trigger)
        REQUESTS.append((name, trigger, result))
        return result
    fb.request = request


def idle(name):
    from app.core import figure_build as fb
    return wait_for(lambda: not fb.state(name)["running"])


def world_section():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import auth_dependency, base_body, figure, figure_build as fb, garments, model_refs
    from app.models import inventory
    from app.models.character import get_character_profile, save_character_profile
    from app.routes import figure as figure_route, inventory as inventory_route

    install_world_stubs()
    # Plain body counts as current in the trigger/queue world checks (section [9] covers outdated and missing bases).
    base_body.base_refresh_plan = lambda c, profile=None, missing=False: {
        "signature": "", "views": [], "model": False, "reason": ""}
    human = {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}
    for name in ("Kira", "Kai"):
        check(f"create {name}", save_character_profile(name, dict(human), create_new=True), True)

    def piece(name, slot, mode="in_body"):
        return inventory.add_item(name=name, category="outfit_piece", prompt_fragment=f"a {name.lower()}",
                                  outfit_piece={"slots": [slot], "covers": [], "outfit_types": ["casual"],
                                                "mesh_mode": mode})["id"]
    blouse, skirt, scarf, hat = piece("Blouse", "top"), piece("Skirt", "bottom"), piece("Scarf", "neck"), \
        piece("Hat", "head")
    for name in ("Kira", "Kai"):
        for iid in (blouse, skirt, scarf, hat):
            inventory.add_to_inventory(name, iid)

    print("[1] auto on: an outfit change runs the Build after the debounce")
    check("[1] auto_build_on(Kira) without the key", fb.auto_build_on("Kira"), True)
    check("[1] Kira equips the blouse", inventory.equip_piece("Kira", blouse, source="wardrobe_ui")["status"], "ok")
    check("[1] one run after the debounce", wait_for(lambda: len(RUNS) >= 1), True)
    time.sleep(0.3)
    check("[1] runs", RUNS, [("Kira", "outfit_change", "auto")])
    check("[1] Kira's renders: none", [k for n, k in FIRED if n == "Kira"], [])
    check("[1] no trigger_now for Kira", [c for c in NOW if c[0] == "Kira"], [])
    check("[1] still one run", len(RUNS), 1)
    check("[1] Kira idle", idle("Kira"), True)

    print("[2] auto off: the change only stays marked; a manual Build still runs")
    RUNS.clear()
    check("[2] set_auto_build(Kira, False)", fb.set_auto_build("Kira", False), True)
    check("[2] profile key", (get_character_profile("Kira") or {}).get("figure_auto_build"), False)
    check("[2] auto_build_on(Kira)", fb.auto_build_on("Kira"), False)
    check("[2] Kira equips the skirt", inventory.equip_piece("Kira", skirt, source="wardrobe_ui")["status"], "ok")
    time.sleep(0.5)
    check("[2] no run", RUNS, [])
    check("[2] pending_changes not empty", bool(figure.pending_changes("Kira")), True)
    check("[2] manual start", fb.start("Kira", reason="manual")["status"], "started")
    check("[2] the manual run", wait_for(lambda: RUNS == [("Kira", "manual", "manual")]), True)
    check("[2] idle", idle("Kira"), True)
    entered, release = threading.Event(), threading.Event()
    HOLD["Kira"] = (entered, release)
    check("[2] manual start (held)", fb.start("Kira", reason="manual")["status"], "started")
    check("[2] in flight", entered.wait(5), True)
    fb.set_auto_build("Kira", True)
    fb.set_auto_build("Kira", False)
    check("[2] still running after auto was switched off", fb.state("Kira")["running"], True)
    release.set()
    check("[2] the run ended", idle("Kira"), True)
    HOLD.pop("Kira")
    saved_cfg = model_refs._cfg
    model_refs._cfg = lambda key, default=None: False if key == "model_ref_renders_enabled" else saved_cfg(key, default)
    check("[2] world switch off: auto_build_on(Kai) False", fb.auto_build_on("Kai"), False)
    model_refs._cfg = saved_cfg
    check("[2] world switch on again: auto_build_on(Kai)", fb.auto_build_on("Kai"), True)

    print("[3] body change / piece ready -> request")
    RUNS.clear()
    fb.set_auto_build("Kira", True)
    saved_base = base_body.current_base
    base_body.current_base = lambda name, profile=None: ("bsig", "sha") if name == "Kira" else None
    try:
        REQUESTS.clear()
        check("[3] after_base_model", garments.after_base_model("Kira"), True)
        check("[3] request body_change", REQUESTS, [("Kira", "body_change", True)])
        check("[3] idle", idle("Kira"), True)
        REQUESTS.clear()
        check("[3] after_mesh_item_ready (worn)", base_body.after_mesh_item_ready("Kira", blouse), True)
        check("[3] request piece_ready", REQUESTS, [("Kira", "piece_ready", True)])
        check("[3] idle", idle("Kira"), True)
        REQUESTS.clear()
        check("[3] after_mesh_item_ready (not worn)", base_body.after_mesh_item_ready("Kira", hat), False)
        check("[3] no request", REQUESTS, [])
        check("[3] runs", RUNS, [("Kira", "body_change", "auto"), ("Kira", "piece_ready", "auto")])
        RUNS.clear()
        fb.set_auto_build("Kira", False)
        check("[3] auto off: after_base_model", garments.after_base_model("Kira"), False)
        check("[3] auto off: after_mesh_item_ready", base_body.after_mesh_item_ready("Kira", blouse), False)
        time.sleep(0.2)
        check("[3] auto off: no run", RUNS, [])
        fb.set_auto_build("Kira", True)
    finally:
        base_body.current_base = saved_base

    print("[4] a mode switch on an item worn by two, one of them building")
    check("[4] Kai equips the blouse", inventory.equip_piece("Kai", blouse, source="wardrobe_ui")["status"], "ok")
    time.sleep(0.4)            # Kai's own outfit-change run after the debounce
    check("[4] Kai idle", idle("Kai"), True)
    RUNS.clear()
    entered, release = threading.Event(), threading.Event()
    HOLD["Kai"] = (entered, release)
    check("[4] Kai's Build", fb.start("Kai", reason="manual")["status"], "started")
    check("[4] Kai in flight", entered.wait(5), True)
    before = {n: {c["key"]: c["wanted"] for c in figure.pending_changes(n)} for n in ("Kai", "Kira")}
    for n in ("Kai", "Kira"):
        check(f"[4] {n}: the blouse pending, wanted in_body (no shape yet)", before[n].get(blouse), "in_body")
    invalidated = []
    saved_inv = inventory._invalidate_renders_for_item
    inventory._invalidate_renders_for_item = lambda iid: invalidated.append(iid)
    try:
        stored = inventory.get_item(blouse)
        updated = inventory.update_item(blouse, {"outfit_piece": {**stored["outfit_piece"], "mesh_mode": "own_mesh"}})
    finally:
        inventory._invalidate_renders_for_item = saved_inv
    check("[4] mode stored", (updated or {}).get("outfit_piece", {}).get("mesh_mode"), "own_mesh")
    time.sleep(0.4)
    check("[4] no new run", RUNS, [("Kai", "manual", "manual")])
    check("[4] no render invalidation", invalidated, [])
    st = fb.state("Kai")
    check("[4] Kai untouched (running, no follow-up)", (st["running"], st["queued"]), (True, 0))
    for n in ("Kai", "Kira"):
        after = {c["key"]: c["wanted"] for c in figure.pending_changes(n)}
        check(f"[4] {n}: same keys", sorted(after), sorted(before[n]))
        check(f"[4] {n}: the blouse now wanted own_mesh", after.get(blouse), "own_mesh")

    users = {"user": {"id": "u_user", "username": "demo", "role": "user", "allowed_characters": ["Kira", "Kai"]},
             "admin": {"id": "u_admin", "username": "demo", "role": "admin", "allowed_characters": []}}
    auth_dependency._get_session_user = lambda request: users.get(request.headers.get("x-test-user", ""))
    app = FastAPI()
    app.middleware("http")(auth_dependency.auth_gate_middleware)
    app.middleware("http")(auth_dependency.user_context_middleware)
    app.include_router(inventory_route.router)
    app.include_router(figure_route.router)
    client = TestClient(app)
    admin, player = {"x-test-user": "admin"}, {"x-test-user": "user"}
    r = client.get(f"/inventory/items/{blouse}/wearers", headers=admin)
    check("[4] GET wearers", r.status_code, 200)
    body = r.json() if r.status_code == 200 else {}
    check("[4] wearers names", [w["name"] for w in body.get("wearers") or []], ["Kai", "Kira"])
    check("[4] wearers changes >= 1", all(w["changes"] >= 1 for w in body.get("wearers") or []), True)
    check("[4] wearers keys", sorted(body), ["cost", "item_id", "mode", "wearers"])
    check("[4] mode", body.get("mode"), "own_mesh")
    check("[4] cost keys", sorted(body.get("cost") or {}), ["hub_jobs", "note"])
    rows = body.get("wearers") or []
    check("[4] wearer row keys (T9: own cost + step labels)", [sorted(w) for w in rows],
          [["auto_build", "changes", "hub_jobs", "name", "steps"]] * 2)
    known = [w["hub_jobs"] for w in rows if w["hub_jobs"] is not None]
    check("[4] total = sum of the rows", (body.get("cost") or {}).get("hub_jobs"),
          sum(known) if len(known) == len(rows) else None)
    check("[4] steps are labels", all(isinstance(x, str) and x for w in rows for x in w["steps"]), True)
    r = client.post(f"/inventory/items/{blouse}/build-wearers", headers=admin)
    check("[4] POST build-wearers", (r.status_code, r.json()), (200, {"started": {"Kai": "queued", "Kira": "started"}}))
    release.set()
    check("[4] Kai's follow-up ran", wait_for(lambda: ("Kai", "build_wearers", "manual") in RUNS), True)
    check("[4] idle", idle("Kai") and idle("Kira"), True)
    HOLD.pop("Kai")

    print("[5] an item nobody wears")
    check("[5] wearers", fb.wearers(hat), [])
    r = client.get(f"/inventory/items/{hat}/wearers", headers=admin)
    check("[5] GET", (r.status_code, (r.json() or {}).get("wearers"), ((r.json() or {}).get("cost") or {}).get("hub_jobs")),
          (200, [], 0))

    print("[6] auth")
    check("[6] player GET wearers", client.get(f"/inventory/items/{blouse}/wearers", headers=player).status_code, 403)
    check("[6] player POST build-wearers",
          client.post(f"/inventory/items/{blouse}/build-wearers", headers=player).status_code, 403)
    check("[6] player POST auto-build",
          client.post("/characters/Kira/figure/auto-build", json={"enabled": False}, headers=player).status_code, 403)
    r = client.post("/characters/Kira/figure/auto-build", json={"enabled": False}, headers=admin)
    check("[6] admin POST auto-build", (r.status_code, r.json()), (200, {"auto_build": False}))
    check("[6] stored", (get_character_profile("Kira") or {}).get("figure_auto_build"), False)
    check("[6] GET figure auto_build", client.get("/characters/Kira/figure", headers=admin).json().get("auto_build"),
          False)
    check("[6] admin POST auto-build unknown character",
          client.post("/characters/Nobody/figure/auto-build", json={"enabled": True}, headers=admin).status_code, 404)


# --- Ruling 7a (the stubbed world of smoke_figure_build_plan) --------------------------------

def failure_section():
    import smoke_figure_build_plan as fbp
    from app.core import figure_build as fb, garments
    fbp.install_stubs()
    print("[7] a chain that failed for its input (ruling 7a)")
    cached = {"hair_kira": {"item_id": "hair_kira", "fsig": "f1", "step": "hairdeck", "error": "no hair found"}}
    garments.cached_failure = lambda c, item_id, profile=None: cached.get(item_id)
    explicit_calls = []
    stub_run_queued = garments.run_queued

    def run_queued(c, ids, explicit=False):
        explicit_calls.append((tuple(ids), explicit))
        if explicit:
            for i in ids:
                cached.pop(i, None)
        return stub_run_queued(c, ids)
    garments.run_queued = run_queued

    fbp.W = fbp.World(hair="hairdeck", hair_done=False)
    steps = fb.plan("Kira", profile={}, explicit=False)
    check("[7] automatic plan", fbp.names(steps), [("hair", "hair_kira", 1)])
    check("[7] failed text", steps[0].failed, "hairdeck — no hair found")
    check("[7] label", steps[0].label, "Hair · Hair (HairDeck) — failed — Retry")
    check("[7] cost: the retry counted", fb.cost("Kira", steps)["hub_jobs"], 1)
    check("[7] cost: an automatic Build runs none of it", fb.cost("Kira", fb._runnable(steps, False))["hub_jobs"], 0)
    check("[7] automatic start", fb.start("Kira", reason="outfit_change", automatic=True)["status"], "current")
    info = fb.figure_info("Kira")
    check("[7] GET status", info["status"], "failed")
    check("[7] hair row", (info["hair"]["state"], info["hair"]["note"]), ("failed", "hairdeck — no hair found"))
    check("[7] explicit plan", fbp.names(fb.plan("Kira", profile={}, explicit=True)),
          [("hair", "hair_kira", 1), ("fits", 0), ("assemble", 0)])
    check("[7] automatic running label", steps[0].running_label(False), "Hair · Hair (HairDeck) — failed — Retry")
    from app.core import task_queue
    track_labels = []

    class RecordingTracks:
        def character_paused(self, name):
            return False   # nobody is paused (an unreadable pause counts as paused, generation_pause.is_paused)

        def track_start(self, *a, **k):
            return "t7"

        def track_update_label(self, tid, label):
            track_labels.append(label)

        def track_finish(self, tid, error=""):
            pass
    task_queue.get_task_queue = lambda: RecordingTracks()
    check("[7] manual start", fb.start("Kira", reason="manual")["status"], "started")
    check("[7] manual run ended", fbp.wait_idle(fb), True)
    check("[7] run_queued explicit", explicit_calls, [(("hair_kira",), True)])
    check("[7] manual run: chain, refit, assembly", [c for c in fbp.W.calls if c != "slot"],
          ["chain hair_kira", "refit", "model no-prepare", "schedule"])
    check("[7] manual run: no failure", fb.state("Kira")["failed"], {})
    check("[7] retried chain shown running", track_labels[:1], ["Build · Kira (1/3 Hair · Hair (HairDeck) — retrying)"])

    print("[7] automatic run with a cached failure next to other work")
    cached["hair_kira"] = {"item_id": "hair_kira", "fsig": "f1", "step": "hairdeck", "error": "no hair found"}
    explicit_calls.clear()
    fbp.W = fbp.World(views=(), hair="hairdeck", hair_done=False, model=False)
    check("[7] automatic start", fb.start("Kira", reason="body_change", automatic=True)["status"], "started")
    check("[7] automatic run ended", fbp.wait_idle(fb), True)
    ran = [c for c in fbp.W.calls if c != "slot"]
    check("[7] the other work ran", ran, ["dressed", "model no-prepare", "schedule"])
    check("[7] the hair chain did not run", [c for c in ran if c.startswith("chain")], [])
    check("[7] run_queued not called", explicit_calls, [])
    check("[7] failed hair = the cached error", fb.state("Kira")["failed"].get("hair"),
          {"error": "hairdeck — no hair found", "item_id": "hair_kira"})

    print("[9] ruling 8a (amended, decision E1): outdated stays manual, missing runs automatically")
    from app.core import figure
    cached.clear()
    fbp.W = fbp.World(base="older", views=())
    manual = fb.plan("Kira", profile={}, explicit=True)
    check("[9a] manual plan", fbp.names(manual), [("plain_body", 6), ("views", 0), ("assemble", 0)])
    check("[9a] plain body marked", manual[0].manual, "Base body outdated — Build to refresh")
    auto = fb.plan("Kira", profile={}, explicit=False)
    check("[9a] automatic plan lists the plain body", fbp.names(auto),
          [("plain_body", 6), ("views", 0), ("assemble", 0)])
    check("[9a] automatic runnable: no base step", [st.name for st in fb._runnable(auto, False)],
          ["views", "assemble"])
    check("[9a] a trigger (auto on)", fb.request("Kira", "outfit_change"), True)
    check("[9a] automatic run ended", fbp.wait_idle(fb), True)
    check("[9a] no base job: dressed, model, assembly only", [c for c in fbp.W.calls if c != "slot"],
          ["dressed", "model no-prepare", "schedule"])
    check("[9a] nothing failed or skipped", (fb.state("Kira")["failed"], fb.state("Kira")["skipped"]), ({}, []))
    info = fb.figure_info("Kira")
    first = (info["cost"]["steps"] or [{}])[0]
    check("[9a] GET: the pending base step with its cost",
          (info["status"], first.get("name"), first.get("manual"), first.get("jobs"), info["cost"]["hub_jobs"]),
          ("changes", "plain_body", "Base body outdated — Build to refresh", 6, 6))
    check("[9a] the body change's note (figure.pending_changes; smoke_figure_delivered [5])", figure.BASE_OUTDATED,
          manual[0].manual)
    fbp.W.calls.clear()
    check("[9a] manual start", fb.start("Kira", reason="manual")["status"], "started")
    check("[9a] manual run ended", fbp.wait_idle(fb), True)
    check("[9a] manual: the plain body first", [c for c in fbp.W.calls if c != "slot"],
          ["base_images", "base_model", "model no-prepare", "schedule"])

    fbp.W = fbp.World(base="missing", views=(), model=False)
    auto = fb.plan("Kira", profile={}, explicit=False)
    check("[9b] automatic plan: plain body + views + assemble", fbp.names(auto),
          [("plain_body", 6), ("views", 0), ("assemble", 0)])
    check("[9b] not manual", auto[0].manual, "")
    check("[9b] manual plan", fbp.names(fb.plan("Kira", profile={}, explicit=True)),
          [("plain_body", 6), ("views", 0), ("assemble", 0)])
    check("[9b] automatic start", fb.start("Kira", reason="body_change", automatic=True)["status"], "started")
    check("[9b] automatic run ended", fbp.wait_idle(fb), True)
    check("[9b] plain body first, then views and assembly", [c for c in fbp.W.calls if c != "slot"],
          ["base_images", "base_model", "dressed", "model no-prepare", "schedule"])

    fbp.W = fbp.World(base="missing", views=(), model=False)
    check("[9c] auto_build_on", fb.auto_build_on("Kira"), True)
    check("[9c] request(Kira, outfit_change)", fb.request("Kira", "outfit_change"), True)
    check("[9c] request run ended", fbp.wait_idle(fb), True)
    check("[9c] request producer calls", [c for c in fbp.W.calls if c != "slot"],
          ["base_images", "base_model", "dressed", "model no-prepare", "schedule"])


def baseline_section():
    print(f"[8] fails on {BASELINE}")

    def show(path):
        return subprocess.run(["git", "-C", str(ROOT), "show", f"{BASELINE}:{path}"], capture_output=True,
                              text=True).stdout
    fb, inv, refs, gar = (show("app/core/figure_build.py"), show("app/routes/inventory.py"),
                          show("app/core/model_refs.py"), show("app/core/garments.py"))
    check(f"[8] files readable at {BASELINE}", all((fb, inv, refs, gar)), True)
    check(f"[8] no request/wearers at {BASELINE}", ("def request(" in fb, "def wearers(" in fb), (False, False))
    check(f"[8] no wearers route at {BASELINE}", "/wearers" in inv, False)
    check(f"[8] no Build timer at {BASELINE}", "BUILD_TIMER" in refs, False)
    body = gar[gar.index("def after_base_model("):]
    body = body[:body.index("\n# --- ")]
    check(f"[8] after_base_model enqueues chains at {BASELINE}", "enqueue_garment(" in body, True)
    # Ruling 8a (fix round 1 of e949c4e1): there an automatic Build still ran the plain body.
    old = subprocess.run(["git", "-C", str(ROOT), "show", f"{RULING_8A_BASE}:app/core/figure_build.py"],
                         capture_output=True, text=True).stdout
    runnable = old[old.index("def _runnable("):]
    runnable = runnable[:runnable.index("\ndef ")]
    check(f"[8] {RULING_8A_BASE}: _runnable keeps the plain body in an automatic Build",
          ("def _runnable(" in old, "s.manual" in runnable), (True, False))
    # Decision E1 (pinned to d170100b7): before E1, plan(explicit=False) returned early on a missing base.
    e1_old = subprocess.run(["git", "-C", str(ROOT), "show", f"{E1_BASE}:app/core/figure_build.py"],
                            capture_output=True, text=True).stdout
    now_src = (ROOT / "app/core/figure_build.py").read_text(encoding="utf-8")
    early_return = "if no_base and not explicit:\n            return steps"
    check(f"[8] {E1_BASE}: missing-base automatic plan returned early", early_return in e1_old, True)
    check("[8] now: no early return for missing-base automatic plan", early_return in now_src, False)


def main() -> int:
    part = sys.argv[1] if len(sys.argv) > 1 else ""
    if not part:
        # Each part patches module attributes for good: each runs in its own process.
        codes = [subprocess.run([sys.executable, __file__, p]).returncode for p in ("world", "failures")]
        baseline_section()
        if any(codes) or FAILS:
            print(f"\nFAIL: {', '.join(FAILS) or 'see above'}")
            return 1
        print("\nPASS")
        return 0
    with tempfile.TemporaryDirectory(prefix=f"figure-auto-{part}-") as tmp:
        root = Path(tmp)
        setup(root)
        if part == "world":
            world_section()
        else:
            failure_section()
    if FAILS:
        print(f"FAIL ({part}): {', '.join(FAILS)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
