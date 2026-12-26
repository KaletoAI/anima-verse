#!/usr/bin/env python3
"""Errors that a normal value hides leave a trace (review 2026-12-25, server-structure #3).

Usage: PYTHONPATH=. ./.venv/bin/python scripts/smoke_swallowed_errors.py [--lower]
No server, no world: every read below runs into a database that refuses.

[1] ``log.swallowed``: three calls of one place within an hour give 1 WARNING with a traceback and 2 DEBUG lines; another
    place has its own WARNING; after 3600 s the first place warns again (2 in all).
[2] A guard whose state cannot be read holds: the loop is paused (frozen, asleep, queue), the character is nowhere — and so
    neither thinks nor answers. Each leaves its WARNING.
[3] The readers keep their normal value: a card without its seven parts is still a card, a feature is on, the items are an
    empty list, a status is "" — with ``strict`` it raises. Each leaves its WARNING.
[4] The ratchet: per file of app/ the number of handlers for any exception (bare, Exception, BaseException) that leave no
    trace — they do not log, not raise, and do not use the exception — may only fall. The numbers are in
    scripts/silent_handlers.json; ``--lower`` takes over lower ones, never a higher one. A new handler that goes on with a
    normal value calls ``log.swallowed``. Checked on source text first: pass, a return and a guarded raise count; a log
    line, a plain raise, swallowed and a used exception do not (3 of 7)."""
import ast
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NUMBERS = ROOT / "scripts" / "silent_handlers.json"
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


LOG_CALLS = {"debug", "info", "warning", "error", "exception", "critical", "log", "swallowed", "print", "print_exc"}


def silent(handler) -> bool:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    if not any(k is None or getattr(k, "id", "") in ("Exception", "BaseException") for k in kinds):
        return False
    if any(isinstance(statement, ast.Raise) for statement in handler.body):
        return False
    for node in (n for statement in handler.body for n in ast.walk(statement)):
        if isinstance(node, ast.Call) and (getattr(node.func, "attr", "") or getattr(node.func, "id", "")) in LOG_CALLS:
            return False
        if handler.name and isinstance(node, ast.Name) and node.id == handler.name:
            return False
    return True


def silent_lines(source: str) -> list:
    return [n.lineno for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ExceptHandler) and silent(n)]


class Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def warned(self) -> list:
        """The places that warned since the last call, with a traceback."""
        out = [r.args[0] for r in self.records if r.levelno == logging.WARNING and r.exc_info and r.args]
        self.records.clear()
        return out


def behaviour() -> None:
    os.environ["LOG_LEVEL"] = "DEBUG"
    tmp = tempfile.mkdtemp(prefix="swallowed-")
    os.environ.update(STORAGE_DIR=f"{tmp}/world", INSTANCE_DIR=f"{tmp}/instance")
    from app.core import paths
    paths.init(Path(tmp) / "world")
    from app.core import log
    lines = Lines()
    logger = log.get_logger("smoke")   # sets up the root logger, which drops the handlers it had
    logging.getLogger().addHandler(lines)

    print("[1] one WARNING per place and hour")
    clock = [1000.0]

    class Time:
        monotonic = staticmethod(lambda: clock[0])

    real_time, log.time = log.time, Time

    def fail(key):
        try:
            raise OSError("refused")
        except OSError:
            log.swallowed(logger, key)

    def levels():
        out = [(r.levelname, r.args[0], bool(r.exc_info)) for r in lines.records]
        lines.records.clear()
        return out

    for _ in range(3):
        fail("a")
    fail("b")
    check("[1] a, a, a, b", levels(), [("WARNING", "a", True), ("DEBUG", "a", True), ("DEBUG", "a", True),
                                       ("WARNING", "b", True)])
    clock[0] += 3599
    fail("a")
    clock[0] += 1
    fail("a")
    check("[1] after an hour", levels(), [("DEBUG", "a", True), ("WARNING", "a", True)])
    log.time = real_time

    print("[2] an unreadable guard holds")
    from app.core import agent_loop, task_queue
    from app.models import character, character_template, inventory, world

    def refuse(*_a, **_kw):
        raise OSError("refused")

    for module in (character, inventory, world):
        module.get_connection = refuse
    check("[2] frozen or not is unknown: paused", agent_loop._is_paused(), True)
    check("[2] it says so", lines.warned(), ["agent_loop._is_paused"])
    check("[2] asleep or not is unknown: paused", agent_loop._is_reaction_paused(), True)
    check("[2] it says so", lines.warned(), ["agent_loop._is_reaction_paused: world sleep"])
    from app.core import periodic_jobs, timeutils
    from app.scheduler.scheduler_manager import SchedulerManager
    check("[2] the world tick: paused", periodic_jobs._is_paused(), True)
    check("[2] it says so", lines.warned(), ["periodic_jobs._is_paused: world freeze"])
    real_held, world.is_world_held = world.is_world_held, lambda key: False
    real_queue, task_queue.get_task_queue = task_queue.get_task_queue, refuse
    check("[2] the queue's pause is unknown: paused", periodic_jobs._is_paused(), True)
    check("[2] it says so", lines.warned(), ["periodic_jobs._is_paused: queue pause"])
    world.is_world_held, task_queue.get_task_queue = real_held, real_queue
    ran = []
    scheduler = SchedulerManager.__new__(SchedulerManager)
    scheduler._game_jobs = {"j": {"id": "j", "trigger": {"type": "date"}}}
    scheduler._job_due = lambda job: True
    scheduler._log_execution = lambda *a, **kw: None
    real_execute, scheduler._execute_job = scheduler._execute_job, lambda job: ran.append(job["id"])
    scheduler._game_dispatch()
    check("[2] no due job is dispatched or dropped", (ran, list(scheduler._game_jobs)), ([], ["j"]))
    check("[2] it says so", lines.warned(), ["scheduler_manager._game_dispatch"])
    check("[2] nor run", real_execute({"id": "j", "action": {"type": "x"}})["status"], "skipped")
    lines.warned()
    # Readable at the dispatch, no longer at the job: it did not run, so the one-time job stays due.
    answers = iter([False, True])
    scheduler._execute_job, world.is_world_held = real_execute, lambda key: next(answers)
    scheduler._game_dispatch()
    check("[2] a job held in the second look stays registered", list(scheduler._game_jobs), ["j"])
    world.is_world_held = real_held
    lines.warned()
    # The clocks: the anchors say "written for a frozen world", the live flag cannot be read.
    real_setting = world.get_world_setting
    world.get_world_setting = lambda key, default="", **kw: (
        refuse() if key == world.WORLD_FROZEN_KEY else "1" if key.endswith("anchors_frozen") else default)
    timeutils._game_cache, timeutils._motion_cache = {}, {}
    check("[2] both clocks stand, nothing cached",
          [(a["frozen"], a["loaded"]) for a in (timeutils._load_game_anchors(), timeutils._load_motion_anchors())]
          + [timeutils._game_cache, timeutils._motion_cache], [(True, False), (True, False), {}, {}])
    check("[2] it says so", lines.warned(), ["timeutils._live_freeze"])
    world.get_world_setting = real_setting
    real_sleeping, world.is_world_sleeping = world.is_world_sleeping, lambda **_kw: False
    task_queue.get_task_queue = refuse
    check("[2] the queue's pause is unknown: paused", agent_loop._is_reaction_paused(), True)
    check("[2] it says so", lines.warned(), ["agent_loop._is_reaction_paused: queue pause"])
    world.is_world_sleeping = real_sleeping
    check("[2] the status is unknown: nowhere", agent_loop._out_of_world("Demo"), True)
    check("[2] it says so", lines.warned(), ["agent_loop._out_of_world"])
    check("[2] so no thought and no answer",
          (agent_loop._is_agent_eligible("Demo"), agent_loop._is_respond_eligible("Demo")), (False, False))

    print("[3] the readers keep their normal value")
    lines.warned()
    check("[3] status", character.get_character_status("Demo"), "")
    check("[3] it says so", lines.warned(), ["character.get_character_status"])
    try:
        character.get_character_status("Demo", strict=True)
        raised = False
    except OSError:
        raised = True
    check("[3] strict raises", raised, True)
    character.list_existing_characters = refuse
    check("[3] exists", (character.character_exists("Demo"), lines.warned()), (False, ["character.character_exists"]))
    items = Path(tmp) / "items.json"
    items.write_text("{broken")
    inventory._get_items_file = lambda: items
    check("[3] items", inventory._load_items(), [])
    check("[3] it says so", "inventory._load_items: json file" in lines.warned(), True)
    real_features, character_template.template_features = character_template.template_features, refuse
    check("[3] feature", character_template.is_feature_enabled("Demo", "thoughts_enabled", profile={}, config={}), True)
    check("[3] it says so", "character_template.is_feature_enabled: template" in lines.warned(), True)
    character_template.template_features = real_features

    from app.core import character_ops, interaction_engine, places
    from app.routes import play
    play._expr_version = lambda name: ""
    for module, name in ((character, "get_character_current_feeling"), (character, "get_effective_activity"),
                         (character, "get_character_profile_image"), (places, "place_of"),
                         (interaction_engine, "get_interaction"), (character_ops, "build_active_conditions"),
                         (character_ops, "build_status_effects")):
        setattr(module, name, refuse)
    lines.warned()
    card = play._state_block("Demo")
    check("[3] the card stays", (card["name"], card["mood"], card["conditions"], card["interaction"]), ("Demo", "", [], None))
    check("[3] its seven parts say so", sorted(k.split(": ")[1] for k in lines.warned() if k.startswith("play._state_block")),
          ["activity", "conditions", "interaction", "mood", "place", "profile image", "status effects"])


def ratchet(lower: bool) -> None:
    print("[4] handlers without a trace")
    sample = "\n".join(f"try:\n    x()\nexcept Exception as e:\n    {body}" for body in (
        "pass", "y = 1", "if strict: raise", "logger.debug('x')", "raise", "swallowed(logger, 'x')", "y = str(e)"))
    check("[4] self-test", len(silent_lines(sample)), 3)
    now = {}
    for path in sorted((ROOT / "app").rglob("*.py")):
        found = silent_lines(path.read_text(encoding="utf-8"))
        if found:
            now[path.relative_to(ROOT).as_posix()] = found
    known = json.loads(NUMBERS.read_text()) if NUMBERS.is_file() else {}
    more = {name: f"{len(found)} instead of {known.get(name, 0)}, at lines {found}" for name, found in now.items()
            if len(found) > known.get(name, 0)}
    for name, text in more.items():
        print(f"         {name}: {text}")
    check("[4] no file has more of them", sorted(more), [])
    fewer = {name: len(now.get(name, [])) for name, count in known.items() if len(now.get(name, [])) < count}
    if fewer and lower:
        kept = {name: fewer.get(name, count) for name, count in known.items()}
        NUMBERS.write_text(json.dumps({n: c for n, c in sorted(kept.items()) if c}, indent=1) + "\n")
    if fewer:
        print(f"  note: {len(fewer)} files have fewer now" + (" — taken over" if lower else " — run with --lower to keep that"))
    print(f"  {sum(map(len, now.values()))} in {len(now)} files")


if __name__ == "__main__":
    ratchet("--lower" in sys.argv[1:])
    behaviour()
    print("\nALL GREEN" if not FAILS else "\nFAILED: " + ", ".join(FAILS))
    sys.exit(1 if FAILS else 0)
