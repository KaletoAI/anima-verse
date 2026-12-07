"""Smoke: a temporary NPC on the base-body pipeline is finished through its figure Build (Ruling A13b, P3/P4).

Usage:  ./.venv/bin/python scripts/smoke_npc_figure_finish.py

No server, temp storage, no worker threads; the Build itself is stubbed (`figure_build.start` records its calls,
`figure_build.state` answers what the test says) — the subject is the finisher's bookkeeping around it.

Expected values, derived by hand from the plan (plan-temp-npc-base-body.md § P3/P4):

[1] Handler, figure missing. A held NPC (gate-pooled, outfit text, portrait file, expression stubbed present)
    whose worn figure has no model: the job starts ONE Build (reason "npc_assets", automatic=False), does NOT raise
    and does NOT place: result `awaiting_figure` True, status stays "pooled", profile carries
    `npc_assets_pending` = {payload: <the job payload>, attempts: 0, started_at: <stamp>}, and
    `is_awaiting_assets` is True although the queue holds no npc_assets row.
    A `base_busy` answer is asked again as automatic: two start calls, (False, True).
[2] Pool cap. With the cap at 0, `_enforce_pool_cap` deletes nothing while the record stands (the NPC is not
    stock); the record cleared, it deletes the NPC (1).
[3] Build ended, model there: `_on_build_finished` queues exactly one npc_assets row with the stored payload
    (location, room, place True) and drops the record — the queued row is what keeps it awaiting.
[4] Build ended, model missing, ASSET_RETRIES = 2: end 1 → attempts 1 + a second start; end 2 → attempts 2 + a
    third start; end 3 → given up: record gone, `npc_pooled_reason` = "figure failed: " + the failure text
    ("plain_body: views failed" from the stubbed state), `is_awaiting_assets` False. 3 starts in all.
[5] The tick (`resume_pending`): a record whose Build is running → 0, nothing queued; Build not running and no
    job queued, model there → 1 and one row queued; called again → 0 (record gone, row queued).
[6] Readiness (`_figure_model_ready`): dressed free text + "exact" → True; dressed + "previous_dressed" → False;
    undressed + "base" → True; no path → False.
[7] Serving E2 (`model3d._previous_dressed` through `find_model3d_serving`), current base "base1234abcd":
    models a (free_text, current base, mtime 100), b (free_text, current base, mtime 200), c (no free_text, mtime
    300), d (free_text, OTHER base, mtime 400), plain `base1234abcd.glb`. Dressed → (b, "previous_dressed")
    (newest that is free_text AND on the current base); undressed → (plain, "base").
[8] `figure_build.forget` drops the remembered last run of a deleted character; `_roster` of the batch Build
    and the World Dev media plan leave a temporary NPC out.
[9] Races (Fable review B1/S3): the Build ends while the first job still renders (the stub start makes the model
    ready at once) → the job does not answer awaiting, it places (status "") and drops the record. The model ready
    but a job of the NPC already queued → `_on_build_finished` queues none (still 1 row) and KEEPS the record. A
    Build running again → `_on_build_finished` does nothing (no start, record unchanged).
[10] Counting (S2): a Build that ended with NOTHING failed (state.failed {}) → attempts stay 0, one new start; a
    record whose first Build started 3 h ago (> PENDING_MAX_S = 2 h) → given up, `npc_figure_gave_up` = its
    outfit text.
[11] The pool: `list_awaiting_assets` counts a pooled NPC with a place=True record and not one with place=False;
    `take_from_pool` skips a sheet pooled with "figure failed: …".
[12] The worker (S4/S6): `_worker_loop` raising → `_worker` clears `_active`, still emits
    `figure.build_finished` once, and forgets a deleted character's `_last`.
[13] Catch-up: a living NPC without a model gets one place=False job; one whose `npc_figure_gave_up` equals its
    outfit text gets none.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="npcfig-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="npcfig-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import config, db  # noqa: E402
config.load(STORAGE / "config.json")
db.init_schema()

from app.core import (base_body, expression_regen, figure, figure_batch, figure_build,  # noqa: E402
                      model3d, npc_assets as na, npc_pool, world_dev_media)
from app.core.npc_ops import apply_npc  # noqa: E402
from app.core.task_queue import get_task_queue  # noqa: E402
from app.models import world  # noqa: E402
from app.models.character import (character_row_exists, get_character_dir,  # noqa: E402
                                  get_character_images_dir, get_character_profile,
                                  get_character_status, save_character_profile,
                                  set_character_profile_image, set_character_status)

get_task_queue()._started = True
QUEUE_DB = STORAGE / "task_queue.db"
FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual!r}" + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def tasks_for(name):
    conn = sqlite3.connect(f"file:{QUEUE_DB}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT payload FROM tasks WHERE task_type=? AND agent_name=? AND status='pending'",
                            (na.TASK_TYPE, name)).fetchall()
    finally:
        conn.close()
    return [json.loads(r[0]) for r in rows]


def clear_tasks():
    conn = sqlite3.connect(QUEUE_DB)
    try:
        conn.execute("DELETE FROM tasks WHERE task_type=?", (na.TASK_TYPE,))
        conn.commit()
    finally:
        conn.close()


def set_npc_config(**values):
    cfg = config.get_all()
    cfg.setdefault("npc", {}).update(values)
    config.save(cfg, STORAGE / "config.json")


LOC = world.add_location("Crossroads Inn", "A stone house.", rooms=[{"name": "Taproom", "description": "x"}])
LOC_ID = LOC["id"]
TAPROOM = world.get_location_by_id(LOC_ID)["rooms"][0]["id"]


def make_held(name):
    set_npc_config(require_assets=False)
    apply_npc({"character_name": name, "character_appearance": "a weathered farmhand",
               "face_appearance": "a broad face", "standing_task": "sweeping",
               "outfit_description": "a grey linen apron"}, "", template="npc-temporary",
              created_by="smoke_npc_figure_finish")
    images = get_character_images_dir(name)
    images.mkdir(parents=True, exist_ok=True)
    (images / "face.png").write_bytes(b"\x89PNG fake")
    set_character_profile_image(name, "face.png")
    profile = get_character_profile(name)
    profile["outfit_worn"] = True
    profile["npc_pooled_reason"] = na.GATE_REASON_PREFIX + "model3d"
    save_character_profile(name, profile)
    set_character_status(name, "pooled")
    set_npc_config(require_assets=True)
    return name


# ── stubs: the Build, the expression, the model readiness ───────────────────
STARTS = []
START_ANSWERS = []
READY = {"value": False}
STATE = {"running": False, "failed": {"plain_body": {"error": "views failed"}}}


def fake_start(name, *, reason="", automatic=True, **_kw):
    STARTS.append((name, reason, automatic))
    return START_ANSWERS.pop(0) if START_ANSWERS else {"status": "started"}


REAL_READY = na._figure_model_ready
figure_build.start = fake_start
figure_build.state = lambda name, **_kw: {"failed": dict(STATE["failed"]), "deferred": None}
figure_build.running = lambda name: STATE["running"]
na._figure_model_ready = lambda name: READY["value"]
expression_regen.get_cached_expression = lambda request: object()
na.media_generation_enabled = lambda: True

print("[0] the fixture is on the pipeline")
A = make_held("Torvin")
check("a humanoid temporary NPC is on the base-body pipeline", base_body.is_base_pipeline(A), True)
check("only the figure is missing", na.npc_assets_complete(A), ["model3d"])

print("[1] the job starts the Build and does not wait")
payload = {"name": A, "location_id": LOC_ID, "room_id": TAPROOM, "place": True}
res = na._handle_npc_assets(dict(payload))
check("one Build, manual, reason npc_assets", STARTS, [(A, "npc_assets", False)])
check("the job is awaiting, not failed", (res.get("ok"), res.get("awaiting_figure")), (True, True))
check("and placed nobody", get_character_status(A), "pooled")
rec = get_character_profile(A).get(na.PENDING_KEY) or {}
check("the record carries the payload and 0 attempts", (rec.get("payload"), rec.get("attempts")), (payload, 0))
check("with a start stamp", bool(rec.get("started_at")), True)
check("no queued row", tasks_for(A), [])
check("still awaiting its assets", na.is_awaiting_assets(A), True)
STARTS.clear()
START_ANSWERS[:] = [{"status": "base_busy"}, {"status": "deferred"}]
check("a base_busy start is asked again as automatic", na.start_figure(A, payload), "")
check("two start calls (manual, then automatic)", [s[2] for s in STARTS], [False, True])
STARTS.clear()

print("[2] the pool cap leaves an awaiting NPC alone")
npc_pool.max_pool_size = lambda: 0
check("nothing deleted while the Build owes it", npc_pool._enforce_pool_cap(), 0)
check("the row is still there", character_row_exists(A), True)

print("[3] the Build ended with the model")
READY["value"] = True
na._on_build_finished(character=A)
rows = tasks_for(A)
check("exactly one job queued", len(rows), 1)
check("with the stored placement",
      (rows[0].get("location_id"), rows[0].get("room_id"), rows[0].get("place")) if rows else None,
      (LOC_ID, TAPROOM, True))
check("the record is gone", get_character_profile(A).get(na.PENDING_KEY), None)
check("the queued row keeps it awaiting", na.is_awaiting_assets(A), True)
clear_tasks()
check("with neither it is stock again", na.is_awaiting_assets(A), False)
check("and the cap now takes it", npc_pool._enforce_pool_cap(), 1)

print("[4] the Build ended without the model, three times")
B = make_held("Sigrun")
READY["value"] = False
na._handle_npc_assets({"name": B, "location_id": LOC_ID, "room_id": TAPROOM, "place": True})
STARTS.clear()
na._on_build_finished(character=B)
check("end 1: attempts 1, started again",
      ((get_character_profile(B).get(na.PENDING_KEY) or {}).get("attempts"), len(STARTS)), (1, 1))
na._on_build_finished(character=B)
check("end 2: attempts 2, started again",
      ((get_character_profile(B).get(na.PENDING_KEY) or {}).get("attempts"), len(STARTS)), (2, 2))
na._on_build_finished(character=B)
prof = get_character_profile(B)
check("end 3: given up, no further start", (prof.get(na.PENDING_KEY), len(STARTS)), (None, 2))
check("the held NPC says why", prof.get("npc_pooled_reason"), "figure failed: plain_body: views failed")
check("and is stock again", na.is_awaiting_assets(B), False)
check("nothing was queued", tasks_for(B), [])

print("[5] the tick")
C = make_held("Halvard")
na._handle_npc_assets({"name": C, "location_id": LOC_ID, "room_id": TAPROOM, "place": True})
STATE["running"] = True
READY["value"] = True
check("a running Build is left alone", na.resume_pending(), 0)
check("nothing queued", tasks_for(C), [])
STATE["running"] = False
check("a lost Build is continued", na.resume_pending(), 1)
check("one job queued", len(tasks_for(C)), 1)
check("a second tick finds nothing", na.resume_pending(), 0)
clear_tasks()

print("[6] readiness of the worn figure")
import importlib  # noqa: E402
real_ready = REAL_READY
SERVE = {"answer": (None, "")}
DRESSED = {"value": True}
model3d.find_model3d_serving = lambda name: SERVE["answer"]
figure.is_dressed_free_text = lambda name, **_kw: DRESSED["value"]
P = Path("/x/m.glb")
for dressed, answer, want in ((True, (P, "exact"), True), (True, (P, "previous_dressed"), False),
                              (False, (P, "base"), True), (True, (None, ""), False)):
    DRESSED["value"], SERVE["answer"] = dressed, answer
    check(f"dressed={dressed} match={answer[1] or 'none'}", real_ready("demo"), want)

print("[7] serving an earlier dressed figure")
model3d.find_model3d_serving = importlib.reload(model3d).find_model3d_serving
figure.is_dressed_free_text = lambda name, **_kw: DRESSED["value"]
D = make_held("Ragna")
BASE = "base1234abcd"
model3d._current_base = lambda name: (BASE, "sha-of-the-base")
base_body.built_on_current_base = lambda meta, base: meta.get("base_signature") == base[0]
mdir = model3d.get_model3d_dir(D)
mdir.mkdir(parents=True, exist_ok=True)
for stem, free, base, mtime in (("aaa111aaa111", True, BASE, 100), ("bbb222bbb222", True, BASE, 200),
                                ("ccc333ccc333", False, BASE, 300), ("ddd444ddd444", True, "base9999ffff", 400)):
    (mdir / f"{stem}.glb").write_bytes(b"glTF")
    (mdir / f"{stem}.json").write_text(json.dumps({"figure": {"free_text": free} if free else {},
                                                   "base_signature": base}))
    os.utime(mdir / f"{stem}.glb", (mtime, mtime))
(mdir / f"{BASE}.glb").write_bytes(b"glTF")
DRESSED["value"] = True
path, match = model3d.find_model3d_serving(D)
check("dressed: the newest free-text model on the current base", (path.name if path else None, match),
      ("bbb222bbb222.glb", "previous_dressed"))
DRESSED["value"] = False
path, match = model3d.find_model3d_serving(D)
check("undressed: the plain body", (path.name if path else None, match), (f"{BASE}.glb", "base"))

print("[8] cleanup and exclusions")
figure_build._last["Ghost"] = {"failed": {}}
figure_build.forget("Ghost")
check("forget drops the last run", "Ghost" in figure_build._last, False)
check("the batch Build leaves temporary NPCs out", D in figure_batch._roster(), False)
check("the World Dev media plan has no steps for one",
      world_dev_media._character_steps(D, get_character_profile(D) or {}), [])

print("[9] races")
E = make_held("Eirik")
READY["value"] = False
STATE["failed"] = {"plain_body": {"error": "views failed"}}


def start_and_finish(name, **_kw):
    STARTS.append((name, "npc_assets", False))
    READY["value"] = True          # the Build ended before the job got back
    return {"status": "started"}


figure_build.start = start_and_finish
na._place = lambda name, *a, **k: set_character_status(name, "")
res = na._handle_npc_assets({"name": E, "location_id": LOC_ID, "room_id": TAPROOM, "place": True})
check("not awaiting: the job finished", (res.get("awaiting_figure"), res.get("placed")), (None, True))
check("placed", get_character_status(E), "")
check("record dropped", get_character_profile(E).get(na.PENDING_KEY), None)
figure_build.start = fake_start
F = make_held("Frida")
READY["value"] = False
na._handle_npc_assets({"name": F, "location_id": LOC_ID, "room_id": TAPROOM, "place": True})
na.submit_assets_job(F, LOC_ID, TAPROOM)
READY["value"] = True
na._on_build_finished(character=F)
check("a queued job finishes it: no second row", len(tasks_for(F)), 1)
check("…and the record stays until it does", get_character_profile(F).get(na.PENDING_KEY) is not None, True)
clear_tasks()
READY["value"] = False
STATE["running"] = True
STARTS.clear()
before = get_character_profile(F).get(na.PENDING_KEY)
na._on_build_finished(character=F)
check("a running Build: nothing", (STARTS, get_character_profile(F).get(na.PENDING_KEY)), ([], before))
STATE["running"] = False

print("[10] counting")
STATE["failed"] = {}
STARTS.clear()
na._on_build_finished(character=F)
check("nothing failed: attempts stay, started again",
      ((get_character_profile(F).get(na.PENDING_KEY) or {}).get("attempts"), len(STARTS)), (0, 1))
prof = get_character_profile(F)
prof[na.PENDING_KEY]["started_at"] = "2020-01-01T00:00:00+00:00"
save_character_profile(F, prof)
na._on_build_finished(character=F)
prof = get_character_profile(F)
check("too old: given up", (prof.get(na.PENDING_KEY), prof.get(na.FIGURE_GAVE_UP_KEY)), (None, "a grey linen apron"))
STATE["failed"] = {"plain_body": {"error": "views failed"}}

print("[11] the pool")
G = make_held("Gudrun")
H = make_held("Hakon")
for who, place in ((G, True), (H, False)):
    p = get_character_profile(who)
    p[na.PENDING_KEY] = {"payload": {"name": who, "place": place}, "attempts": 0, "started_at": "2026-12-07T00:00:00+00:00"}
    save_character_profile(who, p)
owed = na.list_awaiting_assets()
check("a placing record counts, a re-render does not", (G in owed, H in owed), (True, False))
for who in (G, H):
    p = get_character_profile(who)
    p.pop(na.PENDING_KEY, None)
    save_character_profile(who, p)
p = get_character_profile(H)
p["npc_pooled_reason"] = na.FIGURE_FAILED_PREFIX + "x"
save_character_profile(H, p)
check("take_from_pool skips a given-up figure", npc_pool.take_from_pool() != H, True)

print("[12] the worker")
EVENTS = []
from app.core import hooks  # noqa: E402
hooks.register(figure_build.BUILD_FINISHED_EVENT, lambda character="", **_k: EVENTS.append(character), tag="smoke")


def boom(name):
    raise RuntimeError("smoke")


real_loop = figure_build._worker_loop
figure_build._worker_loop = boom
with figure_build._lock:
    figure_build._active.add("Ghost2")
figure_build._last["Ghost2"] = {"failed": {"x": {}}}
figure_build._worker("Ghost2")
figure_build._worker_loop = real_loop
check("active cleared, one event, a deleted name forgotten",
      ("Ghost2" in figure_build._active, EVENTS.count("Ghost2"), "Ghost2" in figure_build._last), (False, 1, False))

print("[13] catch-up")
na.require_assets = lambda: True
READY["value"] = False
L = make_held("Leif")
set_character_status(L, "")
M = make_held("Maren")
set_character_status(M, "")
p = get_character_profile(M)
p[na.FIGURE_GAVE_UP_KEY] = "a grey linen apron"
save_character_profile(M, p)
clear_tasks()
na.catch_up_living()
check("the one without a model gets a re-render job", [t.get("place") for t in tasks_for(L)], [False])
check("the given-up one none", tasks_for(M), [])

print()
print(f"{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    print("FAILED: " + ", ".join(FAILURES))
    sys.exit(1)
print("all green")
