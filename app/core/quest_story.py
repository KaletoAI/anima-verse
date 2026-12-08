"""Stories told chapter by chapter (quest stage 4).

A story is the admin's FRAME (app/models/quest_stories.py): premise, direction,
cast and a fixed list of chapter goals. Its chapters are written during play:

  1. start(story_id) moves a draft story to running (under the world cap
     quests.max_running_stories) and queues the story job.
  2. The task-queue job (quest_story, one per story, deduplicated) runs advance():
     - a PENDING chapter is generated: for each of its 1-3 quests the authoring
       pipeline runs in mode "story" (quest_authoring.generate) with the frame,
       the summaries of the earlier chapters, their open threads and the chapter
       goal - never the full history. Each result is stored as an unkept
       generated template (origin "story"): ready when it validated cleanly,
       draft with its issues otherwise. With approval "auto" and every quest
       clean the runs start at once (state open); otherwise the chapter AWAITS
       the admin (approve() starts them). Nothing usable at all = FAILED (retry).
     - an OPEN chapter whose runs have all ended gets a summary of what actually
       happened (LLM task quest_story_summary) and ENDS; the next chapter turns
       pending in the same job, or the story is FINISHED after its last goal.
       A chapter whose runs all ended broken HALTS the story instead.
  3. Every run end wakes the job (quest_engine._after_run_ended -> on_run_ended),
     and tick() (periodic, 60 s) is the safety net.

A frozen world generates and summarises nothing (the job and the tick skip);
the admin's approve() still starts runs. No LLM call runs outside the job.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from app.core.log import get_logger

logger = get_logger("quest_story")

TASK_TYPE = "quest_story"
SUMMARY_TASK = "quest_story_summary"
SUMMARY_MAX_TOKENS = 700
_DEFAULT_MAX_RUNNING = 1
#: How many characters of an earlier chapter's summary reach the next chapter's prompt.
MAX_SUMMARY_CHARS = 1500


class StoryRefused(Exception):
    """A story action that is not possible now; code is machine-readable."""

    def __init__(self, code: str, message: str, issues: list | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.issues = list(issues or [])


def _issue(path: str, code: str, message: str) -> Dict[str, str]:
    return {"path": path, "code": code, "message": message}


def max_running() -> int:
    """How many stories may run (or stand halted) at once; 0 = none."""
    from app.core import config
    val = config.get("quests.max_running_stories", None)
    if val is None or isinstance(val, bool):
        return _DEFAULT_MAX_RUNNING
    try:
        num = int(val)
    except (TypeError, ValueError, OverflowError):
        return _DEFAULT_MAX_RUNNING
    return num if num >= 0 else _DEFAULT_MAX_RUNNING


def _frozen() -> bool:
    try:
        from app.models.world import is_world_frozen
        return bool(is_world_frozen())
    except Exception:  # noqa: BLE001 - an unreadable flag never stalls the admin
        return False


def _changed() -> None:
    """Refresh the engine's live count and push the quest books (a chapter opened runs)."""
    try:
        from app.core import quest_engine
        quest_engine._refresh_live()
        quest_engine._quests_changed()
    except Exception as e:  # noqa: BLE001
        logger.warning("quest story: push failed: %s", e)


# ── Job plumbing ──────────────────────────────────────────────────────────

def submit(story_id: str) -> str:
    """Queue the story job for story_id (one pending job per story)."""
    from app.core.task_queue import get_task_queue
    return get_task_queue().submit(
        TASK_TYPE, {"story_id": story_id}, queue_name="background", priority=30,
        agent_name=f"story:{story_id}", deduplicate=True, max_retries=0)


def _handle(payload: Dict[str, Any]) -> Dict[str, Any]:
    story_id = str((payload or {}).get("story_id") or "")
    if not story_id:
        return {"status": "skipped"}
    return advance(story_id)


def register() -> None:
    """Register the quest_story task-queue handler."""
    from app.core.task_queue import get_task_queue
    get_task_queue().register_handler(TASK_TYPE, _handle)


def on_run_ended(run_id: str) -> None:
    """A run ended: when it belongs to a story chapter, queue that story's job."""
    from app.models.quests import get_run
    run = get_run(run_id) or {}
    story_id = str(run.get("story_id") or "")
    if story_id:
        submit(story_id)


def tick() -> Dict[str, Any]:
    """Safety net (periodic): queue the job of every running story that has work. Never raises."""
    try:
        if _frozen():
            return {"skipped": "frozen"}
        from app.models import quest_stories as qs
        queued = []
        for story in qs.list_stories(states=("running",)):
            ch = qs.get_chapter(story["id"], int(story["current_chapter"]))
            if ch is None or ch["state"] == "pending" or (
                    ch["state"] == "open" and _all_ended(qs.chapter_runs(story["id"], ch["idx"]))):
                submit(story["id"])
                queued.append(story["id"])
        return {"queued": queued}
    except Exception as e:  # noqa: BLE001
        logger.debug("quest story tick failed: %s", e)
        return {"skipped": "error"}


def _all_ended(runs: List[dict]) -> bool:
    from app.models.quests import RUN_ENDED_STATES
    return bool(runs) and all(r.get("state") in RUN_ENDED_STATES for r in runs)


# ── Admin actions ─────────────────────────────────────────────────────────

def start(story_id: str) -> dict:
    """Start a draft story (chapter 1 is generated by the job). Raises StoryRefused."""
    from app.models import quest_stories as qs
    story = qs.get_story(story_id)
    if story is None:
        raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
    if story["state"] != "draft":
        raise StoryRefused("bad_state", "Only a draft story can be started")
    if not story["chapters"]:
        raise StoryRefused("no_chapters", "The story needs at least one chapter goal")
    cap = max_running()
    if qs.count_stories(qs.STORY_ACTIVE_STATES) >= cap:
        raise StoryRefused("cap", f"At most {cap} stories may run at once (quests.max_running_stories)")
    if not qs.set_story_state(story_id, "running", from_states=("draft",), issues=[], current_chapter=0):
        raise StoryRefused("bad_state", "The story changed meanwhile")
    qs.ensure_chapter(story_id, 0, story["chapters"][0]["goal"])
    submit(story_id)
    return qs.get_story(story_id)


def stop(story_id: str) -> dict:
    """Stop a running or halted story: it writes no more chapters and its open chapter runs are cancelled."""
    from app.core import quest_engine
    from app.models import quest_stories as qs
    from app.models.quests import RUN_OPEN_STATES
    story = qs.get_story(story_id)
    if story is None:
        raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
    if not qs.set_story_state(story_id, "stopped", from_states=qs.STORY_ACTIVE_STATES):
        raise StoryRefused("bad_state", "Only a running or halted story can be stopped")
    for ch in qs.list_chapters(story_id):
        for run in qs.chapter_runs(story_id, ch["idx"]):
            if run.get("state") in RUN_OPEN_STATES:
                quest_engine.cancel_run(run["id"])
    return qs.get_story(story_id)


def retry(story_id: str) -> dict:
    """Write the current chapter again: a failed chapter, or the chapter of a halted story."""
    from app.models import quest_stories as qs
    story = qs.get_story(story_id)
    if story is None:
        raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
    idx = int(story["current_chapter"])
    ch = qs.get_chapter(story_id, idx)
    if story["state"] == "halted":
        if not qs.update_chapter(story_id, idx, from_states=("halted",), state="pending", quests=[], issues=[]):
            raise StoryRefused("bad_state", "The chapter changed meanwhile")
        qs.set_story_state(story_id, "running", from_states=("halted",), issues=[])
    elif story["state"] == "running" and ch is not None and ch["state"] == "failed":
        if not qs.update_chapter(story_id, idx, from_states=("failed",), state="pending", quests=[], issues=[]):
            raise StoryRefused("bad_state", "The chapter changed meanwhile")
    else:
        raise StoryRefused("bad_state", "Only a failed chapter or a halted story can be retried")
    submit(story_id)
    return qs.get_story(story_id)


def approve(story_id: str, idx: int, bindings: Optional[Dict[str, dict]] = None) -> dict:
    """Open an awaiting chapter: start a run of each of its quests.

    bindings maps a template id to the bindings to use instead of the proposed ones.
    Every quest is checked first (the template still exists and is ready, its bindings
    are complete); any problem refuses the whole chapter with the issues and starts
    nothing. Raises StoryRefused.
    """
    from app.core import quest_engine
    from app.models import quest_stories as qs, quests
    story = qs.get_story(story_id)
    if story is None:
        raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
    if story["state"] != "running" or int(story["current_chapter"]) != int(idx):
        raise StoryRefused("bad_state", "Only the current chapter of a running story can be approved")
    ch = qs.get_chapter(story_id, idx)
    if ch is None or ch["state"] != "awaiting":
        raise StoryRefused("bad_state", "Only an awaiting chapter can be approved")
    overrides = bindings if isinstance(bindings, dict) else {}
    plan, issues = [], []
    for k, q in enumerate(ch["quests"]):
        tid = str(q.get("template_id") or "")
        tpl = quests.get_template(tid) if tid else None
        if tpl is None:
            issues.append(_issue(f"quests.{k}", "unknown_template", f"Quest {k + 1}: the template is gone"))
            continue
        if tpl.get("state") != "ready":
            issues.append(_issue(f"quests.{k}", "not_ready", f"Quest {k + 1} ({tpl.get('title')}): not ready"))
            continue
        bnd = overrides.get(tid) if isinstance(overrides.get(tid), dict) else (q.get("bindings") or {})
        found = quest_engine.validate_template(tpl) + quest_engine.check_bindings(tpl, bnd)
        issues.extend({**i, "path": f"quests.{k}.{i.get('path') or ''}".rstrip(".")} for i in found)
        plan.append((k, tid, bnd))
    if issues:
        raise StoryRefused("invalid", "The chapter cannot open yet", issues)
    _open_chapter(story_id, idx, plan, from_states=("awaiting",))
    return qs.get_story(story_id)


def _open_chapter(story_id: str, idx: int, plan: List[tuple], *, from_states: tuple) -> List[Dict[str, str]]:
    """Start the planned (k, template_id, bindings) runs and mark the chapter open. Returns start issues."""
    from app.core import quest_engine
    from app.models import quest_stories as qs
    ch = qs.get_chapter(story_id, idx) or {"quests": []}
    entries = [dict(q) for q in ch["quests"]]
    issues: List[Dict[str, str]] = []
    started = 0
    for k, tid, bnd in plan:
        try:
            run = quest_engine.start_run(tid, bnd, started_by="story", story_id=story_id, chapter_index=idx)
        except quest_engine.QuestRefused as e:
            issues.extend({**i, "path": f"quests.{k}.{i.get('path') or ''}".rstrip(".")} for i in e.issues)
            continue
        started += 1
        if 0 <= k < len(entries):
            entries[k]["run_id"] = run["id"]
            entries[k]["bindings"] = bnd
    if started == 0:
        qs.update_chapter(story_id, idx, from_states=from_states, state="awaiting", quests=entries,
                          issues=issues or [_issue("", "no_run", "No quest of the chapter could start")])
        return issues
    qs.update_chapter(story_id, idx, from_states=from_states, state="open", quests=entries, issues=issues)
    _changed()
    return issues


# ── The job ───────────────────────────────────────────────────────────────

def _run_title(run: dict) -> str:
    from app.core.quest_engine import render_text
    snap = run.get("template_snapshot") or {}
    return render_text(str(snap.get("title") or ""), run).strip() or str(snap.get("id") or run.get("id"))


def outcome_lines(runs: List[dict]) -> List[str]:
    """What happened in a chapter, one block per run: outcome, the steps done (by whom), where it stopped."""
    from app.core.quest_engine import render_text
    out: List[str] = []
    for run in runs:
        snap = run.get("template_snapshot") or {}
        steps = snap.get("steps") if isinstance(snap.get("steps"), list) else []
        out.append(f'Quest "{_run_title(run)}" - {run.get("state")}')
        for entry in run.get("step_log") or []:
            if not isinstance(entry, dict):
                continue
            i = entry.get("step")
            text = ""
            if isinstance(i, int) and 0 <= i < len(steps) and isinstance(steps[i], dict):
                text = render_text(str(steps[i].get("text") or ""), run)
            out.append(f"  done: {text or f'step {i}'} (by {entry.get('avatar') or '?'})")
        cur = int(run.get("current_step") or 0)
        if run.get("state") != "done" and 0 <= cur < len(steps) and isinstance(steps[cur], dict):
            out.append(f"  stopped at: {render_text(str(steps[cur].get('text') or ''), run)}")
        for iss in run.get("issues") or []:
            if isinstance(iss, dict) and iss.get("message"):
                out.append(f"  problem: {iss['message']}")
    return out


def story_context(story: dict, idx: int, *, written: List[str] = ()) -> str:
    """The story block a chapter's quests are written from: frame, earlier summaries, open threads, the goal."""
    from app.models import quest_stories as qs
    lines = [f"Title: {story['title']}"]
    if story.get("premise"):
        lines.append(f"Premise: {story['premise']}")
    if story.get("direction"):
        lines.append(f"Where the story wants to go: {story['direction']}")
    if story.get("cast_names"):
        lines.append("Cast: " + ", ".join(story["cast_names"]))
    lines.append("Chapter goals:")
    for i, ch in enumerate(story["chapters"]):
        mark = "done" if i < idx else ("THIS CHAPTER" if i == idx else "later")
        lines.append(f"  {i + 1}. {ch['goal']} ({mark})")
    earlier = [c for c in qs.list_chapters(story["id"]) if c["idx"] < idx and c["state"] == "ended"]
    if earlier:
        lines.append("What happened so far:")
        for c in earlier:
            lines.append(f"  Chapter {c['idx'] + 1}: {(c['summary'] or '').strip()[:MAX_SUMMARY_CHARS]}")
        last = earlier[-1]
        threads = [ln for ln in outcome_lines(qs.chapter_runs(story["id"], last["idx"]))
                   if ln.startswith("  stopped at:")]
        if threads:
            lines.append("Still open from the last chapter:")
            lines.extend(threads)
    lines.append(f"This chapter ({idx + 1}): {story['chapters'][idx]['goal']}")
    if written:
        lines.append("Quests already written for this chapter (write a different one): " + "; ".join(written))
    return "\n".join(lines)


def _anchor(story: dict) -> Optional[str]:
    from app.models.character import list_available_characters
    roster = set(list_available_characters() or [])
    for name in story.get("cast_names") or []:
        if name in roster:
            return name
    return None


def llm_summary(story: dict, chapter: dict, runs: List[dict]) -> str:
    """The LLM summary of what actually happened in a chapter. Raises RuntimeError."""
    from app.core import llm_router
    from app.core.prompt_templates import render_task
    system, user = render_task(
        SUMMARY_TASK,
        title=story["title"], premise=story.get("premise") or "", direction=story.get("direction") or "",
        chapter=int(chapter["idx"]) + 1, goal=chapter["goal"], outcomes="\n".join(outcome_lines(runs)))
    resp = llm_router.llm_call(SUMMARY_TASK, system, user, agent_name=f"story:{story['id']}",
                               label="story chapter summary", max_tokens=SUMMARY_MAX_TOKENS)
    text = str(getattr(resp, "content", "") or "").strip()
    if not text:
        raise RuntimeError("the summary model returned an empty answer")
    return text


def _generate_chapter(story: dict, idx: int, generate_fn: Callable[..., Dict[str, Any]]) -> str:
    """Write the quests of a pending chapter; returns the chapter's new state."""
    import json
    from app.core import quest_engine
    from app.models import quest_stories as qs, quests
    goal = story["chapters"][idx]
    count = int(goal.get("quests", 1) or 1)
    anchor = _anchor(story)
    entries: List[Dict[str, Any]] = []
    issues: List[Dict[str, str]] = []
    titles: List[str] = []
    for k in range(count):
        brief = (f"Quest {k + 1} of {count} for chapter {idx + 1} of the story \"{story['title']}\": "
                 f"{goal['goal']}")
        try:
            res = generate_fn(brief, mode="story", story=story_context(story, idx, written=titles),
                              anchor=anchor)
        except Exception as e:  # noqa: BLE001 - one failed quest never stops the chapter
            issues.append(_issue(f"quests.{k}", "llm_failed", str(e)[:300]))
            continue
        tpl = res.get("template")
        q_issues = [i for i in (res.get("issues") or []) if isinstance(i, dict)]
        if not (isinstance(tpl, dict) and quest_engine.check_template_fields(tpl) is None
                and isinstance(tpl.get("title"), str) and tpl["title"].strip()
                and len(json.dumps(tpl, ensure_ascii=False).encode("utf-8")) <= quest_engine.MAX_TEMPLATE_BYTES):
            issues.extend({**i, "path": f"quests.{k}.{i.get('path') or ''}".rstrip(".")} for i in q_issues)
            if not q_issues:
                issues.append(_issue(f"quests.{k}", "no_template", "No usable quest came back"))
            continue
        ok = bool(res.get("ok"))
        content = {key: tpl[key] for key in quests.TEMPLATE_CONTENT_KEYS if key in tpl}
        try:
            saved = quests.create_template(**content, origin="story", state="ready" if ok else "draft",
                                           kept=False)
        except Exception as e:  # noqa: BLE001
            issues.append(_issue(f"quests.{k}", "store_failed", str(e)[:300]))
            continue
        titles.append(saved["title"])
        entries.append({"template_id": saved["id"], "title": saved["title"],
                        "bindings": dict(res.get("bindings") or {}), "ok": ok, "issues": q_issues,
                        "run_id": ""})
    if not entries:
        qs.update_chapter(story["id"], idx, from_states=("pending",), state="failed", quests=[],
                          issues=issues or [_issue("", "no_template", "No quest could be written")])
        return "failed"
    if not qs.update_chapter(story["id"], idx, from_states=("pending",), state="awaiting", quests=entries,
                             issues=issues):
        return "lost"
    if story.get("approval") == "auto" and not issues and all(e["ok"] for e in entries):
        plan = [(k, e["template_id"], e["bindings"]) for k, e in enumerate(entries)]
        _open_chapter(story["id"], idx, plan, from_states=("awaiting",))
        ch = qs.get_chapter(story["id"], idx)
        return ch["state"] if ch else "lost"
    return "awaiting"


def advance(story_id: str, *, generate_fn: Optional[Callable[..., Dict[str, Any]]] = None,
            summarize_fn: Optional[Callable[[dict, dict, List[dict]], str]] = None) -> Dict[str, Any]:
    """Move a running story as far as it can go now (the job's body; the smokes call it directly)."""
    from app.core import quest_authoring
    from app.models import quest_stories as qs
    generate_fn = generate_fn or quest_authoring.generate
    summarize_fn = summarize_fn or llm_summary
    steps: List[str] = []
    for _ in range(qs.MAX_CHAPTERS * 2 + 2):
        story = qs.get_story(story_id)
        if story is None or story["state"] != "running":
            return {"status": "idle", "steps": steps}
        if _frozen():
            return {"status": "frozen", "steps": steps}
        idx = int(story["current_chapter"])
        if not 0 <= idx < len(story["chapters"]):
            qs.set_story_state(story_id, "finished", from_states=("running",))
            return {"status": "finished", "steps": steps}
        ch = qs.ensure_chapter(story_id, idx, story["chapters"][idx]["goal"])
        if ch["state"] == "pending":
            state = _generate_chapter(story, idx, generate_fn)
            steps.append(f"chapter {idx + 1}: {state}")
            if state != "open":
                return {"status": state, "steps": steps}
            continue
        if ch["state"] != "open":
            return {"status": ch["state"], "steps": steps}
        runs = qs.chapter_runs(story_id, idx)
        if not _all_ended(runs):
            return {"status": "waiting", "steps": steps}
        if all(r.get("state") == "broken" for r in runs):
            qs.update_chapter(story_id, idx, from_states=("open",), state="halted",
                              issues=[_issue("", "all_broken", "Every quest of the chapter broke")])
            qs.set_story_state(story_id, "halted", from_states=("running",),
                               issues=[_issue("", "all_broken", f"Chapter {idx + 1}: every quest broke")])
            steps.append(f"chapter {idx + 1}: halted")
            return {"status": "halted", "steps": steps}
        try:
            summary = summarize_fn(story, ch, runs)
        except Exception as e:  # noqa: BLE001 - the next run end or tick tries again
            qs.set_story_state(story_id, "running", from_states=("running",),
                               issues=[_issue("", "summary_failed", f"Chapter {idx + 1}: {str(e)[:200]}")])
            return {"status": "summary_failed", "steps": steps}
        if not qs.update_chapter(story_id, idx, from_states=("open",), state="ended", summary=summary):
            return {"status": "lost", "steps": steps}
        steps.append(f"chapter {idx + 1}: ended")
        if idx + 1 >= len(story["chapters"]):
            qs.set_story_state(story_id, "finished", from_states=("running",), issues=[])
            return {"status": "finished", "steps": steps}
        qs.set_story_state(story_id, "running", from_states=("running",), issues=[], current_chapter=idx + 1)
        qs.ensure_chapter(story_id, idx + 1, story["chapters"][idx + 1]["goal"])
    return {"status": "loop_limit", "steps": steps}
