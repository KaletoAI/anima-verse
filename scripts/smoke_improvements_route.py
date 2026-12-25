#!/usr/bin/env python3
"""Smoke check for the improvements ADMIN ROUTE (plan-improvements-queue, task 5).

The route is a thin HTTP adapter over engine + store, so what is checked here
is exactly the adapter's own job: parsing, status codes and the shape the tab
consumes.  Every expectation is derived BY HAND from the task contract, never
recorded from a run.  A mini FastAPI app carries only this router, and
``require_admin`` is overridden — the auth itself is not this check's subject.

  1. ``GET /improvements/types`` lists the registered types with their param
     schema as ``ParamField.to_dict()`` gives it: the fake type has exactly one
     field, key "backend", required.

  2. ``POST /improvements`` creates AND scans in one go.  FakeType names two
     candidates, so the created row comes back with pending 2 and
     ``GET /improvements/{id}/steps`` lists both keys — without the immediate
     scan a fresh entry would show 0/0 until the next tick.

  2b. A missing required parameter is the USER's error, not a crash: the
     ``ValueError`` from ``validate`` becomes 400 with the field name in
     ``detail`` — that string is what the tab shows.

  3. ``POST /improvements/preview`` answers without creating anything:
     count 2, the two labels as sample, and ``GET /improvements`` still holds
     exactly the one entry from 2.

  4. ``GET /improvements/queue`` numbers the queue from 1 and carries the
     entry's label/type beside the candidate.  Two entries, A first (created
     first, so position 1), so the first row is A's.  ``recent`` is empty:
     nothing has finished.

  5. ``PATCH /improvements/order`` is the drag-and-drop.  Swapping to [B, A]
     must swap the head of the queue — that is the whole point of the entry
     order.

  6. A shrinking candidate set: with the fake type reduced to one candidate,
     ``POST /{id}/rescan`` reports {added 0, closed 1} and the vanished step
     is 'fulfilled' (a scan saw it satisfied) while the surviving one stays
     'pending'.  (Editing an entry's
     label/params had its own ``PATCH /improvements/{id}`` — deleted on
     2026-09-21 with DF-5, because no tab ever called it.)

  7. ``POST /{id}/pause`` takes an entry out of the queue view (status
     'paused'), ``resume`` puts it back ('open').  Paused, B contributes
     nothing to the queue, so only A's rows remain.

  8. ``POST /{id}/rescan`` reports the diff, ``POST /{id}/run-now`` submits
     the entry's first pending step at once even with the engine off and
     forces the entry (``forced``) so the ticks run the rest; while a step is in
     flight it only forces; ``stop-run`` ends that, and so does a pause;
     ``POST /{id}/steps/{key}/retry`` un-skips a step: pending with attempts 0.

  9. ``GET /improvements/status`` is the panel head: the settings, the gate
     reason and the pending total.  With the engine off the reason is
     "disabled".  ``PUT /improvements/settings`` writes both values and answers
     with what was STORED, so idle_minutes 0 comes back clamped to 1.  What is
     not sent stays: after (on, 1) the minutes alone give (on, 30), the switch
     alone (off, 30).

 10. Unknown ids are 404 on every id-addressed endpoint, and an unknown type is
     400 on create — the tab must never see a 500 for either.

 11. ``DELETE`` removes the entry and its steps; the running task of a step in
     flight is cancelled first, so no worker keeps working for an entry that is
     gone.  The queue row goes 'cancelled' and the last entry leaves the list.

     Two things the cancel must get right, and both are set up here.  First,
     OWNERSHIP: with A's step owed, deleting B may cancel nothing — the task is
     not B's.  Second, VISIBILITY under load: improvement steps run at priority
     90, behind everything a player waits for, and the admin panel's pending
     window is ``ORDER BY priority, created_at LIMIT 50``.  So 51 unrelated
     priority-20 tasks are queued in front of it — enough to push A's task out
     of that window entirely.  It is still cancelled, and none of the 51 is
     touched: the cancel asks for tasks BY TYPE and picks by payload, it does
     not sample a panel view.

 11b. A RUNNING task is not cancelled.  Its worker is inside ``apply()`` and
     keeps generating whatever the row says; flipping the row to 'cancelled'
     would only make ``has_pending_task`` report False, and the next tick would
     start a second generation on the same backend.  So with one running and
     one queued task of the same entry, DELETE cancels the queued one and
     leaves the running one alone — the deleted step row makes its later
     ``mark_result`` a no-op anyway (store: no row, no write).

 12. The user-activity stamp comes from ONE middleware, not from routes.  The
     mini app carries the same hook (``user_activity.activity_middleware_hook``)
     that ``app/server.py`` applies.  A POST to a non-improvements path is a
     player action → the stamp resets to 0; a GET is a poll → the stamp keeps
     its age; and a write to the improvements admin API itself is not player
     activity → the stamp keeps its age too, so watching the queue panel cannot
     push away the idle window the panel is waiting for.

 13. The hub cost and the refused state, as the tab consumes them (spec § 5.1,
     § 5.2).  Three candidates priced by hand: Ann 6 ("worn 3 + ghost 2 +
     mesh 1"), Bob unknown (None), Cid 2.
     [R1] ``POST /preview`` sums the KNOWN estimates and counts the unknown
          ones: hub_jobs 6 + 2 = 8, unknown 1, and every sample row is an
          object {label, hub_jobs, note} in candidate order.
     [R3] ``GET /improvements`` carries ``pending_hub_jobs`` per row: with Bob
          pending it is None (one unknown step makes the total unknown, never a
          silent 8); once Bob is refused (skipped + refused) and Cid skipped,
          only Ann is pending → 6.  ``GET /status`` sums the OPEN entries the
          same way; the only other open entry ("Keep") has no steps → 6 too.
          ``GET /{id}/steps`` hands each step's hub_jobs/note/refused through.
     [R2] Retry on the refused step answers 409 with detail "refused" and
          leaves it skipped + refused; a plain skip of Cid still answers 200
          and becomes pending again (pending_hub_jobs back to 6 + 2 = 8).

Additional expectations: zero candidates delete a one-shot during create, so
the response has removed=true and its id has no stored row. One skipped step
keeps the entry done; retry reopens it. Clear-finished removes the single done
entry and its steps, cancels its queued task, and preserves the open entry.

Usage:  ./.venv/bin/python scripts/smoke_improvements_route.py
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="improvements-route-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="improvements-route-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import config, db  # noqa: E402
config.load(STORAGE / "config.json")
db.init_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import user_activity  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.core.improvements import engine, registry, store  # noqa: E402
from app.core.improvements.base import (Candidate, ImprovementType,  # noqa: E402
                                        ParamField)
from app.core.task_queue import get_task_queue  # noqa: E402
from app.routes import improvements as improvements_route  # noqa: E402

# No worker threads in a smoke: this run only inspects rows.
get_task_queue()._started = True

QUEUE_DB = STORAGE / "task_queue.db"

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class FakeType(ImprovementType):
    """A drivable stand-in: the cases set ``candidates`` and read ``applied``."""

    id = "fake"
    label = "Fake improvement"
    params_schema = [ParamField("backend", "Backend", "text")]
    candidates = [("k1", "Zeta"), ("k2", "Alpha")]

    def find_candidates(self, params):
        # (key, label) or (key, label, hub_jobs, note) — section 13 prices them.
        return [Candidate(*c) for c in FakeType.candidates]

    def is_done(self, candidate, params):
        return False

    def apply(self, candidate, params, task_id):
        return None


registry.clear()
registry.register(FakeType())

app = FastAPI()
app.include_router(improvements_route.router)
app.dependency_overrides[require_admin] = lambda: {"username": "demo",
                                                   "role": "admin"}


@app.middleware("http")
async def _activity_middleware(request, call_next):
    """The same two lines ``app/server.py`` runs — the rule itself lives in
    ``user_activity``, which is why this smoke can carry it without booting the
    real app."""
    user_activity.activity_middleware_hook(request.method, request.url.path)
    return await call_next(request)


@app.post("/play/say")
def _play_say():
    """A stand-in for any player write — the middleware never looks at the
    route, only at method and path."""
    return {"ok": True}


client = TestClient(app)


def set_task_status(task_id, status):
    """What the queue worker does when it picks a task up — this smoke runs
    without worker threads, so the row is moved by hand."""
    conn = sqlite3.connect(QUEUE_DB)
    try:
        conn.execute("UPDATE tasks SET status=? WHERE task_id=?",
                     (status, task_id))
        conn.commit()
    finally:
        conn.close()


def status_of(task_id):
    conn = sqlite3.connect(f"file:{QUEUE_DB}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT status FROM tasks WHERE task_id=?",
                           (task_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def task_rows(task_type=None):
    """The rows the queue really stored — read at the consumer (the queue DB),
    never taken from a submit return value."""
    conn = sqlite3.connect(f"file:{QUEUE_DB}?mode=ro", uri=True)
    try:
        return [dict(zip(("task_id", "status"), r)) for r in conn.execute(
            "SELECT task_id, status FROM tasks WHERE task_type=? "
            "ORDER BY created_at, rowid",
            (task_type or engine.TASK_TYPE,)).fetchall()]
    finally:
        conn.close()


# ── 1. the type catalogue ────────────────────────────────────────────────────
print("\n1. GET /improvements/types")
r = client.get("/improvements/types")
check("200", r.status_code, 200)
check("the fake type is listed with its label",
      [(t["id"], t["label"]) for t in r.json()], [("fake", "Fake improvement")])
check("…and its param schema comes as ParamField.to_dict()",
      r.json()[0]["params_schema"],
      [{"key": "backend", "label": "Backend", "kind": "text", "options": [],
        "required": True, "own_options": False, "default": "", "show_if": {}}])

# ── 2. create + immediate scan ───────────────────────────────────────────────
print("\n2. POST /improvements creates and scans")
r = client.post("/improvements", json={"type_id": "fake", "label": "A",
                                       "mode": "one_shot",
                                       "params": {"backend": "x"}})
check("200", r.status_code, 200)
A = r.json()["id"]
check("the row carries the normalised params", r.json()["params"],
      {"backend": "x"})
check("…and the scan already counted both candidates", r.json()["pending"], 2)
steps = client.get(f"/improvements/{A}/steps").json()
check("GET /{id}/steps lists them",
      sorted(s["candidate_key"] for s in steps), ["k1", "k2"])

print("\n2b. a missing parameter is a 400, not a crash")
r = client.post("/improvements", json={"type_id": "fake", "label": "bad",
                                       "mode": "one_shot", "params": {}})
check("400", r.status_code, 400)
check("…naming the field", "backend" in r.json()["detail"], True)
check("…and nothing was created",
      [i["label"] for i in client.get("/improvements").json()], ["A"])

# ── 3. preview ───────────────────────────────────────────────────────────────
print("\n3. POST /improvements/preview asks without creating")
r = client.post("/improvements/preview",
                json={"type_id": "fake", "params": {"backend": "x"}})
check("count + hub cost + sample", r.json(),
      {"count": 2, "hub_jobs": 0, "unknown": 0,
       "sample": [{"label": "Zeta", "hub_jobs": 0, "note": ""},
                  {"label": "Alpha", "hub_jobs": 0, "note": ""}]})
check("…and still exactly one entry", len(client.get("/improvements").json()), 1)

# ── 4. the queue view ────────────────────────────────────────────────────────
print("\n4. GET /improvements/queue")
B = client.post("/improvements", json={"type_id": "fake", "label": "B",
                                       "mode": "standing",
                                       "params": {"backend": "y"}}).json()["id"]
q = client.get("/improvements/queue").json()
check("positions start at 1", [row["pos"] for row in q["queue"]], [1, 2, 3, 4])
check("…and the creation order leads",
      [row["improvement_id"] for row in q["queue"]], [A, A, B, B])
check("…each row carries its entry's label and type",
      (q["queue"][0]["label"], q["queue"][0]["type_id"]), ("A", "fake"))
check("nothing has finished yet", q["recent"], [])

# ── 5. reordering ────────────────────────────────────────────────────────────
print("\n5. PATCH /improvements/order")
check("200", client.patch("/improvements/order",
                          json={"ids": [B, A]}).status_code, 200)
q = client.get("/improvements/queue").json()
check("the swap moves the head of the queue",
      q["queue"][0]["improvement_id"], B)
check("…and the entry list follows",
      [i["label"] for i in client.get("/improvements").json()], ["B", "A"])

# ── 6. a shrinking candidate set ─────────────────────────────────────────────
print("\n6. POST /{id}/rescan closes a candidate that vanished")
FakeType.candidates = [("k1", "Zeta")]
check("the diff reports exactly one closure",
      client.post(f"/improvements/{A}/rescan").json(), {"added": 0, "closed": 1})
check("…and the vanished step is fulfilled while the survivor stays pending",
      {s["candidate_key"]: s["status"]
       for s in client.get(f"/improvements/{A}/steps").json()},
      {"k1": "pending", "k2": "fulfilled"})

# ── 7. pause / resume ────────────────────────────────────────────────────────
print("\n7. POST /{id}/pause and /{id}/resume")
check("pause answers with the stored status",
      client.post(f"/improvements/{B}/pause").json()["status"], "paused")
check("…and B's steps leave the queue",
      {row["improvement_id"] for row in
       client.get("/improvements/queue").json()["queue"]}, {A})
check("resume puts it back",
      client.post(f"/improvements/{B}/resume").json()["status"], "open")
check("…with its steps", len(client.get("/improvements/queue").json()["queue"]), 3)

# ── 8. rescan / run-now / retry ──────────────────────────────────────────────
print("\n8. rescan, run-now, retry")
FakeType.candidates = [("k1", "Zeta"), ("k3", "Beta")]
check("rescan reports the diff",
      client.post(f"/improvements/{A}/rescan").json(),
      {"added": 1, "closed": 0})
# The engine is still OFF here (section 9 reads the default) and nothing is in
# flight: run-now submits at once instead of waiting for a tick. A's pending
# steps are k1 "Zeta" and k3 "Beta"; the label order puts k3 first.
r = client.post(f"/improvements/{A}/run-now")
check("run-now starts a step past the engine switch",
      (r.status_code, r.json()["reason"], len(task_rows())), (200, "started", 1))
check("…the entry's first step by label",
      {s["candidate_key"]: s["status"]
       for s in client.get(f"/improvements/{A}/steps").json()
       if s["status"] not in ("done", "fulfilled")}, {"k1": "pending", "k3": "running"})
# With that step in flight a second click only arms the flag for the tick.
r = client.post(f"/improvements/{A}/run-now")
check("…a second click waits behind it",
      (r.json()["reason"], store.get(A)["forced"], len(task_rows())),
      ("queued", True, 1))
check("stop-run ends the forced run",
      client.post(f"/improvements/{A}/stop-run").json()["forced"], False)
engine.request_run_now(A)
client.post(f"/improvements/{A}/pause")
check("…and so does a pause", store.get(A)["forced"], False)
client.post(f"/improvements/{A}/resume")
# Undo, so the later sections see the state they were written against.
conn = sqlite3.connect(QUEUE_DB)
conn.execute("DELETE FROM tasks WHERE task_type=?", (engine.TASK_TYPE,))
conn.commit()
conn.close()
store.mark_result(A, "k3", status="pending", count_attempt=False)
store.mark_result(A, "k3", status="skipped", error="boom", count_attempt=True)
r = client.post(f"/improvements/{A}/steps/k3/retry")
check("retry un-skips the step", r.status_code, 200)
step = [s for s in client.get(f"/improvements/{A}/steps").json()
        if s["candidate_key"] == "k3"][0]
check("…with a clean slate",
      (step["status"], step["attempts"], step["error"]), ("pending", 0, ""))

# ── 9. status + settings ─────────────────────────────────────────────────────
print("\n9. GET /improvements/status and PUT /improvements/settings")
s = client.get("/improvements/status").json()
check("the engine is off by default",
      (s["enabled"], s["idle_minutes"], s["reason"]), (False, 15, "disabled"))
check("…and the pending total counts the open entries' steps",
      s["pending_total"], 4)
r = client.put("/improvements/settings",
               json={"enabled": True, "idle_minutes": 0})
check("settings answer with what was STORED, so 0 is clamped up",
      r.json(), {"enabled": True, "idle_minutes": 1})
check("…and status agrees",
      client.get("/improvements/status").json()["idle_minutes"], 1)
check("the minutes alone leave the switch",
      client.put("/improvements/settings", json={"idle_minutes": 30}).json(),
      {"enabled": True, "idle_minutes": 30})
check("the switch alone leaves the minutes",
      client.put("/improvements/settings", json={"enabled": False}).json(),
      {"enabled": False, "idle_minutes": 30})
client.put("/improvements/settings", json={"enabled": True, "idle_minutes": 1})

# ── 10. unknown ids and types ────────────────────────────────────────────────
print("\n10. unknown id → 404, unknown type → 400")
check("DELETE", client.delete("/improvements/nope").status_code, 404)
check("pause", client.post("/improvements/nope/pause").status_code, 404)
check("run-now", client.post("/improvements/nope/run-now").status_code, 404)
check("rescan", client.post("/improvements/nope/rescan").status_code, 404)
check("steps", client.get("/improvements/nope/steps").status_code, 404)
check("retry", client.post("/improvements/nope/steps/k1/retry").status_code, 404)
check("an unknown type on create",
      client.post("/improvements", json={"type_id": "ghost", "label": "x",
                                         "mode": "one_shot",
                                         "params": {}}).status_code, 400)
check("…and on preview",
      client.post("/improvements/preview",
                  json={"type_id": "ghost", "params": {}}).status_code, 400)

# ── 11. delete cancels what is in flight ─────────────────────────────────────
print("\n11. DELETE cancels the running task and takes the steps with it")
store.set_settings(True, 15)
client.patch("/improvements/order", json={"ids": [A, B]})   # A owes the step
user_activity._set_for_test(960)
submitted = engine.tick()["submitted"]
check("a step is owed", (submitted != "", len(task_rows())), (True, 1))
running = store.running_steps()[0]
check("…for A", running["improvement_id"], A)

# 51 unrelated tasks in front of it: one more than the admin panel's pending
# window holds, and all of them at the default priority 20, so A's priority-90
# task is the first thing that window drops.
for i in range(51):
    get_task_queue().submit("noise", {"i": i}, priority=20, deduplicate=False)
check("the panel's window no longer shows the owed step",
      [r for r in get_task_queue().get_status()["pending"]
       if r["task_type"] == engine.TASK_TYPE], [])

check("deleting the OTHER entry answers ok",
      client.delete(f"/improvements/{B}").status_code, 200)
check("…and cancels nothing — the task is not B's",
      [row["status"] for row in task_rows()], ["pending"])

check("DELETE answers ok", client.delete(f"/improvements/{A}").status_code, 200)
check("…the owed task is cancelled, window or no window",
      [row["status"] for row in task_rows()], ["cancelled"])
check("…and no unrelated task was touched",
      sorted({row["status"] for row in task_rows("noise")}), ["pending"])
check("…the steps are gone", client.get(f"/improvements/{A}/steps").status_code, 404)
check("…and the list is empty", client.get("/improvements").json(), [])

# ── 11b. a running task finishes, a queued one does not ──────────────────────
print("\n11b. DELETE cancels the QUEUED task and lets the running one finish")
FakeType.candidates = [("k1", "Solo")]
F = client.post("/improvements", json={"type_id": "fake", "label": "F",
                                       "mode": "one_shot",
                                       "params": {"backend": "x"}}).json()["id"]
user_activity._set_for_test(960)
running_task = engine.tick()["submitted"]
check("a step is owed", running_task != "", True)
set_task_status(running_task, "running")      # a worker picked it up
queued_task = get_task_queue().submit(
    engine.TASK_TYPE, {"improvement_id": F, "candidate_key": "k1"},
    queue_name=engine.QUEUE_NAME, priority=90, max_retries=0,
    deduplicate=False)
check("DELETE answers ok", client.delete(f"/improvements/{F}").status_code, 200)
check("the running step is left to finish", status_of(running_task), "running")
check("…and only the queued one is cancelled", status_of(queued_task),
      "cancelled")

# ── 12. the activity stamp ───────────────────────────────────────────────────
print("\n12. one middleware stamps the user's activity — no route does")
user_activity._set_for_test(300)
check("a GET is a poll, not activity",
      (client.get("/improvements").status_code,
       user_activity.seconds_since() >= 300.0), (200, True))
check("…and neither is a write to the improvements admin API",
      (client.post("/improvements/preview",
                   json={"type_id": "fake", "params": {"backend": "x"}}
                   ).status_code,
       user_activity.seconds_since() >= 300.0), (200, True))
check("a player's write resets the window",
      (client.post("/play/say").status_code,
       user_activity.seconds_since() < 1.0), (200, True))

# Zero candidates delete the one-shot but return its created row with removed.
FakeType.candidates = []
r = client.post("/improvements", json={"type_id": "fake", "params": {"backend": "x"}})
check("empty create returns removed", (r.status_code, r.json().get("removed")), (200, True))
check("empty create row is absent", store.get(r.json()["id"]), None)
FakeType.candidates = [("retry", "Retry")]
row = client.post("/improvements", json={"type_id": "fake", "params": {"backend": "x"}}).json()
entry_id = row["id"]
store.mark_result(entry_id, "retry", status="skipped", error="failure", count_attempt=True)
engine._close_if_finished(entry_id)
check("skipped one-shot stays done", store.get(entry_id)["status"], "done")
check("retry done succeeds", client.post(f"/improvements/{entry_id}/steps/retry/retry").status_code, 200)
check("retry reopens entry", store.get(entry_id)["status"], "open")
store.update(entry_id, status="done")
# The step is pending now, not skipped: nothing is reset, so nothing reopens —
# an open entry with no runnable step would never close again.
client.post(f"/improvements/{entry_id}/steps/retry/retry")
check("retry of a non-skipped step keeps done", store.get(entry_id)["status"], "done")
queued = get_task_queue().submit(engine.TASK_TYPE,
    {"improvement_id": entry_id, "candidate_key": "retry"}, deduplicate=False)
other = store.create("fake", "Keep", {}, "standing")["id"]
check("clear finished removes exactly one", client.post("/improvements/clear-finished").json(), {"removed": 1})
check("clear finished cancels queued work", status_of(queued), "cancelled")
check("clear finished deletes steps", store.list_steps(entry_id), [])
check("clear finished preserves open entry", store.get(other)["status"], "open")

# ── 13. hub cost + refused ───────────────────────────────────────────────────
print("\n13. hub cost in preview/entries/status, retry on a refused step")
FakeType.candidates = [("a", "Ann", 6, "worn 3 + ghost 2 + mesh 1"),
                       ("b", "Bob", None, ""),
                       ("c", "Cid", 2, "")]
r = client.post("/improvements/preview",
                json={"type_id": "fake", "params": {"backend": "x"}})
check("[R1] preview sums the known estimates and counts the unknown", r.json(),
      {"count": 3, "hub_jobs": 8, "unknown": 1,
       "sample": [{"label": "Ann", "hub_jobs": 6,
                   "note": "worn 3 + ghost 2 + mesh 1"},
                  {"label": "Bob", "hub_jobs": None, "note": ""},
                  {"label": "Cid", "hub_jobs": 2, "note": ""}]})
H = client.post("/improvements", json={"type_id": "fake", "label": "H",
                                       "mode": "standing",
                                       "params": {"backend": "x"}}).json()["id"]


def entry_row(entry_id):
    return next(i for i in client.get("/improvements").json()
                if i["id"] == entry_id)


check("[R3] an unknown pending step makes the entry's total unknown",
      entry_row(H)["pending_hub_jobs"], None)
check("[R3] …and the panel's total too",
      client.get("/improvements/status").json()["pending_hub_jobs"], None)
store.mark_result(H, "b", status="skipped", error="gate said no",
                  count_attempt=True, refused=True)
store.mark_result(H, "c", status="skipped", error="out of attempts",
                  count_attempt=True)
check("[R3] with Bob refused and Cid skipped only Ann is pending",
      entry_row(H)["pending_hub_jobs"], 6)
check("[R3] the panel sums the open entries the same way",
      client.get("/improvements/status").json()["pending_hub_jobs"], 6)
steps = {s["candidate_key"]: s for s in client.get(f"/improvements/{H}/steps").json()}
check("[R3] a step carries its hub_jobs, note and refused flag",
      (steps["a"]["hub_jobs"], steps["a"]["note"], steps["a"]["refused"],
       steps["b"]["hub_jobs"], steps["b"]["refused"]),
      (6, "worn 3 + ghost 2 + mesh 1", 0, None, 1))
r = client.post(f"/improvements/{H}/steps/b/retry")
check("[R2] retry on a refused step is 409 refused",
      (r.status_code, r.json().get("detail")), (409, "refused"))
check("[R2] …and the step stays skipped + refused",
      {s["candidate_key"]: (s["status"], s["refused"])
       for s in client.get(f"/improvements/{H}/steps").json()}["b"],
      ("skipped", 1))
check("[R2] a plain skip still retries",
      client.post(f"/improvements/{H}/steps/c/retry").status_code, 200)
check("[R2] …and its cost counts again: 6 + 2",
      entry_row(H)["pending_hub_jobs"], 8)

print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    print("FAILED: " + ", ".join(FAILURES))
    sys.exit(1)
print("all green")
