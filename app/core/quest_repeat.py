"""Repeating quests (quest stage 5): the cooldown restart.

A template's ``repeat`` is {} / {"mode": "manual"} (the admin may start it again any time), {"mode": "once"} (a start is
refused once a run of it ended ``done``, quest_engine.start_run) or {"mode": "cooldown", "cooldown_s": <game seconds>}.

A cooldown template starts again BY ITSELF: tick() (periodic sub-task ``quest_repeats``, 60 s) restarts a ready
template whose newest run ended ``done`` or ``failed`` at least ``cooldown_s`` game seconds ago, with that run's
bindings (``started_by="repeat"``, ``only_if_idle`` - checked again under the template's start lock), while no run of it is open and the automatic-quest budget
(quests.max_open_auto_quests, quest_auto.open_auto_count counts repeat runs) has room. A ``cancelled`` end (the admin
stopped it) and a ``broken`` one (an entity is gone) end the repeat until someone starts it by hand. A frozen world
restarts nothing. Never calls an LLM.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.core.log import get_logger

logger = get_logger("quest_repeat")

#: The end states after which a cooldown template starts again.
RESTART_AFTER = ("done", "failed")
#: (template id, ended run id) pairs whose refused restart was logged already (one log line, not one per tick).
_LOGGED_REFUSALS: set = set()


def _frozen() -> bool:
    try:
        from app.models.world import is_world_frozen
        return bool(is_world_frozen())
    except Exception:  # noqa: BLE001
        return True


def due(template: dict, now_total_s: int) -> Dict[str, Any] | None:
    """The run to repeat when ``template`` is due at game second ``now_total_s``, else None."""
    from app.core import quest_engine
    from app.core.game_time import GameTime
    from app.models import quests
    if template.get("state") != "ready" or quest_engine.repeat_mode(template) != "cooldown":
        return None
    tid = template["id"]
    if quests.count_runs(quests.RUN_OPEN_STATES, template_id=tid) > 0:
        return None
    ended = [r for r in quests.list_runs(template_id=tid, states=quests.RUN_ENDED_STATES) if r.get("ended_game_ts")]
    if not ended:
        return None
    last = max(ended, key=lambda r: (str(r.get("ended_game_ts") or ""), str(r.get("ended_at") or "")))
    if last.get("state") not in RESTART_AFTER:
        return None
    try:
        ended_at = GameTime.parse(str(last["ended_game_ts"]))
    except Exception:  # noqa: BLE001 - an unreadable stamp never restarts anything
        return None
    cooldown = int((template.get("repeat") or {}).get("cooldown_s") or 0)
    if ended_at.total_seconds + cooldown > now_total_s:
        return None
    return last


def tick() -> Dict[str, Any]:
    """Restart every cooldown template that is due, within the automatic-quest budget. Never raises."""
    try:
        if _frozen():
            return {"skipped": "frozen"}
        from app.core import quest_auto, quest_engine
        from app.core.timeutils import game_time
        from app.models import quests
        now = game_time().total_seconds
        started: List[str] = []
        refused: List[str] = []
        for tpl in quests.list_templates(state="ready"):
            if quest_engine.repeat_mode(tpl) != "cooldown":
                continue
            if quest_auto.open_auto_count() >= quest_auto.max_open():
                return {"started": started, "refused": refused, "skipped": "cap"}
            last = due(tpl, now)
            if last is None:
                continue
            try:
                run = quest_engine.start_run(tpl["id"], dict(last.get("bindings") or {}), started_by="repeat",
                                             only_if_idle=True)
                started.append(run["id"])
            except quest_engine.QuestRefused as e:
                if any(i.get("code") == "already_running" for i in e.issues):
                    continue  # someone started it between due() and here: nothing to repeat
                refused.append(tpl["id"])
                key = (tpl["id"], str(last.get("id") or ""))
                if key not in _LOGGED_REFUSALS:
                    _LOGGED_REFUSALS.add(key)
                    logger.warning("quest repeat: %s not restarted (until the admin starts it): %s", tpl["id"],
                                   "; ".join(str(i.get("message") or i.get("code")) for i in e.issues[:3]))
        return {"started": started, "refused": refused}
    except Exception as e:  # noqa: BLE001
        logger.warning("quest repeat tick failed: %s", e)
        return {"skipped": "error"}
