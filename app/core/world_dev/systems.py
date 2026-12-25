"""World Dev tools: access rules, world events and quest templates."""
from __future__ import annotations

import copy
import json
import secrets
from typing import Any, Dict, List, Optional

from app.core.world_dev.args import _event_categories, _only_keys, _str, _whole_in
from app.core.world_dev.common import _cap_lines, _plural, _real_rooms, _resolve_location, _short
from app.core.world_dev.registry import _Step, _tool, ToolRefusal


# ── Access rules ─────────────────────────────────────────────────────────

#: Longest rule name and block message the builder may send (plan p3 Task 5).
MAX_RULE_NAME_CHARS = 80
MAX_RULE_MESSAGE_CHARS = 200
#: The directions an access block guards (``rules.rule_action``).
RULE_ACTIONS = ("enter", "leave")


def _rule_rooms_arg(args: Dict[str, Any], loc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The ``rooms`` argument resolved to rooms of *loc* (an id, or a name
    when exactly one room carries it). Unknown, ambiguous or repeated rooms
    are refused, listing the place's rooms."""
    value = args.get("rooms")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ToolRefusal("'rooms' must be a list of room ids or names")
    real = _real_rooms(loc)
    listing = ", ".join(f'{r.get("name") or "?"} ({r.get("id")})' for r in real) or "none"
    out: List[Dict[str, Any]] = []
    for ident in value:
        room = next((r for r in real if r.get("id") == ident), None)
        if room is None:
            named = [r for r in real if r.get("name") == ident]
            if len(named) > 1:
                raise ToolRefusal(f"{len(named)} rooms of {loc.get('id')} are named {ident!r} — "
                                  f"use the id; rooms: {listing}")
            room = named[0] if named else None
        if room is None:
            raise ToolRefusal(f"no room {ident!r} in {loc.get('id')} — rooms: {listing}")
        if any(r.get("id") == room.get("id") for r in out):
            raise ToolRefusal(f"'rooms' names {room.get('name') or room.get('id')} twice")
        out.append(room)
    return out


def _rule_condition_arg(args: Dict[str, Any]) -> str:
    """The required condition, checked by the editor's own validators: a
    grammar issue or an unresolved reference refuses (a rule without a
    condition never blocks — check_access only blocks when it passes). It is
    stored exactly as sent; surrounding blanks refuse instead of being
    stripped."""
    from app.core.activity_engine import (validate_condition_expression,
                                          validate_condition_references)
    condition = args.get("condition")
    if not isinstance(condition, str) or not condition.strip():
        raise ToolRefusal("'condition' is required — a block without a condition never "
                          "bites (read_manual systems lists the condition grammar)")
    if condition != condition.strip():
        # Stored as sent, like the other text fields of the plan (secret
        # content, address text): nothing is rewritten.
        raise ToolRefusal("'condition' must not start or end with blanks")
    issues = validate_condition_expression(condition)
    if issues:
        raise ToolRefusal("'condition': " + "; ".join(i.message for i in issues)
                          + " — read_manual systems lists the condition grammar")
    warnings = validate_condition_references(condition)
    if warnings:
        raise ToolRefusal("'condition': " + "; ".join(warnings))
    return condition


@_tool("add_block_rule", True,
       "add_block_rule{name, message, location_id, rooms?, action?, condition, character?}",
       "an access rule: blocks entering (or leaving) a place or some of its rooms while "
       "the condition holds (read_manual systems first)")
def _add_block_rule(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 5 (E8). A world-layer block rule in the RulesTab shape
    (``target: {scope: "location", location, action, rooms?}``), written by
    ``rules.add_rule(target_dir="world")`` under ``rules.layer_lock()``
    (re-entrant; the id choice, the write and the read-back see no foreign
    rule write). Inverse ``delete_rule{id}`` (world_dev_undo); delete_created
    removes one only in the same turn (E2). Accepted residual (plan Review
    focus 1): ``save_rules`` re-serialises every world rule on each add and
    delete, so a FOREIGN legacy row may come back normalised (``id`` set,
    ``message``/``type`` filled from the columns) — same meaning;
    byte-for-byte holds for the run's own row and rows written by add_rule."""
    from app.models import rules as rules_mod
    from app.models.character import character_row_exists
    allowed = {"name", "message", "location_id", "rooms", "action", "condition", "character"}
    _only_keys(args, allowed, "add_block_rule")
    name = _str(args, "name", required=True)
    if len(name) > MAX_RULE_NAME_CHARS:
        raise ToolRefusal(f"'name' is {len(name)} characters — at most {MAX_RULE_NAME_CHARS}")
    message = _str(args, "message", required=True)
    if len(message) > MAX_RULE_MESSAGE_CHARS:
        raise ToolRefusal(f"'message' is {len(message)} characters — at most "
                          f"{MAX_RULE_MESSAGE_CHARS}")
    loc = _resolve_location(_str(args, "location_id", required=True))
    loc_id = str(loc.get("id") or "")
    rooms = _rule_rooms_arg(args, loc)
    action = _str(args, "action") or "enter"
    if action not in RULE_ACTIONS:
        raise ToolRefusal(f"'action' {action!r} is none of: " + ", ".join(RULE_ACTIONS))
    condition = _rule_condition_arg(args)
    character = _str(args, "character")
    if character is not None:
        if not character or not character_row_exists(character):
            raise ToolRefusal(f"'character': no character {character!r} — use find_characters")
    target: Dict[str, Any] = {"scope": "location", "location": loc_id, "action": action}
    if rooms:
        target["rooms"] = [str(r.get("id")) for r in rooms]
    # A strict read before prepare: a broken stored layer is a clear refusal
    # here, not an error after the step was prepared.
    try:
        rules_mod.load_rules(strict=True)
    except Exception as exc:
        raise ToolRefusal(f"the stored rules cannot be read ({exc}) — fix that in "
                          "Game-Admin → Rules first") from exc
    step.prepare()
    with rules_mod.layer_lock():
        taken = {str(r.get("id") or "") for r in rules_mod.load_rules(strict=True)}
        rid = f"wdrule_{secrets.token_hex(4)}"
        while rid in taken:
            rid = f"wdrule_{secrets.token_hex(4)}"
        rule: Dict[str, Any] = {"id": rid, "name": name, "type": "block", "target": target,
                                "condition": condition, "message": message}
        if character:
            rule["character"] = character
        inverse = {"op": "delete_rule", "id": rid}
        step.begin("rule", rid, inverse)

        def reconcile():
            row_ = rules_mod.world_rule(rid)
            return None if row_ is None else (rid, inverse, row_)

        with step.writing(reconcile):
            rules_mod.add_rule(copy.deepcopy(rule), target_dir="world")
            if rules_mod.world_rule(rid) is None:
                raise RuntimeError("the rule was not stored")
        row = rules_mod.world_rule(rid)
    place = f'"{loc.get("name") or loc_id}" ({loc_id})'
    if rooms:
        place += " / " + ", ".join(str(r.get("name") or r.get("id")) for r in rooms)
    line = (f'added rule {rid} "{name}": blocks {action} of {place} when {condition}'
            + (f" (only for {character})" if character else ""))
    if rooms and len(rooms) == len(_real_rooms(loc)):
        line += (" — note: this names every room, but corridors and grounds stay open; "
                 "omit 'rooms' to block the whole place")
    step.complete(row, line)
    return line


def _rule_refs(rule_rows: List[Dict[str, Any]]) -> List[str]:
    """``rule <id> "<name>"`` per row of ``rules.rules_naming``."""
    return [f'rule {r.get("id")} "{r.get("name") or ""}"' for r in rule_rows]


# ── World events ─────────────────────────────────────────────────────────

#: Longest event text the builder may send, and the longest lifetime in GAME
#: hours (plan p3 E10: 720 = 30 game days; 0 = never expires, the writer's rule).
MAX_EVENT_CHARS = 500
MAX_EVENT_TTL_HOURS = 720


@_tool("add_event", True, "add_event{text, location_id?, category?, ttl_hours?}",
       "a one-off happening at a place (or everywhere without location_id); lasts "
       "ttl_hours GAME hours (categories: list_catalog event_categories)")
def _add_event(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 6 (E10). One event through ``events.add_event`` (the
    writer the admin route calls). The writer strips the text and stores any
    category string: every value it would rewrite is refused here, so the
    stored event is the sent one. Inverse ``delete_event{id}``
    (world_dev_undo); delete_created removes one only in the same turn (E2) —
    the writer stamps a new id and created_at, so no exact re-creation exists."""
    from app.models import events as ev
    from app.models.world import get_location_by_id
    _only_keys(args, {"text", "location_id", "category", "ttl_hours"}, "add_event")
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ToolRefusal("'text' is required (the happening, a non-empty string)")
    if text != text.strip():
        raise ToolRefusal("'text' must not start or end with blanks (it would be stored "
                          "stripped)")
    if len(text) > MAX_EVENT_CHARS:
        raise ToolRefusal(f"'text' is {len(text)} characters — at most {MAX_EVENT_CHARS}")
    loc_id = args.get("location_id")
    loc: Optional[Dict[str, Any]] = None
    if loc_id is not None:
        if not isinstance(loc_id, str) or not loc_id.strip():
            raise ToolRefusal("'location_id' must be a location id (leave it out for an "
                              "event everywhere)")
        loc = get_location_by_id(loc_id)
        if loc is None:
            raise ToolRefusal(f"no location {loc_id!r} — use find_locations")
    category = args.get("category")
    if category is None:
        category = ""
    cats = _event_categories()
    if not isinstance(category, str) or (category and category not in cats):
        raise ToolRefusal(f"'category' {category!r} is none of: " + ", ".join(cats)
                          + " (or leave it out)")
    ttl = args.get("ttl_hours")
    if ttl is None:
        ttl = ev.DEFAULT_TTL_HOURS
    elif not _whole_in(ttl, 0, MAX_EVENT_TTL_HOURS):
        raise ToolRefusal(f"'ttl_hours' must be a whole number of GAME hours 0…"
                          f"{MAX_EVENT_TTL_HOURS} (0 = never expires)")
    ttl = int(ttl)
    step.prepare()
    ids_before = {str(e.get("id")) for e in ev.get_all_events()}
    step.begin("event", None, None)

    def new_row() -> Optional[Dict[str, Any]]:
        return next((e for e in ev.get_all_events()
                     if str(e.get("id")) not in ids_before and e.get("text") == text), None)

    def reconcile():
        row_ = new_row()
        if row_ is None:
            return None
        eid_ = str(row_.get("id"))
        return eid_, {"op": "delete_event", "id": eid_}, row_

    with step.writing(reconcile):
        made = ev.add_event(text, location_id=loc_id, ttl_hours=ttl, category=category)
        eid = str(made.get("id") or "")
        # The writer logs and swallows a failed insert: read it back.
        if not eid or ev.get_event(eid) is None:
            raise RuntimeError("the event was not stored")
    step.attach(eid, {"op": "delete_event", "id": eid})
    row = ev.get_event(eid)
    place = f'"{loc.get("name") or loc_id}" ({loc_id})' if loc else "everywhere"
    life = (f"{ttl} game hour{'s' if ttl != 1 else ''}" if ttl
            else "never expires")
    line = (f"added event {eid} at {place} ({category or 'uncategorized'}, {life}): "
            f'"{_short(text, 80)}"')
    step.complete(row, line)
    return line


def _event_refs(loc_id: str) -> List[str]:
    """``event <id>`` per active event whose place is loc_id.

    Only ACTIVE events count (``get_all_events``): an expired event the
    periodic cleanup has not removed yet no longer blocks the delete and keeps
    naming the deleted place until the cleanup runs. That is harmless — the
    event is invisible, and undo still removes the run's own event. A read
    error refuses the delete (``get_all_events_strict`` raises; never read
    as "no events")."""
    from app.models.events import get_all_events_strict
    try:
        events = get_all_events_strict()
    except Exception as e:
        raise ToolRefusal(f"the events could not be read ({e}) — the place stays") from e
    return [f"event {e.get('id')}" for e in events
            if str(e.get("location_id") or "") == loc_id]


# ── Quest templates ──────────────────────────────────────────────────────

@_tool("create_quest_template", True,
       "create_quest_template{title, summary?, gm_notes?, giver_role?, roles?, steps?, "
       "start_condition?, prerequisites?, setup_effects?, rewards?, time_limit_s?, translations?}",
       "a DRAFT quest template (roles instead of fixed characters/places, steps as catalog "
       "conditions with optional role_notes [{role, text}] for per-step NPC prompt lines, "
       "setup_effects / steps[].on_done / rewards as effect lists — list_catalog "
       "quest_types / quest_roles); the admin readies it")
def _create_quest_template(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 7 (E9) + quest stage 2 Task 13. One draft template through
    ``quests.create_template(origin="admin", state="draft")`` (the writer the
    admin route calls). The field check is the route's own
    (``quest_engine.check_template_fields``); every value the writer would
    rewrite (a non-container roles/steps/conditions/effects) is refused, so the
    stored template is the sent one. ``quest_engine.blocking_issue`` refuses
    the call before anything is stored for any issue inside an effect list
    (``setup_effects``, ``steps[].on_done``, ``rewards``), any ``giver_role``
    issue, or a target/effect-key reference error (codes ``unknown_target``,
    ``wrong_kind``, ``not_yet_created``) anywhere in the template; every other
    authoring issue (``validate_template``) stays a warning on the stored draft.
    Inverse ``delete_quest_template{id}`` (world_dev_undo); delete_created
    removes one only in the same turn (E2) — the writer mints a new id and
    created_at, so no exact re-creation exists."""
    from app.core import quest_engine
    from app.models import quests
    _only_keys(args, set(quests.TEMPLATE_CONTENT_KEYS), "create_quest_template")
    msg = quest_engine.check_template_fields(args)
    if msg:
        raise ToolRefusal(msg)
    title = args.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ToolRefusal("'title' is required (the quest's name, a non-empty string)")
    for key, kind in quests.TEMPLATE_CONTAINERS.items():
        if key in args and not isinstance(args[key], kind):
            raise ToolRefusal(f"'{key}' must be {'a list' if kind is list else 'an object'} "
                              "(leave it out for none)")
    size = len(json.dumps(args, ensure_ascii=False).encode("utf-8"))
    if size > quest_engine.MAX_TEMPLATE_BYTES:
        raise ToolRefusal(f"the template is {size // 1024} KiB — at most "
                          f"{quest_engine.MAX_TEMPLATE_BYTES // 1024} KiB")
    fields = {k: copy.deepcopy(args[k]) for k in quests.TEMPLATE_CONTENT_KEYS if k in args}
    blocking = [f"{i.get('path')}: {i.get('message')}"
                for i in quest_engine.validate_template(fields)
                if quest_engine.blocking_issue(i)]
    if blocking:
        prefix = "the quest template has errors to fix — nothing was stored: "
        raise ToolRefusal(prefix + "; ".join(
            _cap_lines(blocking, "fix these and send the template again", used=len(prefix))))
    step.prepare()
    ids_before = {str(t.get("id")) for t in quests.list_templates()}
    step.begin("quest_template", None, None)

    def reconcile():
        row_ = next((t for t in quests.list_templates()
                     if str(t.get("id")) not in ids_before and t.get("title") == title), None)
        if row_ is None:
            return None
        qid_ = str(row_.get("id"))
        return qid_, {"op": "delete_quest_template", "id": qid_}, row_

    with step.writing(reconcile):
        made = quests.create_template(**fields, origin="admin", state="draft")
        qid = str((made or {}).get("id") or "")
        if not qid or quests.get_template(qid) is None:
            raise RuntimeError("the quest template was not stored")
    step.attach(qid, {"op": "delete_quest_template", "id": qid})
    row = quests.get_template(qid)
    roles = fields.get("roles") or []
    steps = fields.get("steps") or []
    line = (f'created draft quest template {qid} "{_short(title, 80)}" '
            f"({_plural(len(roles), 'role')}, {_plural(len(steps), 'step')})")
    issues = [f"{i.get('path')}: {i.get('message')}"
              for i in quest_engine.validate_template(row or {})]
    if issues:
        line += "; issues: " + "; ".join(
            _cap_lines(issues, "the admin sees all of them in Game-Admin → Quests",
                       used=len(line)))
    step.complete(row, line)
    return line


def _check_merged_quest_template(qid: str, cur: Dict[str, Any],
                                 changes: Dict[str, Any]) -> None:
    """Refuse an update of ``cur`` with ``changes`` when the template is an
    unkept generated one, the merged payload exceeds ``MAX_TEMPLATE_BYTES``,
    the resulting state is ``ready`` with any validation issue, or a draft has
    a blocking issue."""
    from app.core import quest_engine
    from app.models import quests
    if cur.get("origin") in quests.GENERATED_ORIGINS and not cur.get("kept"):
        raise ToolRefusal(f"quest template {qid}: generated quests are temporary — not edited")
    merged = {**cur, **changes}
    size = len(json.dumps(merged, ensure_ascii=False).encode("utf-8"))
    if size > quest_engine.MAX_TEMPLATE_BYTES:
        raise ToolRefusal(f"the template is {size // 1024} KiB — at most "
                          f"{quest_engine.MAX_TEMPLATE_BYTES // 1024} KiB")
    found = quest_engine.validate_template(merged)
    if merged.get("state") == "ready" and found:
        lines = [f"{i.get('path')}: {i.get('message')}" for i in found]
        prefix = "the quest template cannot be ready while it has issues — nothing was changed: "
        raise ToolRefusal(prefix + "; ".join(
            _cap_lines(lines, "fix these or set state 'draft' in the patch",
                       used=len(prefix))))
    blocking = [f"{i.get('path')}: {i.get('message')}"
                for i in found if quest_engine.blocking_issue(i)]
    if blocking:
        prefix = "the quest template has errors to fix — nothing was changed: "
        raise ToolRefusal(prefix + "; ".join(
            _cap_lines(blocking, "fix these and send the patch again", used=len(prefix))))


@_tool("update_quest_template", True, "update_quest_template{id, patch}",
       "change fields of an existing quest template (patch = any of the "
       "create_quest_template fields, repeat, dependencies or state draft — only "
       "the admin readies a quest); a ready template stays ready only without "
       "issues, else the call is refused — set state draft in the patch to keep editing")
def _update_quest_template(step: _Step, args: Dict[str, Any]) -> str:
    """Change editable content/reuse/state fields of an existing library quest
    template through ``quests.update_template(..., base_revision=current["revision"])``
    under ``keyed_lock("quest_template", id)``. ``state`` may only be ``"draft"``
    (only the admin readies a quest); a ``ready`` template stays ``ready`` when
    the merged template has no issues. Unkept generated templates
    (``origin in GENERATED_ORIGINS and not kept``) are refused. Inverse
    ``restore_quest_template{id, before}``."""
    from app.core import quest_engine
    from app.core.keyed_lock import keyed_lock
    from app.models import quests
    _only_keys(args, {"id", "patch"}, "update_quest_template")
    qid = _str(args, "id", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object of quest template fields")
    allowed = quests.TEMPLATE_CONTENT_KEYS + ("repeat", "dependencies", "state")
    _only_keys(patch, set(allowed), "patch")
    if "state" in patch:
        if patch["state"] == "ready":
            raise ToolRefusal("only the admin makes a quest ready (Game-Admin → Quests); "
                              "use state draft or leave state out")
        if patch["state"] != "draft":
            raise ToolRefusal("'state' must be 'draft' (or leave state out)")
    msg = quest_engine.check_template_fields(patch)
    if msg:
        raise ToolRefusal(msg)
    if "title" in patch and not patch["title"].strip():
        raise ToolRefusal("'title' is required (the quest's name, a non-empty string)")
    for key, kind in quests.TEMPLATE_CONTAINERS.items():
        if key in patch and not isinstance(patch[key], kind):
            raise ToolRefusal(f"'{key}' must be {'a list' if kind is list else 'an object'} "
                              "(leave it out for none)")
    changes = {k: copy.deepcopy(patch[k]) for k in allowed if k in patch}

    # Pre-check outside step.prepare() so a mistyped id or invalid patch on the
    # run's first write does not trigger a world backup.
    pre = quests.get_template(qid)
    if pre is None:
        raise ToolRefusal(f"no quest template {qid!r}")
    _check_merged_quest_template(qid, pre, changes)

    step.prepare()
    with keyed_lock("quest_template", qid):
        cur = quests.get_template(qid)
        if cur is None:
            raise ToolRefusal(f"no quest template {qid!r}")
        _check_merged_quest_template(qid, cur, changes)
        base_rev = int(cur.get("revision") or 0)
        before_fields = {k: copy.deepcopy(cur.get(k)) for k in changes}
        before = {**copy.deepcopy(before_fields), "revision": base_rev}
        inverse = {"op": "restore_quest_template", "id": qid, "before": before_fields}
        step.begin("quest_template", qid, inverse)
        step.attach(qid, inverse, before=before)

        def reconcile():
            now = quests.get_template(qid)
            if now is None or int(now.get("revision") or 0) == base_rev:
                return None
            return qid, inverse, now

        with step.writing(reconcile):
            quests.update_template(qid, changes, base_revision=base_rev)
            if quests.get_template(qid) is None:
                raise RuntimeError("the quest template was not stored")
        row = quests.get_template(qid)
        changed = [k for k in allowed
                   if k in changes and (row or {}).get(k) != before_fields.get(k)]
        keys_text = ", ".join(changed) or "no change"
        title_after = str((row or {}).get("title") or "")
        line = f'updated quest template {qid} "{_short(title_after, 80)}" ({keys_text})'
        issues = [f"{i.get('path')}: {i.get('message')}"
                  for i in quest_engine.validate_template(row or {})]
        if issues:
            line += "; issues: " + "; ".join(
                _cap_lines(issues, "the admin sees all of them in Game-Admin → Quests",
                           used=len(line)))
        step.complete(row, line)
    return line
