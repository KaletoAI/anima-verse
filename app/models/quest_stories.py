"""Story storage (quest stage 4): the admin's frame and the chapters a running story reached.

Storage only: no engine logic, no LLM. Tables are declared in world_db_schema
(quest_stories, quest_story_chapters).

A STORY is the frame the admin writes: title, premise, direction ("where the
story wants to go"), an optional cast (character names the chapters should
use), a FIXED list of chapter goals (each with how many quests the chapter
holds, 1-3) and the approval mode ("auto" = chapters open by themselves,
"manual" = the admin approves each generated chapter). Its editable fields
carry an integer revision (update_story compares base_revision inside the
transaction, like quest templates).

A CHAPTER row exists for every chapter the running story reached. Its quests
list holds one entry per generated quest:
{template_id, title, bindings, ok, issues, run_id}.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from app.core.db import get_connection, transaction
from app.core.keyed_lock import keyed_lock
from app.core.timeutils import game_time, utc_now_iso

STORY_STATES = ("draft", "running", "halted", "finished", "stopped")
STORY_ACTIVE_STATES = ("running", "halted")
APPROVAL_MODES = ("auto", "manual")
CHAPTER_STATES = ("pending", "awaiting", "open", "ended", "failed", "halted")
#: The fields create_story / update_story accept.
STORY_CONTENT_KEYS = ("title", "premise", "direction", "cast_names", "chapters", "approval")
#: Bounds of the frame.
MAX_CHAPTERS = 12
MIN_CHAPTER_QUESTS = 1
MAX_CHAPTER_QUESTS = 3
MAX_TEXT_CHARS = 4000
MAX_GOAL_CHARS = 1000
MAX_CAST = 12

_STORY_JSON = {"cast_names": list, "chapters": list, "issues": list}
_CHAPTER_JSON = {"quests": list, "issues": list}


class StaleRevision(Exception):
    """The story changed since the caller loaded it."""

    def __init__(self, current: int):
        super().__init__(f"stale revision (current {current})")
        self.current = current


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _decode(row, fields: Dict[str, type]) -> Dict[str, Any]:
    d = dict(row)
    for key, kind in fields.items():
        raw = d.get(key)
        try:
            val = json.loads(raw) if isinstance(raw, str) and raw else kind()
        except (TypeError, ValueError):
            val = kind()
        d[key] = val if isinstance(val, kind) else kind()
    return d


def check_frame(fields: Dict[str, Any]) -> Optional[str]:
    """The first problem of the given frame fields, or None. Only the keys present are checked."""
    for key in ("title", "premise", "direction"):
        if key in fields:
            val = fields[key]
            if not isinstance(val, str):
                return f"{key} must be text"
            if len(val) > MAX_TEXT_CHARS:
                return f"{key} must be at most {MAX_TEXT_CHARS} characters"
    if "approval" in fields and fields["approval"] not in APPROVAL_MODES:
        return "approval is auto or manual"
    if "cast_names" in fields:
        cast = fields["cast_names"]
        if not isinstance(cast, list) or not all(isinstance(n, str) and n.strip() for n in cast):
            return "cast_names must be a list of character names"
        if len(cast) > MAX_CAST:
            return f"at most {MAX_CAST} cast members"
    if "chapters" in fields:
        chapters = fields["chapters"]
        if not isinstance(chapters, list):
            return "chapters must be a list"
        if len(chapters) > MAX_CHAPTERS:
            return f"at most {MAX_CHAPTERS} chapters"
        for i, ch in enumerate(chapters):
            if not isinstance(ch, dict):
                return f"chapter {i + 1} must be an object"
            unknown = set(ch) - {"goal", "quests"}
            if unknown:
                return f"chapter {i + 1}: unknown field {sorted(unknown)[0]}"
            goal = ch.get("goal")
            if not isinstance(goal, str) or not goal.strip():
                return f"chapter {i + 1} needs a goal"
            if len(goal) > MAX_GOAL_CHARS:
                return f"chapter {i + 1}: the goal must be at most {MAX_GOAL_CHARS} characters"
            n = ch.get("quests", 1)
            if isinstance(n, bool) or not isinstance(n, int) or not MIN_CHAPTER_QUESTS <= n <= MAX_CHAPTER_QUESTS:
                return f"chapter {i + 1}: quests must be {MIN_CHAPTER_QUESTS}..{MAX_CHAPTER_QUESTS}"
    return None


def _normal_chapters(chapters: Any) -> List[Dict[str, Any]]:
    out = []
    for ch in chapters if isinstance(chapters, list) else []:
        if isinstance(ch, dict):
            out.append({"goal": str(ch.get("goal") or "").strip(), "quests": int(ch.get("quests", 1) or 1)})
    return out


# ── Stories ───────────────────────────────────────────────────────────────

def create_story(*, title: str, premise: str = "", direction: str = "",
                 cast_names: list | None = None, chapters: list | None = None,
                 approval: str = "auto") -> dict:
    """Insert a draft story at revision 1. Raises ValueError for a malformed frame."""
    fields = {"title": title or "", "premise": premise or "", "direction": direction or "",
              "cast_names": cast_names if cast_names is not None else [],
              "chapters": chapters if chapters is not None else [], "approval": approval}
    problem = check_frame(fields)
    if problem:
        raise ValueError(problem)
    story_id = "qs_" + uuid.uuid4().hex[:12]
    now = utc_now_iso()
    with keyed_lock("quest_story", story_id), transaction() as conn:
        conn.execute(
            "INSERT INTO quest_stories (id, title, premise, direction, cast_names, chapters, approval, "
            "state, current_chapter, issues, revision, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,'draft',0,'[]',1,?,?)",
            (story_id, fields["title"], fields["premise"], fields["direction"],
             _dump([n.strip() for n in fields["cast_names"]]), _dump(_normal_chapters(fields["chapters"])),
             approval, now, now))
    return get_story(story_id)


def get_story(story_id: str) -> dict | None:
    row = get_connection().execute("SELECT * FROM quest_stories WHERE id=?", (story_id,)).fetchone()
    return _decode(row, _STORY_JSON) if row is not None else None


def list_stories(*, states: tuple[str, ...] = ()) -> list[dict]:
    """Stories, newest first, optionally only those in states."""
    sql, params = "SELECT * FROM quest_stories", []
    if states:
        sql += " WHERE state IN (%s)" % ",".join("?" * len(states))
        params.extend(states)
    sql += " ORDER BY created_at DESC, rowid DESC"
    return [_decode(r, _STORY_JSON) for r in get_connection().execute(sql, params).fetchall()]


def count_stories(states: tuple[str, ...]) -> int:
    sql = "SELECT COUNT(*) FROM quest_stories WHERE state IN (%s)" % ",".join("?" * len(states))
    return int(get_connection().execute(sql, states).fetchone()[0])


def update_story(story_id: str, changes: dict, *, base_revision: int) -> dict:
    """Apply frame changes against base_revision.

    Raises KeyError (unknown story), StaleRevision, ValueError (a malformed frame,
    an unknown key, or a change to a chapter the story already reached: the
    chapters at index <= current_chapter of a story that left draft are fixed).
    """
    unknown = sorted(set(changes) - set(STORY_CONTENT_KEYS))
    if unknown:
        raise ValueError(f"not editable on a story: {', '.join(unknown)}")
    problem = check_frame(changes)
    if problem:
        raise ValueError(problem)
    with keyed_lock("quest_story", story_id), transaction() as conn:
        row = conn.execute("SELECT * FROM quest_stories WHERE id=?", (story_id,)).fetchone()
        if row is None:
            raise KeyError(story_id)
        cur = _decode(row, _STORY_JSON)
        if int(cur["revision"]) != int(base_revision):
            raise StaleRevision(int(cur["revision"]))
        if "chapters" in changes and cur["state"] != "draft":
            new = _normal_chapters(changes["chapters"])
            old = cur["chapters"]
            reached = int(cur["current_chapter"]) + 1
            if len(new) < reached or new[:reached] != old[:reached]:
                raise ValueError("the chapters the story already reached cannot change")
        cols, params = [], []
        for key in STORY_CONTENT_KEYS:
            if key not in changes:
                continue
            val = changes[key]
            if key == "chapters":
                val = _dump(_normal_chapters(val))
            elif key == "cast_names":
                val = _dump([n.strip() for n in val])
            cols.append(f"{key}=?")
            params.append(val)
        cols += ["revision=revision+1", "updated_at=?"]
        params.append(utc_now_iso())
        conn.execute("UPDATE quest_stories SET " + ", ".join(cols) + " WHERE id=?", (*params, story_id))
    return get_story(story_id)


def set_story_state(story_id: str, state: str, *, from_states: tuple[str, ...] = (),
                    issues: list | None = None, current_chapter: int | None = None) -> bool:
    """Move a story to state (optionally only from from_states); False when refused."""
    if state not in STORY_STATES:
        raise ValueError(f"unknown story state {state!r}")
    with keyed_lock("quest_story", story_id), transaction() as conn:
        row = conn.execute("SELECT state FROM quest_stories WHERE id=?", (story_id,)).fetchone()
        if row is None or (from_states and row[0] not in from_states):
            return False
        cols, params = ["state=?", "updated_at=?"], [state, utc_now_iso()]
        if issues is not None:
            cols.append("issues=?")
            params.append(_dump(list(issues)))
        if current_chapter is not None:
            cols.append("current_chapter=?")
            params.append(int(current_chapter))
        cur = conn.execute("UPDATE quest_stories SET " + ", ".join(cols) + " WHERE id=? AND state=?",
                           (*params, story_id, row[0]))
        return cur.rowcount > 0


def delete_story(story_id: str) -> bool:
    """Delete a story and its chapter rows (the caller refuses a story with open runs)."""
    with keyed_lock("quest_story", story_id), transaction() as conn:
        conn.execute("DELETE FROM quest_story_chapters WHERE story_id=?", (story_id,))
        cur = conn.execute("DELETE FROM quest_stories WHERE id=?", (story_id,))
        return cur.rowcount > 0


# ── Chapters ──────────────────────────────────────────────────────────────

def get_chapter(story_id: str, idx: int) -> dict | None:
    row = get_connection().execute(
        "SELECT * FROM quest_story_chapters WHERE story_id=? AND idx=?", (story_id, int(idx))).fetchone()
    return _decode(row, _CHAPTER_JSON) if row is not None else None


def list_chapters(story_id: str) -> list[dict]:
    rows = get_connection().execute(
        "SELECT * FROM quest_story_chapters WHERE story_id=? ORDER BY idx", (story_id,)).fetchall()
    return [_decode(r, _CHAPTER_JSON) for r in rows]


def ensure_chapter(story_id: str, idx: int, goal: str) -> dict:
    """The chapter row idx; inserted as pending when it does not exist yet."""
    now = utc_now_iso()
    with keyed_lock("quest_story", story_id), transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO quest_story_chapters (story_id, idx, goal, state, quests, summary, issues, "
            "created_at, updated_at) VALUES (?,?,?,'pending','[]','','[]',?,?)",
            (story_id, int(idx), goal or "", now, now))
    return get_chapter(story_id, idx)


def update_chapter(story_id: str, idx: int, *, from_states: tuple[str, ...] = (), **fields: Any) -> bool:
    """Write chapter fields (state, quests, summary, issues); False when the row is missing or its state is
    outside from_states. Entering 'open' stamps opened_game_ts, entering 'ended'/'halted' ended_game_ts."""
    allowed = {"state", "quests", "summary", "issues"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"not settable on a chapter: {sorted(unknown)}")
    if "state" in fields and fields["state"] not in CHAPTER_STATES:
        raise ValueError(f"unknown chapter state {fields['state']!r}")
    with keyed_lock("quest_story", story_id), transaction() as conn:
        row = conn.execute("SELECT state FROM quest_story_chapters WHERE story_id=? AND idx=?",
                           (story_id, int(idx))).fetchone()
        if row is None or (from_states and row[0] not in from_states):
            return False
        cols, params = ["updated_at=?"], [utc_now_iso()]
        for key, val in fields.items():
            cols.append(f"{key}=?")
            params.append(_dump(val) if key in _CHAPTER_JSON else str(val or ""))
        state = fields.get("state")
        if state == "open":
            cols.append("opened_game_ts=?")
            params.append(game_time().canonical())
        elif state in ("ended", "halted"):
            cols.append("ended_game_ts=?")
            params.append(game_time().canonical())
        cur = conn.execute(
            "UPDATE quest_story_chapters SET " + ", ".join(cols) + " WHERE story_id=? AND idx=? AND state=?",
            (*params, story_id, int(idx), row[0]))
        return cur.rowcount > 0


def chapter_runs(story_id: str, idx: int) -> list[dict]:
    """The runs of one chapter, oldest first."""
    from app.models.quests import _run_dict
    rows = get_connection().execute(
        "SELECT * FROM quest_runs WHERE story_id=? AND chapter_index=? ORDER BY created_at, rowid",
        (story_id, int(idx))).fetchall()
    return [_run_dict(r) for r in rows]
