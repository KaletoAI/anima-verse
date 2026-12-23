#!/usr/bin/env python3
"""Smoke: when a build export is written by itself (build_export.tick / request, periodic_jobs, World Dev accept).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_build_export_triggers.py

Runs on a world in a temp folder, without a server and without an LLM. Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md
§ 2: written by the button, by the accept of a run, else by a beat every 60 s when the build changed and looks the same one beat
later. None while a run is open; nothing starts before the first export. By hand from these rules, n = number of the current export:

  a  no export        5 ticks -> 5 x off; request, tick -> off; no build_export/; a later first export is not followed by a second
                      a first export that fails after world.json was written: request, 3 ticks -> off, still no current.json
  b  first export     n 1; tick -> unchanged, no file read again, no file of the export touched
  c  an edit          settling, written, unchanged                                                                   n 2
     no unchanged file is read again by the comparing tick (0 for an edit of a record)
  d  an edit between  settling, settling, written                                                                    n 3
     changed and changed back: settling, unchanged; the same change again starts over: settling, written              n 4
  e  other writers    another connection to world.db: settling, written (n 5); a file written directly: settling, written (n 6)
  f  a run            open, with an edit: run open, run open, n stays 6; when request() is called no run is open any more;
                      accept -> written on the next tick (n 7), then unchanged; a file that lands later: settling, written (n 8)
                      an accept without a change: unchanged, n 8. A request() that raises: the run is accepted all the same.
  g  frozen world     settling, written through the periodic loop, whose clock is replaced: the job takes 0.5 s and ends after
                      the pass; it runs on each pass, at 0, 60, 120, 180 s (stamped at its end: on every second one, 0, 120, …) (n 9)
  h  obstacles        3 ticks each, the request stays: another writer -> busy, no message; one message each: a world that never holds still ->
                      unstable, a damaged room -> unreadable, a full disk -> failed (with its stack trace); then one tick -> written (n 10).
                      After that success the same obstacle is told again. A request made during a write is not lost (n 11, 12).
  i  a restart        after settling: settling, written (n 13); a lost request: settling, written (n 14)
  j  no lock needed   a tick ends while another thread holds world_write_lock and a write transaction
  k  switched off     enabled false -> off, a damaged world.json -> off, told once; a request made meanwhile is dropped;
                      on again: the edit made meanwhile is found: settling, written (n 15)
  l  damaged profile  a character is refused, no obstacle: settling, written, unchanged (n 16), told once and without a stack trace
  m  a lost blob      the build is the same, the export is not whole: settling, written, unchanged (n 17), the blob is back
"""
import asyncio
import builtins
import importlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
FAILURES = []


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class Messages(logging.Handler):
    """Collects the warnings and errors of a logger instead of printing them."""

    def __init__(self, name):
        super().__init__(logging.WARNING)
        self.logger, self.texts, self.traces = logging.getLogger(name), [], []
        self.logger.addHandler(self)
        self.logger.propagate = False

    def emit(self, record):
        self.texts.append(record.getMessage())
        self.traces.append(bool(record.exc_info and record.exc_info[2]))

    def take(self):
        texts, self.texts = self.texts, []
        return texts


def main():
    work = Path(tempfile.mkdtemp(prefix="build-triggers-"))
    os.environ["ANIMATION_CLIPS_DIR"] = str(work / "clips")
    root = work / "world"
    root.mkdir()
    from app.core import paths
    paths.init(root)
    paths.init_instance(work / "instance")
    try:
        from app.core import db
        db.init_schema()
        run(root)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"FAIL smoke_build_export_triggers: {FAILURES}" if FAILURES else "PASS smoke_build_export_triggers")
    return 1 if FAILURES else 0


def run(root):
    from app.core import build_export, build_state, db, world_dev_runs
    from app.core import periodic_jobs as jobs
    from app.core.world_dev_agent import RunManager
    from app.models import world
    export = root / "build_export"
    log, agent_log = Messages("build_export"), Messages("world_dev_agent")
    build_state._FRESH_NS = 0       # every file here is seconds old; the 2 s rule itself is checked in smoke_build_export
    reads = []

    def counting_open(path, mode="r", *args, **kwargs):
        if mode == "rb":
            reads.append(Path(path).relative_to(root).as_posix())
        return builtins.open(path, mode, *args, **kwargs)

    build_state.open = counting_open

    def number():
        return build_export.read_current(root)["number"]

    def ticks(count):
        return [build_export.tick() for _ in range(count)]

    def edit(text):
        place = world.get_location_by_id("L1")
        place["description"] = text
        assert world.upsert_location(place, sync_world=False)

    def picture(text):
        target = root / "world_gallery/L1/1.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def outside(sql, *params):
        conn = sqlite3.connect(root / "world.db")
        with conn:
            assert conn.execute(sql, params).rowcount == 1
        conn.close()

    def open_run():
        return world_dev_runs.create_run("task", "model", "provider", "u1", 1, 1)

    def accept(run_id):
        world_dev_runs.set_status(run_id, "awaiting_review")
        asyncio.run(RunManager().accept(run_id))
        return world_dev_runs.get_run(run_id)["status"]

    assert world.upsert_location({"id": "L1", "name": "Wood", "rooms": [{"id": "hall", "name": "Hall"}]}, sync_world=False)
    picture("one")

    print("a) No export yet")
    check("5 ticks", ticks(5), ["off"] * 5)
    check("not enabled", build_export.enabled(), False)
    build_export.request()
    check("a request", ticks(1), ["off"])
    check("nothing was created", export.exists(), False)

    write_json = build_export.write_json

    def no_manifest(path, value):
        if path.name == "manifest.json":
            raise OSError(28, "No space left on device")
        write_json(path, value)

    build_export.write_json = no_manifest
    try:
        build_export.write_export()
        failed = False
    except OSError:
        failed = True
    build_export.write_json = write_json
    build_export.request()
    check("a first export that failed", (failed, (export / "world.json").exists(), ticks(3), (export / "current.json").exists()),
          (True, True, ["off"] * 3, False))

    print("b) The first export")
    build_export.write_export()
    before = {p: p.stat().st_mtime_ns for p in export.rglob("*")}
    reads.clear()
    check("enabled", build_export.enabled())
    check("unchanged", (ticks(2), number()), (["unchanged"] * 2, 1))
    check("no file was read again", reads, [])
    check("no file of the export was touched", {p: p.stat().st_mtime_ns for p in export.rglob("*")}, before)

    print("c) An edit")
    edit("c")
    check("settling", (ticks(1), number()), (["settling"], 1))
    check("no file was read again", reads, [])
    check("written, unchanged", (ticks(2), number()), (["written", "unchanged"], 2))

    print("d) An edit in between")
    edit("d1")
    first = ticks(1)
    edit("d2")
    check("settling, settling, written", (first + ticks(2), number()), (["settling", "settling", "written"], 3))
    edit("d3")
    first = ticks(1)
    edit("d2")
    check("changed back", (first + ticks(1), number()), (["settling", "unchanged"], 3))
    edit("d3")
    check("the same change again starts over", (ticks(2), number()), (["settling", "written"], 4))

    print("e) Other writers")
    outside("UPDATE rooms SET name='Great hall' WHERE id='hall'")
    check("another connection", (ticks(2), number()), (["settling", "written"], 5))
    picture("two")
    reads.clear()
    check("a file", (ticks(1), reads), (["settling"], ["world_gallery/L1/1.png"]))
    check("written", (ticks(1), number()), (["written"], 6))

    print("f) A World Dev run")
    request, open_at_request = build_export.request, []

    def watched():
        open_at_request.append(world_dev_runs.open_run())
        request()

    build_export.request = watched
    run_id = open_run()
    edit("f")
    check("open", (ticks(2), number()), (["run open"] * 2, 6))
    check("accepted, and closed when the request came", (accept(run_id), open_at_request), ("accepted", [None]))
    check("written on the next tick", (ticks(2), number()), (["written", "unchanged"], 7))
    picture("three")
    check("a file that lands later", (ticks(2), number()), (["settling", "written"], 8))
    accept(open_run())
    check("an accept without a change", (ticks(1), number()), (["unchanged"], 8))
    build_export.request = lambda: 1 / 0
    check("a request that raises does not fail the accept", accept(open_run()), "accepted")
    check("and is told", len(agent_log.take()), 1)
    build_export.request = request

    print("g) A frozen world, in the periodic loop")
    world.set_world_frozen(True)
    edit("g")
    said, starts = loop_passes(jobs, build_export, 4)
    check("frozen", jobs._is_paused())
    check("settling, written", (said, number()), (["settling", "written", "unchanged", "unchanged"], 9))
    check("on every pass", starts, [0, 60, 120, 180])
    world.set_world_frozen(False)

    print("h) Obstacles")
    log.take()
    edit("h")
    build_export.request()
    with build_export._writer:
        check("another writer", (ticks(3), log.take()), (["busy"] * 3, []))
    (root / "world_setup.json").write_text("{half", encoding="utf-8")
    check("a world that never holds still", (ticks(3), len(log.take())), (["unstable"] * 3, 1))
    (root / "world_setup.json").unlink()
    meta = db.get_connection().execute("SELECT meta FROM rooms WHERE id='hall'").fetchone()[0]
    outside("UPDATE rooms SET meta='{half' WHERE id='hall'")
    check("a damaged room", (ticks(3), len(log.take())), (["unreadable"] * 3, 1))
    outside("UPDATE rooms SET meta=? WHERE id='hall'", meta)
    store = build_export._store_blobs

    def full(*args):
        raise OSError(28, "No space left on device", f"{os.urandom(4).hex()}.tmp")

    build_export._store_blobs = full
    log.traces.clear()
    check("a full disk", (ticks(3), len(log.take()), log.traces), (["failed"] * 3, 1, [True]))
    build_export._store_blobs = store
    check("the request survived", (ticks(1), number()), (["written"], 10))
    build_export.request()
    (root / "world_setup.json").write_text("{half", encoding="utf-8")
    check("told again after a success", (ticks(2), len(log.take())), (["unstable"] * 2, 1))
    (root / "world_setup.json").unlink()

    def asked_again(*args):
        build_export.request()
        edit("h2")
        build_export._store_blobs = store
        store(*args)

    edit("h1")
    build_export._store_blobs = asked_again
    check("a request during a write", (ticks(3), number()), (["written", "written", "unchanged"], 12))

    print("i) A restart")
    edit("i1")
    first = ticks(1)
    importlib.reload(build_export)
    check("while settling", (first + ticks(2), number()), (["settling", "settling", "written"], 13))
    edit("i2")
    build_export.request()
    importlib.reload(build_export)
    check("with a request", (ticks(2), number()), (["settling", "written"], 14))

    print("j) No lock needed")
    said = []
    with world.world_write_lock, db.transaction():
        thread = threading.Thread(target=lambda: said.extend(ticks(1)))
        thread.start()
        thread.join(20)
    thread.join()
    check("a tick beside a writer", said, ["unchanged"])

    print("k) Switched off")
    text = (export / "world.json").read_text(encoding="utf-8")
    edit("k")
    log.take()
    (export / "world.json").write_text(json.dumps({**json.loads(text), "enabled": False}), encoding="utf-8")
    build_export.request()
    check("enabled false", (ticks(2), log.take()), (["off"] * 2, []))
    (export / "world.json").write_text("{half", encoding="utf-8")
    check("damaged", (ticks(3), len(log.take())), (["off"] * 3, 1))
    (export / "world.json").write_text(text, encoding="utf-8")
    check("on again", (ticks(2), number()), (["settling", "written"], 15))

    print("l) A damaged profile")
    age_log, character_log = Messages("variant_age"), Messages("character_model")
    outside("INSERT INTO characters (name, profile_json, created_at, updated_at) VALUES ('demo', '{half', '', '')")
    check("written once", (ticks(3), number()), (["settling", "written", "unchanged"], 16))
    check("refused", build_export.read_current(root)["characters"], [{"name": "demo", "refusal": "profile not readable"}])
    check("told once", (len(age_log.take()), character_log.take()), (1, []))

    print("m) A lost blob")
    blob = export / "blobs" / build_export.read_current(root)["files"]["world_gallery/L1/1.png"]["sha256"]
    blob.unlink()
    check("written again", (ticks(3), number(), blob.exists()), (["settling", "written", "unchanged"], 17, True))


def loop_passes(jobs, build_export, passes):
    """Run the real periodic loop with nothing but the export job in its table: what its ticks said, and when they started
    (seconds after the first pass)."""
    row = [r for r in jobs._SUB_TASKS if r[2] == "build_export"]
    check("in the table, once a minute", [r[1] for r in row], [60])
    clock = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    said, starts, tick, sleep, table = [], [], build_export.tick, asyncio.sleep, jobs._SUB_TASKS[:]

    def timed():
        starts.append(clock[0])
        said.append(tick())
        clock[0] += timedelta(seconds=0.5)

    async def fake_sleep(seconds):
        pass_end = clock[0]
        await asyncio.gather(*jobs._detached_tasks.values())    # it ends after the pass
        if len(starts) >= passes or seconds == 60 and pass_end - start > timedelta(seconds=60 * passes):
            raise asyncio.CancelledError
        clock[0] = pass_end + timedelta(seconds=seconds)

    start = clock[0]
    clock_of_jobs, interval = jobs.utc_now, jobs._get_tick_interval
    build_export.tick, jobs.utc_now, jobs._get_tick_interval = timed, lambda: clock[0], lambda: 60
    jobs._SUB_TASKS[:] = row
    asyncio.sleep = fake_sleep
    try:
        asyncio.run(jobs._world_admin_tick_loop())
    finally:
        asyncio.sleep = sleep
        build_export.tick, jobs.utc_now, jobs._get_tick_interval = tick, clock_of_jobs, interval
        jobs._SUB_TASKS[:] = table
        jobs._detached_tasks.clear()
        jobs._last_run.clear()
    return said, [round((s - starts[0]).total_seconds()) for s in starts]


if __name__ == "__main__":
    sys.exit(main())
