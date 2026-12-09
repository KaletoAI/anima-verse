#!/usr/bin/env python3
"""Smoke: quest stories told chapter by chapter (quest stage 4).

Throwaway storage (paths.init(<tmpdir>) BEFORE importing any world-DB module),
no server, no real task queue, no real LLM (the authoring pipeline and the
chapter summary are stubbed per case; case (s) runs the real generate() in
story mode against a scripted llm_call).

Usage:
    ./.venv/bin/python scripts/smoke_quest_stories.py

FIXTURE
    Locations "inn" (room "hall") and "market" (room "square").
    Characters Ava (avatar of user "demo", at inn/hall), Bram and Cora (NPCs at inn/hall).
    Stub generate(brief, mode, story, anchor): returns a clean one-step quest
    "Errand <n>" (role "place" = market, condition at_place), ok=True, unless the
    case scripts something else. Every call is recorded with its arguments.
    Stub summarize(story, chapter, runs): returns "S<chapter number>" and records
    the outcome lines it was given.

WHAT FOLLOWS BY HAND (from the stage 4 design: frame -> chapters written during
play -> summary feeds the next chapter; approval mode; failure, halt, stop, freeze)
  (a) Frame checks: 4 quests in a chapter, an empty goal, approval "x", a
      13th chapter and a non-list cast each refuse create_story (ValueError).
  (b) start(): a story without chapters -> code "no_chapters"; with
      quests.max_running_stories = 0 -> code "cap"; a story that is not draft -> "bad_state".
  (c) Story A (approval auto, chapters [goal "Find the thief" x2 quests, goal
      "Bring him to justice" x1], cast ["Bram"]): start() -> state running,
      current_chapter 0, chapter 0 row pending, ONE job submitted with task type
      "quest_story", payload {"story_id": A}, agent_name "story:A", deduplicate=True.
  (d) advance(A): generate called 2x, both mode "story", anchor "Bram"; the story
      block names "THIS CHAPTER" and "Find the thief"; the 2nd call's block lists
      the 1st quest's title under "Quests already written". Chapter 0 -> open with
      2 runs (story_id A, chapter_index 0, started_by "story", state open); both
      templates origin "story", kept False, state ready. Status "waiting".
  (e) advance(A) again with both runs open: status "waiting", summarize not called.
  (f) Ava walks to market -> quest_engine.evaluate("Ava") finishes BOTH runs
      (each has the one step at_place market) -> done, step_log avatar Ava; each
      end went through _after_run_ended -> on_run_ended -> a job submit for A
      (2 more submits).
      For the "still open" thread the 2nd quest instead gets a 2-step template:
      step 2 "Ask Cora about the thief" (spoke_with cora) - so after Ava's walk
      run 2 is open at step 2, then cancel_run(run 2) -> cancelled.
  (g) advance(A): summarize called once for chapter 0 with outcome lines that
      contain 'done: Walk to {place}' rendered as "done: Walk to Market (by Ava)"
      and 'stopped at: Ask Cora about the thief' and the state "cancelled";
      chapter 0 ended with summary "S1"; current_chapter 1; chapter 1 generated
      from a story block containing "Chapter 1: S1" and "Still open from the last
      chapter:" with "Ask Cora about the thief" - the second chapter refers to
      how the first went. Chapter 1 open with 1 run (chapter_index 1).
  (h) Cancel chapter 1's run -> advance -> summary "S2", story finished.
  (i) Story B (approval manual, 1 chapter x1 quest): start + advance -> chapter
      awaiting, 0 runs; approve(B, 0) -> open, 1 run with the proposed bindings.
  (j) Story C (manual): the generated template set to draft -> approve refuses
      with code "invalid" naming "not ready"; 0 runs started.
  (k) Story D (auto) whose generate answers ok=False with a template and an
      issue -> template stored as draft, chapter awaiting (not opened), the
      issue kept on the chapter entry.
  (l) Story E (auto) whose generate answers no template -> chapter failed;
      retry() -> pending; advance with the good stub -> open.
  (m) Story F (auto): its chapter runs set broken -> advance -> chapter halted,
      story halted with issue "all_broken"; retry() -> story running, chapter pending.
  (n) stop(F after retry+advance, runs open) -> story stopped, its open runs cancelled.
  (o) World frozen: advance returns "frozen", generate not called; tick() -> skipped "frozen".
  (p) update_story: a stale base_revision -> StaleRevision; changing the goal of a
      chapter a running story reached -> ValueError; appending a later chapter -> ok.
  (q) Summary failure: summarize raises -> status "summary_failed", chapter stays
      open, story issue "summary_failed"; the next advance with a working stub ends it.
  (r) Wiring: config quests.max_running_stories (default 1, world scope);
      periodic _SUB_TASKS has (_sub_quest_stories, 60, "quest_stories"); task
      quest_story_summary in TASK_TYPES and TASK_REQUIREMENTS, fallback_parent ->
      "chat_stream"; the summary template renders with all its placeholders.
  (t) Cleanup keeps a live story's runs: story T (auto, 2 chapters) with its chapter-1 run cancelled
      and quest_book.CHRONICLE_SIZE patched to 0 -> quest_effects._drop_generated_templates() drops
      nothing of T (run and template stay); after stop(T) the same call drops that template (>= 1).
  (u) Stop while the chapter is written: generate calls stop() on its first call -> status "lost",
      story stopped, no run of the story, and the template that call produced is deleted.
  (v) Two approves at once (two threads, manual story): exactly ONE run for the one quest; the
      losing approve is refused (StoryRefused) and the chapter names that one run.
  (w) Approve with every start refused (start_run patched to raise QuestRefused) -> StoryRefused
      "invalid", the chapter stays awaiting, no run.
  (x) Retry an awaiting chapter: state pending, the old run-less template deleted, advance writes it again.
  (y) Halted then retried: after the new attempt's run is cancelled, the summary input names only the
      new quest, not the broken runs of the dropped attempt.
  (z) Summary failing 3 times (MAX_SUMMARY_ATTEMPTS): two advances answer "summary_failed", the third
      ends the chapter with the plain outcome lines as summary (contains 'Quest "').
  (aa) Approve with a bindings override for the template -> the run is bound to "inn", not "market".
  (bb) Orphaned story template (unkept, no run, no chapter names it): created 25 h ago -> dropped by
      _drop_generated_templates; created now -> kept.
  (cc) Approve refuses a template an admin gave a start_condition (invalid, not_allowed_story); a
      running story whose chapter is halted (a crash between the two halts) is queued by tick() and
      advance() halts the story.
  (dd) Chapter crash recovery:
      - Auto-approval story DD (2 chapters) whose chapter 0 was written as "awaiting" with a ready
        template entry (run_id "") and whose run was started with story_id=DD, chapter_index=0 before
        the chapter row was updated: tick() queues DD; advance(DD) opens chapter 0 from the stored
        entry without calling generate again and adopts the already-started run instead of starting a
        second one (len(chapter_runs(DD, 0)) == 1, chapter state "open", entry run_id == that run's id).
        Manual approve() on an awaiting manual chapter with an already-started run adopts it too.
      - After chapter 0 ends and chapter 1 opens, an orphan open run started for chapter 0 (ended,
        not named in chapter 0's quests, not chapter 1's run) is cancelled by tick() while chapter 1's
        current run stays "open".
  (s) Real generate(mode="story") with scripted llm_call: a template whose role
      "place" is unbound -> ok False with an "unbound" issue (after the one repair
      round answers the same); with every role bound -> ok True and bindings not
      forced onto the anchor; a start_condition -> ok False with "not_allowed_story".
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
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


class _FakeTaskQueue:
    def __init__(self) -> None:
        self.submitted: list[dict] = []

    def submit(self, task_type: str, payload: dict, **kwargs) -> str:
        self.submitted.append({"task_type": task_type, "payload": payload, **kwargs})
        return f"t{len(self.submitted)}"

    def register_handler(self, *_a, **_k) -> None:
        pass


def _template(n: int, two_steps: bool = False) -> dict:
    steps = [{"id": "s1", "text": "Walk to {place}",
              "condition": {"type": "at_place", "params": {"place": "place"}}}]
    roles = [{"key": "place", "kind": "location", "description": "where"}]
    if two_steps:
        roles.append({"key": "cora", "kind": "character", "description": "witness"})
        steps.append({"id": "s2", "text": "Ask Cora about the thief",
                      "condition": {"type": "spoke_with", "params": {"character": "cora"}}})
    return {"title": f"Errand {n}", "summary": "", "roles": roles, "steps": steps}


class _Gen:
    """Scripted stand-in for quest_authoring.generate."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.script: list = []   # per call: None = clean default, or a dict result, or "two_steps"

    def __call__(self, brief, *, mode="admin", story="", anchor=None, **kw):
        n = len(self.calls) + 1
        self.calls.append({"brief": brief, "mode": mode, "story": story, "anchor": anchor})
        item = self.script.pop(0) if self.script else None
        if isinstance(item, dict):
            return item
        tpl = _template(n, two_steps=(item == "two_steps"))
        bindings = {"place": {"location_id": "market"}}
        if item == "two_steps":
            bindings["cora"] = {"name": "Cora"}
        return {"ok": True, "template": tpl, "bindings": bindings, "issues": [], "phase": "done"}


class _Sum:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.fail = False

    def __call__(self, story, chapter, runs):
        from app.core.quest_story import outcome_lines
        if self.fail:
            raise RuntimeError("summary model down")
        self.calls.append(outcome_lines(runs))
        return f"S{int(chapter['idx']) + 1}"


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="quest-stories-")
    os.environ["STORAGE_DIR"] = tmp
    os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")
    from app.core import paths
    paths.init(tmp)

    from app.core import (config, config_scope, db, llm_router, llm_tasks, periodic_jobs, quest_engine,
                          quest_story, quest_types)
    from app.core.config_schema import SECTIONS
    from app.core.prompt_templates import render_task
    from app.core.users import create_user, update_user
    from app.models import character as chars, quest_stories as qs, quests, world

    db.init_schema()
    quest_types.register()
    for loc, room, x in (("inn", "hall", 0.0), ("market", "square", 30.0)):
        world.upsert_location({"id": loc, "name": loc.capitalize(), "entry_room": room, "pos_x": x, "pos_z": 0.0,
                               "rooms": [{"id": room, "name": room.capitalize()}]}, sync_world=False)
    for name in ("Ava", "Bram", "Cora"):
        assert chars.save_character_profile(name, {"current_location": "inn", "current_room": "hall"},
                                            create_new=True), name
    uid = create_user("demo", "smoke-password", allowed_characters=["Ava"])
    update_user(uid, settings={"active_character": "Ava"})

    fake_tq = _FakeTaskQueue()
    cfg: dict = {"quests.max_running_stories": 10}

    def fake_cfg_get(key, default=None):
        return cfg[key] if key in cfg else default

    gen, summ = _Gen(), _Sum()

    def adv(sid):
        return quest_story.advance(sid, generate_fn=gen, summarize_fn=summ)

    with patch("app.core.task_queue.get_task_queue", return_value=fake_tq), \
            patch.object(config, "get", side_effect=fake_cfg_get):
        print("(a) frame checks")
        for bad in ({"chapters": [{"goal": "g", "quests": 4}]}, {"chapters": [{"goal": " "}]},
                    {"approval": "x"}, {"chapters": [{"goal": "g"}] * 13}, {"cast_names": "Bram"}):
            try:
                qs.create_story(title="t", **bad)
                check(f"refused {sorted(bad)}", False)
            except ValueError:
                check(f"refused {sorted(bad)}", True)

        print("(b) start refusals")
        empty = qs.create_story(title="Empty")
        for code, setup in (("no_chapters", None), ("cap", 0)):
            sid = empty["id"] if code == "no_chapters" else qs.create_story(
                title="Capped", chapters=[{"goal": "g"}])["id"]
            if setup is not None:
                cfg["quests.max_running_stories"] = setup
            try:
                quest_story.start(sid)
                check(f"start refused {code}", False)
            except quest_story.StoryRefused as e:
                check(f"start refused {code}", e.code == code, e.code)
            cfg["quests.max_running_stories"] = 10

        print("(c) start story A")
        a = qs.create_story(title="The thief", premise="A thief haunts the inn.", direction="Catch him.",
                            cast_names=["Bram"], approval="auto",
                            chapters=[{"goal": "Find the thief", "quests": 2}, {"goal": "Bring him to justice"}])
        aid = a["id"]
        n0 = len(fake_tq.submitted)
        quest_story.start(aid)
        st = qs.get_story(aid)
        check("A running", st["state"] == "running" and st["current_chapter"] == 0)
        check("chapter 0 pending", (qs.get_chapter(aid, 0) or {}).get("state") == "pending")
        sub = fake_tq.submitted[n0:]
        check("one job submitted", len(sub) == 1 and sub[0]["task_type"] == "quest_story"
              and sub[0]["payload"] == {"story_id": aid} and sub[0]["agent_name"] == f"story:{aid}"
              and sub[0]["deduplicate"] is True, str(sub))
        try:
            quest_story.start(aid)
            check("restart refused", False)
        except quest_story.StoryRefused as e:
            check("restart refused bad_state", e.code == "bad_state")

        print("(d) chapter 1 written and opened")
        gen.script = [None, "two_steps"]
        res = adv(aid)
        check("status waiting", res["status"] == "waiting", str(res))
        check("generate called twice in story mode", len(gen.calls) == 2
              and all(c["mode"] == "story" and c["anchor"] == "Bram" for c in gen.calls))
        check("story block names the chapter", "THIS CHAPTER" in gen.calls[0]["story"]
              and "Find the thief" in gen.calls[0]["story"])
        check("2nd quest sees the 1st title", "Quests already written" in gen.calls[1]["story"]
              and "Errand 1" in gen.calls[1]["story"])
        ch0 = qs.get_chapter(aid, 0)
        runs0 = qs.chapter_runs(aid, 0)
        check("chapter 0 open with 2 runs", ch0["state"] == "open" and len(runs0) == 2, ch0["state"])
        check("runs marked", all(r["story_id"] == aid and r["chapter_index"] == 0 and r["started_by"] == "story"
                                 and r["state"] == "open" for r in runs0))
        tpls = [quests.get_template(q["template_id"]) for q in ch0["quests"]]
        check("templates generated story/unkept/ready", all(t and t["origin"] == "story" and t["kept"] is False
                                                           and t["state"] == "ready" for t in tpls))

        print("(e) waiting while runs are open")
        check("still waiting", adv(aid)["status"] == "waiting" and not summ.calls)

        print("(f) the avatar plays")
        n1 = len(fake_tq.submitted)
        assert chars.save_character_profile("Ava", {"current_location": "market", "current_room": "square"})
        quest_engine.evaluate("Ava")
        r1, r2 = (quests.get_run(r["id"]) for r in runs0)
        check("run 1 done by Ava", r1["state"] == "done" and r1["step_log"][0]["avatar"] == "Ava", r1["state"])
        check("run 2 at step 2", r2["state"] == "open" and r2["current_step"] == 1, f"{r2['state']} {r2['current_step']}")
        quest_engine.cancel_run(r2["id"])
        check("each end queued the story", len(fake_tq.submitted) - n1 == 2, str(len(fake_tq.submitted) - n1))

        print("(g) summary and chapter 2")
        gen_before = len(gen.calls)
        res = adv(aid)
        check("summary once", len(summ.calls) == 1, str(len(summ.calls)))
        lines = "\n".join(summ.calls[0]) if summ.calls else ""
        check("outcomes: done by Ava", "done: Walk to Market (by Ava)" in lines, lines)
        check("outcomes: cancelled and stopped at", "cancelled" in lines
              and "stopped at: Ask Cora about the thief" in lines, lines)
        ch0 = qs.get_chapter(aid, 0)
        check("chapter 0 ended S1", ch0["state"] == "ended" and ch0["summary"] == "S1")
        check("current chapter 1", qs.get_story(aid)["current_chapter"] == 1)
        block = gen.calls[gen_before]["story"] if len(gen.calls) > gen_before else ""
        check("chapter 2 built on chapter 1", "Chapter 1: S1" in block and "Still open from the last chapter:" in block
              and "Ask Cora about the thief" in block, block)
        runs1 = qs.chapter_runs(aid, 1)
        check("chapter 2 open with 1 run", (qs.get_chapter(aid, 1) or {}).get("state") == "open"
              and len(runs1) == 1 and runs1[0]["chapter_index"] == 1, res["status"])

        print("(h) last chapter ends the story")
        quest_engine.cancel_run(runs1[0]["id"])
        res = adv(aid)
        check("finished", res["status"] == "finished" and qs.get_story(aid)["state"] == "finished", str(res))
        check("chapter 2 summary S2", qs.get_chapter(aid, 1)["summary"] == "S2")

        print("(i) manual approval")
        b = qs.create_story(title="B", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(b["id"])
        check("B awaits", adv(b["id"])["status"] == "awaiting" and not qs.chapter_runs(b["id"], 0))
        quest_story.approve(b["id"], 0)
        rb = qs.chapter_runs(b["id"], 0)
        check("B approved -> open, 1 run", qs.get_chapter(b["id"], 0)["state"] == "open" and len(rb) == 1
              and rb[0]["bindings"] == {"place": {"location_id": "market"}})

        print("(j) approval refused for a draft template")
        c = qs.create_story(title="C", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(c["id"])
        adv(c["id"])
        tid = qs.get_chapter(c["id"], 0)["quests"][0]["template_id"]
        t = quests.get_template(tid)
        quests.update_template(tid, {"state": "draft"}, base_revision=t["revision"])
        try:
            quest_story.approve(c["id"], 0)
            check("approve refused", False)
        except quest_story.StoryRefused as e:
            check("approve refused invalid / not ready", e.code == "invalid"
                  and any("not ready" in i["message"] for i in e.issues), str(e.issues))
        check("no run started", not qs.chapter_runs(c["id"], 0))

        print("(k) not-ok quest -> draft, chapter awaits")
        d = qs.create_story(title="D", approval="auto", chapters=[{"goal": "g"}])
        quest_story.start(d["id"])
        gen.script = [{"ok": False, "template": _template(99), "bindings": {},
                       "issues": [{"path": "bindings.place", "code": "unbound", "message": "Role 'place' is not bound"}],
                       "phase": "repair"}]
        check("D awaiting", adv(d["id"])["status"] == "awaiting")
        q = qs.get_chapter(d["id"], 0)["quests"][0]
        check("draft template kept with its issue", quests.get_template(q["template_id"])["state"] == "draft"
              and q["issues"] and q["issues"][0]["code"] == "unbound" and q["ok"] is False)

        print("(l) failed generation and retry")
        e_ = qs.create_story(title="E", approval="auto", chapters=[{"goal": "g"}])
        quest_story.start(e_["id"])
        gen.script = [{"ok": False, "template": None, "bindings": {},
                       "issues": [{"path": "", "code": "llm_failed", "message": "down"}], "phase": "draft"}]
        check("E failed", adv(e_["id"])["status"] == "failed"
              and qs.get_chapter(e_["id"], 0)["issues"][0]["code"] == "llm_failed")
        quest_story.retry(e_["id"])
        check("E pending after retry", qs.get_chapter(e_["id"], 0)["state"] == "pending")
        check("E open after advance", adv(e_["id"])["status"] == "waiting"
              and qs.get_chapter(e_["id"], 0)["state"] == "open")

        print("(m) every run broken halts the story")
        f = qs.create_story(title="F", approval="auto", chapters=[{"goal": "g"}])
        quest_story.start(f["id"])
        adv(f["id"])
        for r in qs.chapter_runs(f["id"], 0):
            quests.set_run_state(r["id"], "broken")
        check("F halted", adv(f["id"])["status"] == "halted" and qs.get_story(f["id"])["state"] == "halted"
              and qs.get_story(f["id"])["issues"][0]["code"] == "all_broken")
        quest_story.retry(f["id"])
        check("F running, chapter pending", qs.get_story(f["id"])["state"] == "running"
              and qs.get_chapter(f["id"], 0)["state"] == "pending")

        print("(n) stop cancels the open runs")
        adv(f["id"])
        open_runs = [r for r in qs.chapter_runs(f["id"], 0) if r["state"] == "open"]
        quest_story.stop(f["id"])
        check("F stopped", qs.get_story(f["id"])["state"] == "stopped")
        check("its open run cancelled", open_runs and all(quests.get_run(r["id"])["state"] == "cancelled"
                                                         for r in open_runs))
        check("advance idle", adv(f["id"])["status"] == "idle")

        print("(o) frozen world")
        g = qs.create_story(title="G", chapters=[{"goal": "g"}])
        quest_story.start(g["id"])
        calls = len(gen.calls)
        world.set_world_frozen(True)
        check("advance frozen", adv(g["id"])["status"] == "frozen" and len(gen.calls) == calls)
        check("tick frozen", quest_story.tick() == {"skipped": "frozen"})
        world.set_world_frozen(False)

        print("(p) frame edits")
        st = qs.get_story(aid)
        try:
            qs.update_story(aid, {"title": "x"}, base_revision=st["revision"] - 1)
            check("stale refused", False)
        except qs.StaleRevision:
            check("stale refused", True)
        h = qs.create_story(title="H", chapters=[{"goal": "one"}])
        quest_story.start(h["id"])
        hs = qs.get_story(h["id"])
        try:
            qs.update_story(h["id"], {"chapters": [{"goal": "changed"}]}, base_revision=hs["revision"])
            check("reached chapter fixed", False)
        except ValueError:
            check("reached chapter fixed", True)
        hs2 = qs.update_story(h["id"], {"chapters": [{"goal": "one"}, {"goal": "two"}]}, base_revision=hs["revision"])
        check("later chapter appended", len(hs2["chapters"]) == 2 and hs2["revision"] == hs["revision"] + 1)

        print("(q) summary failure")
        adv(h["id"])
        for r in qs.chapter_runs(h["id"], 0):
            quest_engine.cancel_run(r["id"])
        summ.fail = True
        check("summary_failed", adv(h["id"])["status"] == "summary_failed"
              and qs.get_chapter(h["id"], 0)["state"] == "open"
              and qs.get_story(h["id"])["issues"][0]["code"] == "summary_failed")
        summ.fail = False
        adv(h["id"])
        check("then ended", qs.get_chapter(h["id"], 0)["state"] == "ended" and qs.get_story(h["id"])["issues"] == [])

        print("(t) cleanup keeps a live story's runs")
        from app.core import quest_book, quest_effects
        tst = qs.create_story(title="T", chapters=[{"goal": "a"}, {"goal": "b"}])
        quest_story.start(tst["id"])
        adv(tst["id"])
        t_runs = qs.chapter_runs(tst["id"], 0)
        for r in t_runs:
            quest_engine.cancel_run(r["id"])
        t_tid = t_runs[0]["template_id"] if t_runs else ""
        with patch.object(quest_book, "CHRONICLE_SIZE", 0):
            quest_effects._drop_generated_templates()
            check("live story: run and template kept", quests.get_run(t_runs[0]["id"]) is not None
                  and quests.get_template(t_tid) is not None)
            quest_story.stop(tst["id"])
            dropped = quest_effects._drop_generated_templates()
            check("stopped story: template dropped", dropped >= 1 and quests.get_template(t_tid) is None, str(dropped))

        print("(u) stop while writing")
        su = qs.create_story(title="U", chapters=[{"goal": "g"}])
        quest_story.start(su["id"])

        def stopping_gen(brief, **kw):
            res = gen(brief, **kw)
            quest_story.stop(su["id"])
            return res

        before_tpls = {t["id"] for t in quests.list_templates()}
        res = quest_story.advance(su["id"], generate_fn=stopping_gen, summarize_fn=summ)
        new_tpls = {t["id"] for t in quests.list_templates()} - before_tpls
        check("lost, stopped, nothing left", res["status"] == "lost" and qs.get_story(su["id"])["state"] == "stopped"
              and not qs.chapter_runs(su["id"], 0) and not new_tpls, f"{res} {new_tpls}")

        print("(v) two approves at once")
        import threading
        sv = qs.create_story(title="V", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(sv["id"])
        adv(sv["id"])
        outcomes: list = []

        def approve_once():
            try:
                quest_story.approve(sv["id"], 0)
                outcomes.append("ok")
            except quest_story.StoryRefused as e:
                outcomes.append(e.code)

        ths = [threading.Thread(target=approve_once) for _ in range(2)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        v_runs = qs.chapter_runs(sv["id"], 0)
        v_ch = qs.get_chapter(sv["id"], 0)
        check("one run, one refusal", len(v_runs) == 1 and outcomes.count("ok") == 1 and len(outcomes) == 2,
              f"{len(v_runs)} {outcomes}")
        check("chapter names that run", v_ch["quests"][0]["run_id"] == (v_runs[0]["id"] if v_runs else None))

        print("(w) approve with every start refused")
        sw = qs.create_story(title="W", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(sw["id"])
        adv(sw["id"])
        with patch.object(quest_engine, "start_run",
                          side_effect=quest_engine.QuestRefused([{"path": "x", "code": "refused", "message": "m"}])):
            try:
                quest_story.approve(sw["id"], 0)
                check("refused invalid", False)
            except quest_story.StoryRefused as e:
                check("refused invalid", e.code == "invalid", e.code)
        check("still awaiting, no run", qs.get_chapter(sw["id"], 0)["state"] == "awaiting"
              and not qs.chapter_runs(sw["id"], 0))

        print("(x) retry an awaiting chapter")
        old_tid = qs.get_chapter(sw["id"], 0)["quests"][0]["template_id"]
        quest_story.retry(sw["id"])
        check("pending, old template gone", qs.get_chapter(sw["id"], 0)["state"] == "pending"
              and quests.get_template(old_tid) is None)
        check("written again", adv(sw["id"])["status"] == "awaiting"
              and qs.get_chapter(sw["id"], 0)["quests"][0]["template_id"] != old_tid)

        print("(y) halted, retried: old broken runs stay out")
        sy = qs.create_story(title="Y", chapters=[{"goal": "g"}])
        quest_story.start(sy["id"])
        adv(sy["id"])
        old_title = qs.get_chapter(sy["id"], 0)["quests"][0]["title"]
        for r in qs.chapter_runs(sy["id"], 0):
            quests.set_run_state(r["id"], "broken")
        adv(sy["id"])
        quest_story.retry(sy["id"])
        adv(sy["id"])
        new_ch = qs.get_chapter(sy["id"], 0)
        for r in quest_story.current_runs(sy["id"], new_ch):
            quest_engine.cancel_run(r["id"])
        n_calls = len(summ.calls)
        adv(sy["id"])
        lines = "\n".join(summ.calls[-1]) if len(summ.calls) > n_calls else ""
        check("summary sees only the new quest", lines and "broken" not in lines and old_title not in lines
              and new_ch["quests"][0]["title"] in lines, lines)

        print("(z) summary fallback")
        sz = qs.create_story(title="Z", chapters=[{"goal": "g"}])
        quest_story.start(sz["id"])
        adv(sz["id"])
        for r in qs.chapter_runs(sz["id"], 0):
            quest_engine.cancel_run(r["id"])
        summ.fail = True
        z1, z2, z3 = adv(sz["id"])["status"], adv(sz["id"])["status"], adv(sz["id"])["status"]
        summ.fail = False
        zc = qs.get_chapter(sz["id"], 0)
        check("2x failed, then outcomes", (z1, z2) == ("summary_failed", "summary_failed") and z3 == "finished"
              and zc["state"] == "ended" and 'Quest "' in zc["summary"], f"{z1} {z2} {z3} {zc['summary']!r}")

        print("(aa) bindings override")
        sa = qs.create_story(title="AA", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(sa["id"])
        adv(sa["id"])
        a_tid = qs.get_chapter(sa["id"], 0)["quests"][0]["template_id"]
        quest_story.approve(sa["id"], 0, {a_tid: {"place": {"location_id": "inn"}}})
        a_runs = qs.chapter_runs(sa["id"], 0)
        check("run bound to inn", len(a_runs) == 1 and a_runs[0]["bindings"] == {"place": {"location_id": "inn"}},
              str(a_runs[0]["bindings"] if a_runs else None))

        print("(bb) orphaned story templates")
        from app.core.db import transaction
        old = quests.create_template(**{k: v for k, v in _template(500).items()}, origin="story", state="ready",
                                     kept=False)
        fresh = quests.create_template(**{k: v for k, v in _template(501).items()}, origin="story", state="ready",
                                       kept=False)
        with transaction() as conn:
            conn.execute("UPDATE quest_templates SET created_at=? WHERE id=?",
                         ("2000-01-01T00:00:00+00:00", old["id"]))
        quest_effects._drop_generated_templates()
        check("old orphan dropped, fresh kept", quests.get_template(old["id"]) is None
              and quests.get_template(fresh["id"]) is not None)

        print("(cc) tick and approve rest")
        sc_ = qs.create_story(title="CC", approval="manual", chapters=[{"goal": "g"}])
        quest_story.start(sc_["id"])
        adv(sc_["id"])
        c_tid = qs.get_chapter(sc_["id"], 0)["quests"][0]["template_id"]
        c_t = quests.get_template(c_tid)
        quests.update_template(c_tid, {"start_condition": {"type": "at_place", "params": {"place": "place"}}},
                               base_revision=c_t["revision"])
        try:
            quest_story.approve(sc_["id"], 0)
            check("approve refuses start_condition", False)
        except quest_story.StoryRefused as e:
            check("approve refuses start_condition", e.code == "invalid"
                  and any(i["code"] == "not_allowed_story" for i in e.issues), str(e.issues))
        qs.update_chapter(sc_["id"], 0, state="halted")
        n_sub = len(fake_tq.submitted)
        quest_story.tick()
        check("tick queues a running story with a halted chapter",
              any(s["payload"] == {"story_id": sc_["id"]} for s in fake_tq.submitted[n_sub:]))
        check("advance finishes the halt", adv(sc_["id"])["status"] == "halted"
              and qs.get_story(sc_["id"])["state"] == "halted")

        print("(dd) chapter crash recovery: tick awaiting auto, adopt run, cancel orphan")
        cfg["quests.max_running_stories"] = 20
        sdd = qs.create_story(title="DD", approval="auto", chapters=[{"goal": "g1"}, {"goal": "g2"}])
        quest_story.start(sdd["id"])
        dd_tpl = quests.create_template(**_template(600), origin="story", state="ready", kept=False)
        dd_bnd = {"place": {"location_id": "market"}}
        qs.update_chapter(sdd["id"], 0, from_states=("pending",), state="awaiting",
                          quests=[{"template_id": dd_tpl["id"], "title": dd_tpl["title"],
                                   "bindings": dd_bnd, "ok": True, "issues": [], "run_id": ""}],
                          issues=[])
        crashed_run = quest_engine.start_run(dd_tpl["id"], dd_bnd, started_by="story",
                                             story_id=sdd["id"], chapter_index=0)
        n_sub = len(fake_tq.submitted)
        tick_res = quest_story.tick()
        check("auto awaiting chapter queued by tick",
              sdd["id"] in (tick_res.get("queued") or [])
              and any(s["payload"] == {"story_id": sdd["id"]} for s in fake_tq.submitted[n_sub:]),
              str(tick_res))
        check("crashed run kept while chapter still awaiting",
              quests.get_run(crashed_run["id"])["state"] == "open")
        gen_before_dd = len(gen.calls)
        res_dd = adv(sdd["id"])
        dd_runs0 = qs.chapter_runs(sdd["id"], 0)
        dd_ch0 = qs.get_chapter(sdd["id"], 0)
        check("reopen did not regenerate", len(gen.calls) == gen_before_dd)
        check("adopted existing run, chapter open",
              res_dd["status"] == "waiting" and dd_ch0["state"] == "open"
              and len(dd_runs0) == 1 and dd_runs0[0]["id"] == crashed_run["id"]
              and dd_ch0["quests"][0]["run_id"] == crashed_run["id"],
              f"{res_dd} {dd_ch0} {[r['id'] for r in dd_runs0]}")
        sdm = qs.create_story(title="DD-M", approval="manual", chapters=[{"goal": "gm"}])
        quest_story.start(sdm["id"])
        adv(sdm["id"])
        dm_q = qs.get_chapter(sdm["id"], 0)["quests"][0]
        dm_run = quest_engine.start_run(dm_q["template_id"], dm_q["bindings"], started_by="story",
                                        story_id=sdm["id"], chapter_index=0)
        quest_story.approve(sdm["id"], 0)
        dm_runs = qs.chapter_runs(sdm["id"], 0)
        check("manual approve adopts existing run",
              len(dm_runs) == 1 and dm_runs[0]["id"] == dm_run["id"]
              and qs.get_chapter(sdm["id"], 0)["quests"][0]["run_id"] == dm_run["id"])
        quest_story.stop(sdm["id"])
        quest_engine.cancel_run(crashed_run["id"])
        adv(sdd["id"])
        check("DD moved to chapter 1 (chapter 0 ended)",
              qs.get_story(sdd["id"])["current_chapter"] == 1
              and qs.get_chapter(sdd["id"], 0)["state"] == "ended"
              and qs.get_chapter(sdd["id"], 1)["state"] == "open")
        ch1_run_id = qs.get_chapter(sdd["id"], 1)["quests"][0]["run_id"]
        orphan_run = quest_engine.start_run(dd_tpl["id"], dd_bnd, started_by="story",
                                            story_id=sdd["id"], chapter_index=0)
        quest_story.tick()
        check("tick cancels orphan open run of ended chapter",
              quests.get_run(orphan_run["id"])["state"] == "cancelled",
              quests.get_run(orphan_run["id"])["state"])
        check("tick keeps active current chapter run open",
              quests.get_run(ch1_run_id)["state"] == "open")
        quest_story.stop(sdd["id"])

    print("(r) wiring")
    fld = SECTIONS["quests"]["fields"].get("max_running_stories") or {}
    check("config field", fld.get("default") == 1 and config_scope.scope_of("quests.max_running_stories") == "world")
    check("periodic sub-task", any(t[1:] == (60, "quest_stories") and t[0].__name__ == "_sub_quest_stories"
                                   for t in periodic_jobs._SUB_TASKS))
    check("llm task", "quest_story_summary" in llm_tasks.TASK_TYPES
          and "quest_story_summary" in llm_tasks.TASK_REQUIREMENTS
          and llm_router.fallback_parent("quest_story_summary") == "chat_stream")
    sys_p, usr_p = render_task("quest_story_summary", title="T", premise="P", direction="D", chapter=1, goal="G",
                               outcomes="Quest X - done")
    check("summary template renders", "Quest X - done" in usr_p and "Chapter 1 goal: G" in usr_p)

    print("(s) real generate() in story mode")
    from app.core import quest_authoring

    def fence(obj):
        return "```json:quest\n" + json.dumps(obj) + "\n```"

    tpl = {"title": "Errand", "giver_role": "giver",
           "roles": [{"key": "giver", "kind": "character", "description": "g"},
                     {"key": "place", "kind": "location", "description": "p"}],
           "steps": [{"id": "s1", "text": "Walk to {place}",
                      "condition": {"type": "at_place", "params": {"place": "place"}}}]}
    unbound = fence({"template": tpl, "bindings": {"giver": {"name": "Cora"}}})
    bound = fence({"template": tpl, "bindings": {"giver": {"name": "Cora"}, "place": {"location_id": "market"}}})

    def scripted(answers):
        q = list(answers)
        return lambda *a, **k: SimpleNamespace(content=q.pop(0))

    with patch.object(llm_router, "llm_call", side_effect=scripted(["draft", unbound, unbound])):
        r = quest_authoring.generate("b", mode="story", story="Story block", anchor="Bram")
    check("unbound -> not ok", r["ok"] is False and any(i["code"] == "unbound" for i in r["issues"]), str(r["issues"]))
    with patch.object(llm_router, "llm_call", side_effect=scripted(["draft", bound])):
        r = quest_authoring.generate("b", mode="story", story="Story block", anchor="Bram")
    check("bound -> ok, giver not forced to the anchor", r["ok"] is True
          and r["bindings"].get("giver") == {"name": "Cora"}, str(r))
    hidden = fence({"template": {**tpl, "start_condition": {"type": "at_place", "params": {"place": "place"}}},
                    "bindings": {"giver": {"name": "Cora"}, "place": {"location_id": "market"}}})
    with patch.object(llm_router, "llm_call", side_effect=scripted(["draft", hidden, hidden])):
        r = quest_authoring.generate("b", mode="story", story="Story block", anchor="Bram")
    check("start_condition refused in story mode", r["ok"] is False
          and any(i["code"] == "not_allowed_story" for i in r["issues"]), str(r["issues"]))

    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} of {CHECKS} checks: {FAILURES}")
        return 1
    print(f"PASS ({CHECKS} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
