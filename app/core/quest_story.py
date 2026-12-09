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
       A chapter whose runs all ended broken HALTS the story instead. A summary that
       fails MAX_SUMMARY_ATTEMPTS times is replaced by the plain outcome lines.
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
#: After this many failed summary calls the chapter ends with its plain outcome lines as summary.
MAX_SUMMARY_ATTEMPTS = 3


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


def _can_auto_open(story: dict, chapter: dict) -> bool:
    return (story.get("approval") == "auto"
            and not chapter.get("issues")
            and all(q.get("ok", True) for q in (chapter.get("quests") or [])))


def tick() -> Dict[str, Any]:
    """Safety net (periodic): cancel orphaned chapter runs and queue every running story that has work. Never raises."""
    try:
        if _frozen():
            return {"skipped": "frozen"}
        from app.core import quest_engine
        from app.core.keyed_lock import keyed_lock
        from app.models import quest_stories as qs, quests
        open_by_story: Dict[str, List[dict]] = {}
        for run in quests.list_runs(states=quests.RUN_OPEN_STATES):
            sid = str(run.get("story_id") or "")
            if sid:
                open_by_story.setdefault(sid, []).append(run)
        for sid, runs in open_by_story.items():
            with keyed_lock("quest_story", sid):
                story = qs.get_story(sid)
                if story is None:
                    continue
                cur_ch = qs.get_chapter(sid, int(story["current_chapter"]))
                cur_named = ({str(q.get("run_id") or "") for q in (cur_ch.get("quests") or [])} - {""}
                             if cur_ch else set())
                for r in runs:
                    fresh = quests.get_run(r["id"])
                    if fresh is None or fresh.get("state") in quests.RUN_ENDED_STATES:
                        continue
                    ch_idx = int(fresh.get("chapter_index", -1))
                    ch = qs.get_chapter(sid, ch_idx)
                    if ch is None or ch["state"] not in ("open", "ended"):
                        continue
                    ch_named = {str(q.get("run_id") or "") for q in (ch.get("quests") or [])} - {""}
                    if fresh["id"] in ch_named or fresh["id"] in cur_named:
                        continue
                    if quest_engine.cancel_run(fresh["id"]):
                        logger.warning(
                            "quest story %s: cancelled orphaned chapter %d run %s (template %s)",
                            sid, ch_idx + 1, fresh["id"], fresh.get("template_id") or "",
                        )
        queued = []
        for story in qs.list_stories(states=("running",)):
            ch = qs.get_chapter(story["id"], int(story["current_chapter"]))
            if (ch is None or ch["state"] in ("pending", "halted")
                    or (ch["state"] == "awaiting" and _can_auto_open(story, ch))
                    or (ch["state"] == "open" and _all_ended(current_runs(story["id"], ch)))):
                submit(story["id"])
                queued.append(story["id"])
        return {"queued": queued}
    except Exception as e:  # noqa: BLE001
        logger.debug("quest story tick failed: %s", e)
        return {"skipped": "error"}


def _all_ended(runs: List[dict]) -> bool:
    from app.models.quests import RUN_ENDED_STATES
    return bool(runs) and all(r.get("state") in RUN_ENDED_STATES for r in runs)


def current_runs(story_id: str, chapter: dict) -> List[dict]:
    """The runs of the chapter's CURRENT quests (a retried chapter keeps the runs of its earlier attempt, which
    no longer count: they neither end the chapter nor reach its summary)."""
    from app.models import quest_stories as qs
    ids = {str(q.get("run_id") or "") for q in chapter.get("quests") or []} - {""}
    return [r for r in qs.chapter_runs(story_id, int(chapter["idx"])) if r["id"] in ids]


def _drop_unrun_templates(entries: List[dict]) -> int:
    """Delete the unkept story templates of these chapter entries that never got a run. Never raises."""
    from app.models import quests
    dropped = 0
    for q in entries or []:
        tid = str(q.get("template_id") or "")
        try:
            tpl = quests.get_template(tid) if tid else None
            if (tpl and tpl.get("origin") == "story" and not tpl.get("kept")
                    and quests.count_runs((), template_id=tid) == 0 and quests.delete_template(tid)):
                dropped += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("quest story: could not drop template %s: %s", tid, e)
    return dropped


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
    from app.core.keyed_lock import keyed_lock
    story = qs.get_story(story_id)
    if story is None:
        raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
    # Under the story lock: a chapter being opened right now finishes first and its runs are cancelled below;
    # after this no chapter can open any more (_open_chapter re-checks the story state under the same lock).
    with keyed_lock("quest_story", story_id):
        if not qs.set_story_state(story_id, "stopped", from_states=qs.STORY_ACTIVE_STATES):
            raise StoryRefused("bad_state", "Only a running or halted story can be stopped")
    for ch in qs.list_chapters(story_id):
        for run in qs.chapter_runs(story_id, ch["idx"]):
            if run.get("state") in RUN_OPEN_STATES:
                quest_engine.cancel_run(run["id"])
        if ch["state"] in ("pending", "awaiting", "failed"):
            _drop_unrun_templates(ch["quests"])
    return qs.get_story(story_id)


def retry(story_id: str) -> dict:
    """Write the current chapter again: a failed or awaiting chapter, or the chapter of a halted story.

    The quests of the dropped attempt that never ran are deleted; runs of an earlier attempt stay in the run list
    but no longer belong to the chapter (see current_runs).
    """
    from app.core.keyed_lock import keyed_lock
    from app.models import quest_stories as qs
    with keyed_lock("quest_story", story_id):
        story = qs.get_story(story_id)
        if story is None:
            raise StoryRefused("not_found", f"Story '{story_id}' does not exist")
        idx = int(story["current_chapter"])
        ch = qs.get_chapter(story_id, idx)
        if ch is None:
            raise StoryRefused("bad_state", "The story has no current chapter")
        if story["state"] == "halted" or (story["state"] == "running" and ch["state"] == "halted"):
            from_states: tuple = ("halted",)
        elif story["state"] == "running" and ch["state"] in ("failed", "awaiting"):
            from_states = (ch["state"],)
        else:
            raise StoryRefused("bad_state", "Only a failed or awaiting chapter or a halted story can be retried")
        if not qs.update_chapter(story_id, idx, from_states=from_states, state="pending", quests=[], issues=[],
                                 summary=""):
            raise StoryRefused("bad_state", "The chapter changed meanwhile")
        if story["state"] == "halted":
            qs.set_story_state(story_id, "running", from_states=("halted",), issues=[])
    _drop_unrun_templates(ch["quests"])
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
        if tpl.get("start_condition"):
            found.append(_issue("start_condition", "not_allowed_story",
                                 "A story quest cannot have a start_condition"))
        issues.extend({**i, "path": f"quests.{k}.{i.get('path') or ''}".rstrip(".")} for i in found)
        plan.append((k, tid, bnd))
    if issues:
        raise StoryRefused("invalid", "The chapter cannot open yet", issues)
    start_issues = _open_chapter(story_id, idx, plan, from_states=("awaiting",))
    if any(i.get("code") == "not_open" for i in start_issues):
        raise StoryRefused("bad_state", "The story or chapter changed meanwhile")
    ch = qs.get_chapter(story_id, idx)
    if ch is None or ch["state"] != "open":
        raise StoryRefused("invalid", "No quest of the chapter could start",
                           start_issues or [_issue("", "not_open", "The chapter did not open")])
    return qs.get_story(story_id)


def _open_chapter(story_id: str, idx: int, plan: List[tuple], *, from_states: tuple) -> List[Dict[str, str]]:
    """Start the planned (k, template_id, bindings) runs and mark the chapter open. Returns start issues.

    Check, starts and the chapter update happen under the story lock, so a second approve, a stop or the job
    cannot start the same chapter twice or open a chapter of a story that is no longer running.
    """
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("quest_story", story_id):
        return _open_chapter_locked(story_id, idx, plan, from_states=from_states)


def _open_chapter_locked(story_id: str, idx: int, plan: List[tuple], *, from_states: tuple) -> List[Dict[str, str]]:
    from app.core import quest_engine
    from app.models import quest_stories as qs
    from app.models.quests import RUN_ENDED_STATES
    story = qs.get_story(story_id)
    ch = qs.get_chapter(story_id, idx)
    if (story is None or story["state"] != "running" or int(story["current_chapter"]) != int(idx)
            or ch is None or ch["state"] not in from_states):
        return [_issue("", "not_open", "The story or chapter changed meanwhile")]
    entries = [dict(q) for q in ch["quests"]]
    existing_runs = [r for r in qs.chapter_runs(story_id, idx)
                     if r.get("state") not in RUN_ENDED_STATES]
    named_ids = {str(e.get("run_id") or "") for e in entries} - {""}
    issues: List[Dict[str, str]] = []
    started = 0
    for k, tid, bnd in plan:
        adopted = next(
            (r for r in existing_runs
             if r.get("template_id") == tid and r["id"] not in named_ids),
            None,
        )
        if adopted is not None:
            run = adopted
            run_bnd = dict(adopted.get("bindings") or {})
        else:
            try:
                run = quest_engine.start_run(tid, bnd, started_by="story", story_id=story_id, chapter_index=idx)
            except quest_engine.QuestRefused as e:
                issues.extend({**i, "path": f"quests.{k}.{i.get('path') or ''}".rstrip(".")} for i in e.issues)
                continue
            run_bnd = bnd
        named_ids.add(run["id"])
        started += 1
        if 0 <= k < len(entries):
            entries[k]["run_id"] = run["id"]
            entries[k]["bindings"] = run_bnd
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
        threads = [ln for ln in outcome_lines(current_runs(story["id"], last))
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
                              anchor=anchor, cast=list(story.get("cast_names") or []))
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
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("quest_story", story["id"]):
        # The LLM calls took a while: a story stopped, deleted or moved on meanwhile keeps nothing of this attempt.
        now = qs.get_story(story["id"])
        if now is None or now["state"] != "running" or int(now["current_chapter"]) != idx:
            _drop_unrun_templates(entries)
            return "lost"
        if not entries:
            qs.update_chapter(story["id"], idx, from_states=("pending",), state="failed", quests=[],
                              issues=issues or [_issue("", "no_template", "No quest could be written")])
            return "failed"
        if not qs.update_chapter(story["id"], idx, from_states=("pending",), state="awaiting", quests=entries,
                                 issues=issues):
            _drop_unrun_templates(entries)
            return "lost"
        if now.get("approval") == "auto" and not issues and all(e["ok"] for e in entries):
            plan = [(k, e["template_id"], e["bindings"]) for k, e in enumerate(entries)]
            _open_chapter(story["id"], idx, plan, from_states=("awaiting",))
        ch = qs.get_chapter(story["id"], idx)
        return ch["state"] if ch else "lost"


def _reopen_awaiting_chapter(story_id: str, idx: int) -> str:
    """Open an awaiting chapter of an auto-approval story from its stored entries."""
    from app.core.keyed_lock import keyed_lock
    from app.models import quest_stories as qs
    with keyed_lock("quest_story", story_id):
        now = qs.get_story(story_id)
        ch = qs.get_chapter(story_id, idx)
        if now is None or now["state"] != "running" or int(now["current_chapter"]) != idx or ch is None:
            return "lost"
        if ch["state"] != "awaiting" or not _can_auto_open(now, ch) or not ch["quests"]:
            return ch["state"]
        plan = [(k, str(e.get("template_id") or ""), dict(e.get("bindings") or {}))
                for k, e in enumerate(ch["quests"])]
        _open_chapter_locked(story_id, idx, plan, from_states=("awaiting",))
        ch = qs.get_chapter(story_id, idx)
        return ch["state"] if ch else "lost"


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
        if ch["state"] == "awaiting" and _can_auto_open(story, ch) and ch["quests"]:
            state = _reopen_awaiting_chapter(story_id, idx)
            steps.append(f"chapter {idx + 1}: {state}")
            if state != "open":
                return {"status": state, "steps": steps}
            continue
        if ch["state"] == "halted":
            # A crash between the chapter's and the story's halt: finish it (retry then works as usual).
            qs.set_story_state(story_id, "halted", from_states=("running",),
                               issues=[_issue("", "all_broken", f"Chapter {idx + 1}: every quest broke")])
            return {"status": "halted", "steps": steps}
        if ch["state"] != "open":
            return {"status": ch["state"], "steps": steps}
        runs = current_runs(story_id, ch)
        if not _all_ended(runs):
            return {"status": "waiting", "steps": steps}
        if all(r.get("state") == "broken" for r in runs):
            qs.update_chapter(story_id, idx, from_states=("open",), state="halted",
                              issues=[_issue("", "all_broken", "Every quest of the chapter broke")])
            qs.set_story_state(story_id, "halted", from_states=("running",),
                               issues=[_issue("", "all_broken", f"Chapter {idx + 1}: every quest broke")])
            steps.append(f"chapter {idx + 1}: halted")
            return {"status": "halted", "steps": steps}
        failures = [i for i in ch["issues"] if isinstance(i, dict) and i.get("code") == "summary_failed"]
        try:
            summary = summarize_fn(story, ch, runs)
        except Exception as e:  # noqa: BLE001 - the next run end or tick tries again, a few times
            if len(failures) + 1 < MAX_SUMMARY_ATTEMPTS:
                msg = f"Chapter {idx + 1}: the summary failed ({str(e)[:200]})"
                qs.update_chapter(story_id, idx, from_states=("open",),
                                  issues=ch["issues"] + [_issue("", "summary_failed", msg)])
                qs.set_story_state(story_id, "running", from_states=("running",),
                                   issues=[_issue("", "summary_failed", msg)])
                return {"status": "summary_failed", "steps": steps}
            # Out of attempts: the plain outcomes stand in for the summary, the story goes on.
            logger.warning("quest story %s: chapter %d summary failed %d times, using the outcomes",
                           story_id, idx + 1, MAX_SUMMARY_ATTEMPTS)
            summary = "\n".join(outcome_lines(runs))
        if not qs.update_chapter(story_id, idx, from_states=("open",), state="ended", summary=summary):
            return {"status": "lost", "steps": steps}
        steps.append(f"chapter {idx + 1}: ended")
        # Re-read the frame: it may have been edited (a goal appended or changed) during the summary call.
        story = qs.get_story(story_id) or story
        if idx + 1 >= len(story["chapters"]):
            qs.set_story_state(story_id, "finished", from_states=("running",), issues=[])
            return {"status": "finished", "steps": steps}
        qs.set_story_state(story_id, "running", from_states=("running",), issues=[], current_chapter=idx + 1)
        qs.ensure_chapter(story_id, idx + 1, story["chapters"][idx + 1]["goal"])
    return {"status": "loop_limit", "steps": steps}
