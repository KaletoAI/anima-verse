#!/usr/bin/env python3
"""Smoke: repeating quests and pinned roles (quest stage 5, task 1).

Throwaway storage (paths.init(<tmpdir>) BEFORE importing any world-DB module), no server, no LLM.

Usage:
    ./.venv/bin/python scripts/smoke_quest_repeat.py

FIXTURE
    Location "market" (room "square"). Template "Errand": role place (location), one step at_place place.
    Game time set to Y0001-D010T12:00:00 (= T) before each timed case.

WHAT FOLLOWS BY HAND (plan 2026-12-08-quest-stage5.md rulings 1 and 2)
  (a) validate_template: repeat {"mode": "x"} -> repeat.mode bad_value; {"mode": "cooldown", "cooldown_s": 60}
      -> repeat.cooldown_s bad_value (minimum 3600); {"mode": "manual", "cooldown_s": 10} -> not_allowed_here;
      {"mode": "once", "extra": 1} -> unknown_key; dependencies [{"role": "nope", ...}] -> unknown_role; the same
      role twice -> duplicate; [{"role": "place"}] -> shape; a clean cooldown 7200 + dependency place=market -> [].
  (b) dependency_bindings -> {"place": {"location_id": "market"}}; a malformed entry is skipped.
  (c) once: a second start while the first run is open -> QuestRefused repeat_once; set done -> still refused.
      A once template whose only run FAILED starts again.
  (d) cooldown 7200 s: run ended done at T. tick at T+3599 s -> started [] ; at T+7200 s -> one run,
      started_by "repeat", bindings equal to the first run's; a second tick -> nothing (a run is open).
  (e) The repeat run counts in quest_auto.open_auto_count() (1); with quests.max_open_auto_quests = 1 a second
      due cooldown template is not started (skipped "cap").
  (f) A cancelled or broken last run is not restarted, also long after the cooldown; a FAILED last run is restarted
      once the cooldown has passed.
  (i) A template due by due() that the admin starts before the repeat does -> tick starts nothing and refuses
      nothing (code already_running is skipped silently); one open run. Four threads calling
      start_run(only_if_idle=True) on an idle template at once -> exactly one run, three already_running.
  (g) Frozen world -> tick() == {"skipped": "frozen"}.
  (h) Store: create_template(repeat=..., dependencies=...) round-trips; update_template accepts both keys.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES: list[str] = []
CHECKS = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'ok  ' if cond else 'FAIL'} {label}" + (f" ({detail})" if detail and not cond else ""))
    if not cond:
        FAILURES.append(label)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="quest-repeat-")
    os.environ["STORAGE_DIR"] = tmp
    os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")
    from app.core import paths
    paths.init(tmp)

    from app.core import config, db, quest_auto, quest_engine, quest_repeat, quest_types
    from app.core.game_time import GameDuration, GameTime
    from app.core.timeutils import set_game_time
    from app.models import quests, world

    db.init_schema()
    quest_types.register()
    world.upsert_location({"id": "market", "name": "Market", "entry_room": "square",
                           "rooms": [{"id": "square", "name": "Square"}]}, sync_world=False)
    T = GameTime.parse("Y0001-D010T12:00:00")
    base = {"title": "Errand", "roles": [{"key": "place", "kind": "location", "description": "where"}],
            "steps": [{"id": "s1", "text": "Go to {place}",
                       "condition": {"type": "at_place", "params": {"place": "place"}}}]}
    bind = {"place": {"location_id": "market"}}
    cfg: dict = {"quests.max_open_auto_quests": 5}

    def fake_get(key, default=None):
        return cfg[key] if key in cfg else default

    def codes(t):
        return [(i["path"], i["code"]) for i in quest_engine.validate_template(t)]

    def mk(**extra):
        return quests.create_template(**base, state="ready", **extra)

    with patch.object(config, "get", side_effect=fake_get):
        print("(a) validation")
        check("bad mode", ("repeat.mode", "bad_value") in codes({**base, "repeat": {"mode": "x"}}))
        check("short cooldown", ("repeat.cooldown_s", "bad_value")
              in codes({**base, "repeat": {"mode": "cooldown", "cooldown_s": 60}}))
        check("cooldown on manual", ("repeat.cooldown_s", "not_allowed_here")
              in codes({**base, "repeat": {"mode": "manual", "cooldown_s": 10}}))
        check("unknown key", ("repeat.extra", "unknown_key") in codes({**base, "repeat": {"mode": "once", "extra": 1}}))
        check("unknown role", ("dependencies.0.role", "unknown_role")
              in codes({**base, "dependencies": [{"role": "nope", "binding": {"name": "X"}}]}))
        check("duplicate role", ("dependencies.1.role", "duplicate")
              in codes({**base, "dependencies": [{"role": "place", "binding": bind["place"]}] * 2}))
        check("shape", ("dependencies.0", "shape") in codes({**base, "dependencies": [{"role": "place"}]}))
        clean = {**base, "repeat": {"mode": "cooldown", "cooldown_s": 7200},
                 "dependencies": [{"role": "place", "binding": bind["place"]}]}
        check("clean", codes(clean) == [], str(codes(clean)))

        print("(b) dependency bindings")
        check("dependency_bindings", quest_engine.dependency_bindings(clean) == bind)
        check("malformed skipped", quest_engine.dependency_bindings(
            {"dependencies": [{"role": "place"}, {"role": "x", "binding": {"name": "A"}}]}) == {"x": {"name": "A"}})

        print("(c) once")
        set_game_time(T)
        once = mk(repeat={"mode": "once"})
        r1 = quest_engine.start_run(once["id"], bind)
        try:
            quest_engine.start_run(once["id"], bind)
            check("refused while open", False)
        except quest_engine.QuestRefused as e:
            check("refused while open", any(i["code"] == "repeat_once" for i in e.issues), str(e.issues))
        quests.set_run_state(r1["id"], "done")
        try:
            quest_engine.start_run(once["id"], bind)
            check("second start refused", False)
        except quest_engine.QuestRefused as e:
            check("second start refused", any(i["code"] == "repeat_once" for i in e.issues), str(e.issues))
        once2 = mk(repeat={"mode": "once"})
        r2 = quest_engine.start_run(once2["id"], bind)
        quests.set_run_state(r2["id"], "failed")
        check("after a failed run it starts again", quest_engine.start_run(once2["id"], bind)["state"] == "open")

        print("(d) cooldown")
        set_game_time(T)
        cd = mk(**{k: clean[k] for k in ("repeat", "dependencies")})
        first = quest_engine.start_run(cd["id"], bind)
        quests.set_run_state(first["id"], "done")
        set_game_time(T + GameDuration(3599))
        check("not yet due", quest_repeat.tick().get("started") == [])
        set_game_time(T + GameDuration(7200))
        res = quest_repeat.tick()
        rep = quests.get_run(res["started"][0]) if res.get("started") else {}
        check("restarted once", len(res.get("started") or []) == 1 and rep.get("started_by") == "repeat"
              and rep.get("bindings") == bind, str(res))
        check("open run blocks a second restart", quest_repeat.tick().get("started") == [])

        print("(e) budget")
        check("repeat run counts", quest_auto.open_auto_count() == 1, str(quest_auto.open_auto_count()))
        cfg["quests.max_open_auto_quests"] = 1
        cd2 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        x = quest_engine.start_run(cd2["id"], bind)
        quests.set_run_state(x["id"], "done")
        set_game_time(T + GameDuration(20000))
        res = quest_repeat.tick()
        check("cap holds the second", res.get("skipped") == "cap" and not res.get("started"), str(res))
        cfg["quests.max_open_auto_quests"] = 5

        print("(f) cancelled ends the repeat")
        cd3 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        y = quest_engine.start_run(cd3["id"], bind)
        quest_engine.cancel_run(y["id"])
        set_game_time(T + GameDuration(90000))
        check("cancelled not restarted", quest_repeat.due(quests.get_template(cd3["id"]),
                                                          (T + GameDuration(90000)).total_seconds) is None)
        cd4 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        z = quest_engine.start_run(cd4["id"], bind)
        quests.set_run_state(z["id"], "broken")
        check("broken not restarted", quest_repeat.due(quests.get_template(cd4["id"]),
                                                       (T + GameDuration(90000)).total_seconds) is None)
        cd5 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        w = quest_engine.start_run(cd5["id"], bind)
        quests.set_run_state(w["id"], "failed")
        ended = quests.get_run(w["id"])["ended_game_ts"]
        due_at = GameTime.parse(ended).total_seconds + 3600
        check("failed restarted after cooldown",
              quest_repeat.due(quests.get_template(cd5["id"]), due_at - 1) is None
              and (quest_repeat.due(quests.get_template(cd5["id"]), due_at) or {}).get("id") == w["id"])

        print("(i) due() then someone else starts first")
        cd6 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        v = quest_engine.start_run(cd6["id"], bind)
        quests.set_run_state(v["id"], "failed")
        ended_v = quests.get_run(v["id"])
        quest_engine.start_run(cd6["id"], bind)  # the admin, between due() and the repeat's start
        with patch.object(quest_repeat, "due", lambda tpl, now: ended_v if tpl["id"] == cd6["id"] else None):
            res = quest_repeat.tick()
        check("repeat skipped, not refused", res.get("started") == [] and res.get("refused") == [], str(res))
        check("one open run", quests.count_runs(quests.RUN_OPEN_STATES, template_id=cd6["id"]) == 1)
        cd7 = mk(repeat={"mode": "cooldown", "cooldown_s": 3600})
        import threading
        outcomes: list = []

        def _start() -> None:
            try:
                quest_engine.start_run(cd7["id"], bind, started_by="repeat", only_if_idle=True)
                outcomes.append("started")
            except quest_engine.QuestRefused as e:
                outcomes.append(e.issues[0]["code"])
        threads = [threading.Thread(target=_start) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        check("four concurrent idle starts -> one run", sorted(outcomes) == ["already_running"] * 3 + ["started"]
              and quests.count_runs(quests.RUN_OPEN_STATES, template_id=cd7["id"]) == 1, str(outcomes))

        print("(g) frozen")
        world.set_world_frozen(True)
        check("frozen skip", quest_repeat.tick() == {"skipped": "frozen"})
        world.set_world_frozen(False)

        print("(h) store")
        t = quests.get_template(cd["id"])
        check("round trip", t["repeat"] == clean["repeat"] and t["dependencies"] == clean["dependencies"])
        u = quests.update_template(cd["id"], {"repeat": {"mode": "once"}, "dependencies": []},
                                   base_revision=t["revision"])
        check("update both", u["repeat"] == {"mode": "once"} and u["dependencies"] == [])

    quest_engine.drain()
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} of {CHECKS} checks: {FAILURES}")
        return 1
    print(f"PASS ({CHECKS} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
