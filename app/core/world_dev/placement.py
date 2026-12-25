"""World Dev tools: placing a character, its skills, the checks of a run and of a character."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from app.core import world_dev_completeness as completeness
from app.core import world_dev_undo as wu
from app.core.world_dev.args import _only_keys, _str
from app.core.world_dev.characters import _add_known_places, _stored_known_ids
from app.core.world_dev.common import _cap_lines, _g, _resolve_location
from app.core.world_dev.registry import _Step, _tool, ToolRefusal


# ── Placing a character (setup placement, E5) ───────────────────────────

#: What the refusals of a runtime state say the builder can do.
_PLACE_STATE_HINT = " — end it in Game-Admin first, or leave the placement open"


def _in_furniture_action(name: str) -> bool:
    """Whether a live furniture action (prop action run) holds the character."""
    try:
        from app.core import prop_action_store as store
    except ImportError:
        return False
    return any(name in store.people(r) for r in store.live_runs())


def _placement_state_refusal(name: str, prof: Dict[str, Any]) -> Optional[str]:
    """Why a runtime state of the character forbids a setup placement now, or
    None. Every state here can change while the tool runs (other code sets
    it), so place_character asks twice: up front and again under the profile
    lock right before the write. Sleep, forbidden slots and location-reset
    flags are state an arrival would clear (save_character_current_location),
    which a setup placement must not leave stale; the flags come from the
    package declarations (registry.flag_specs), no flag name is known here."""
    from app.core.interaction_engine import get_interaction
    from app.core.party_engine import is_in_party
    from app.models.character import OFFMAP_SLEEP_SENTINEL, is_character_sleeping
    from app.plugins import registry
    if str(prof.get("current_location") or "") == OFFMAP_SLEEP_SENTINEL:
        return f"{name} sleeps off the map" + _PLACE_STATE_HINT
    if is_character_sleeping(name, profile=prof):
        return f"{name} is asleep" + _PLACE_STATE_HINT
    from app.core.motion_orders import walking
    if (isinstance(prof.get("journey"), dict) or str(prof.get("movement_target") or "").strip()
            or walking(name, profile=prof)):
        # A live walk order is "on the way" too (plan E3 decision 20): its flip
        # would write the walk's target over the placement.
        return f"{name} is travelling" + _PLACE_STATE_HINT
    if prof.get("place"):
        return f"{name} is seated on a piece of furniture" + _PLACE_STATE_HINT
    if get_interaction(name, profile=prof):
        return f"{name} is in a pair interaction" + _PLACE_STATE_HINT
    if _in_furniture_action(name):
        return f"{name} is in a furniture action" + _PLACE_STATE_HINT
    if is_in_party(name):
        return (f"{name} is in a party — party members move with their leader"
                + _PLACE_STATE_HINT)
    intent = prof.get("outfit_intent")
    slots = intent.get("forbidden_slots") if isinstance(intent, dict) else None
    if slots:
        return (f"{name} has forbidden clothing slots ({', '.join(str(s) for s in slots)})"
                + _PLACE_STATE_HINT)
    flags = [s.flag for s in registry.flag_specs()
             if s.reset_on_location_change and prof.get(s.flag)]
    if flags:
        return (f"{name} has a place-bound state ({', '.join(flags)})" + _PLACE_STATE_HINT)
    return None


def _room_label(loc: Dict[str, Any], room_id: str) -> str:
    room = next((r for r in loc.get("rooms") or []
                 if isinstance(r, dict) and r.get("id") == room_id), None)
    return str((room or {}).get("name") or room_id or "-")


def _placeable_refusal(name: str) -> Optional[str]:
    """Why place_character may not place this character at all (None = it
    may): played by a player, a temporary NPC, not in the world. Asked up
    front and again under the profile lock."""
    from app.models.account import is_player_controlled
    from app.models.character import get_character_status, is_out_of_world, is_temporary_npc
    if is_player_controlled(name):
        return f"{name} is played by a player — the player moves it"
    if is_temporary_npc(name):
        return f"{name} is a temporary NPC — its slot places it"
    if is_out_of_world(get_character_status(name)):
        return (f"{name} is not in the world (pooled or a dormant linked body) "
                "— it cannot be placed")
    return None


@_tool("place_character", True, "place_character{name, location_id, room?}",
       "put an EXISTING character somewhere now (a setup placement, not a walk); "
       "room = a room name or id, default the arrival room")
def _place_character(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 8 (E5). Writes ONLY the placement (the five
    ``character.PLACEMENT_KEYS`` and the position columns, through
    ``character.write_placement``) plus the target in the known places — no
    trace, history, discovery, compliance, flag lifecycle or party drag.
    Refused up front: an unknown character, every refusal of
    :func:`_placeable_refusal` (player-controlled, temporary, out of the
    world), every runtime state of :func:`_placement_state_refusal`, stored
    known places that are no list, an unplaced target, an unknown room and
    "already there". All but the target checks are asked again under the
    profile lock inside ``step.writing``, so a state set meanwhile (a player
    taking the character over included) ends the step refused with nothing
    written. Inverse ``restore_placement`` (world_dev_undo)."""
    from app.core.keyed_lock import keyed_lock
    from app.core.room_stand import free_stand_point
    from app.core.timeutils import utc_now_iso
    from app.core.world_dev_apply import _resolve_room_id
    from app.models.character import (character_row_exists, get_character_profile,
                                      list_character_places, read_placement,
                                      stored_known_locations, write_placement)
    from app.models.world import get_arrival_room_id
    _only_keys(args, {"name", "location_id", "room"}, "place_character")
    name = _str(args, "name", required=True)
    lid_arg = _str(args, "location_id", required=True)
    room_arg = _str(args, "room")
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    refusal = _placeable_refusal(name)
    if refusal:
        raise ToolRefusal(refusal)
    loc = _resolve_location(lid_arg)
    lid = str(loc["id"])
    if loc.get("pos_x") is None or loc.get("pos_z") is None:
        raise ToolRefusal(f"location {lid} has no place on the map — place the location "
                          "first (place_location)")
    if room_arg:
        room = _resolve_room_id(loc, room_arg)
        if not room:
            names = [str(r.get("name")) for r in loc.get("rooms") or []
                     if isinstance(r, dict) and r.get("name")]
            raise ToolRefusal(f"location {lid} has no room {room_arg!r} — its rooms: "
                              + (", ".join(names) if names else "none"))
    else:
        room = get_arrival_room_id(loc)
    prof = get_character_profile(name) or {}
    refusal = _placement_state_refusal(name, prof)
    if refusal:
        raise ToolRefusal(refusal)
    had_key, raw_known = stored_known_locations(name)
    if had_key and not isinstance(raw_known, list):
        # The inverse (remove_known_places) restores a list, or removes the
        # key when there was none — a stored value of another type could not
        # be restored exactly (the update_character rule).
        raise ToolRefusal(f"the stored known places of {name!r} are no list — "
                          "it cannot be placed here")
    seen_loc = str(prof.get("current_location") or "")
    if seen_loc == lid and str(prof.get("current_room") or "") == room:
        raise ToolRefusal(f"{name} is already there ({loc.get('name') or lid} / "
                          f"{_room_label(loc, room)})")
    point = free_stand_point(lid, room, near=(float(loc["pos_x"]), float(loc["pos_z"])),
                             exclude=name)
    x, z = (point if point is not None else (float(loc["pos_x"]), float(loc["pos_z"])))
    values: Dict[str, Any] = {"current_location": lid, "current_room": room,
                              "location_changed_at": utc_now_iso()}
    if seen_loc != lid:
        # The arrival rule: the pose belonged to the old place.
        values["pose_key"] = ""
        values["pose_flavor"] = ""
    pos = {"x": float(x), "z": float(z), "yaw": None, "session": None, "seq": None}
    step.prepare()
    with keyed_lock("character_profile", name):
        before = read_placement(name)
        had_key, raw_known = stored_known_locations(name)
        cfg_known = ([str(v) for v in raw_known if v] if isinstance(raw_known, list)
                     else [])
        # A pending row names the place it was about to add (the
        # remove_known_places rule): not known before, so removing it is exact.
        planned = [] if lid in cfg_known else [lid]
        inverse = {"op": "restore_placement", "name": name, "before": before,
                   "known_added": planned, "had_known_key": had_key}
        step.begin("character", name, inverse)

        def reconcile():
            now = read_placement(name)
            added = [i for i in planned if i in _stored_known_ids(name)]
            if wu._norm(now) == wu._norm(before) and not added:
                return None
            return (name, {**inverse, "known_added": added},
                    {"placement": now, "known": added})

        with step.writing(reconcile):
            # The re-check under the lock: who controls the character, whether
            # it stands in the world, the runtime states other code can set
            # meanwhile, the stored known places and the place the up-front
            # checks read.
            now_prof = get_character_profile(name) or {}
            refusal = _placeable_refusal(name) or _placement_state_refusal(name, now_prof)
            if refusal:
                raise ToolRefusal(refusal)
            if had_key and not isinstance(raw_known, list):
                raise ToolRefusal(f"the stored known places of {name!r} are no list — "
                                  "it cannot be placed here")
            if str(now_prof.get("current_location") or "") != seen_loc:
                raise ToolRefusal(f"{name} was moved meanwhile — read it again")
            if not write_placement(name, values, pos):
                raise ValueError(f"the placement of {name} was not stored")
            _stored, added = _add_known_places(name, [lid])
        inverse["known_added"] = added
        step.attach(name, inverse)
        written = {"placement": read_placement(name), "known": added}
        others = sorted(n for n, (l, r) in list_character_places().items()
                        if l == lid and r == room and n != name)
    line = (f"placed {name} in {loc.get('name') or lid} / {_room_label(loc, room)} "
            f"at ({_g(round(x, 2))},{_g(round(z, 2))}) — now in that room: "
            + (", ".join(others[:8]) + (" …" if len(others) > 8 else "")
               if others else "nobody else")
            + (f"; {lid} is now a known place" if added else ""))
    step.complete(written, line)
    return line


# ── Skills ───────────────────────────────────────────────────────────────

def _loaded_skills() -> List[Any]:
    """The skills of the loaded skill manager (those with a SKILL_ID)."""
    from app.core.dependencies import get_skill_manager
    return [s for s in get_skill_manager().skills if getattr(s, "SKILL_ID", "")]


def _skill_config_obj(name: str, skill: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """The raw text of a character's skill config file (None = no file) and
    the object it holds (``{}`` for no file). A file that is no UTF-8 or
    does not parse as a JSON object is refused: its text could not be
    merged, and the Skills tab is where it gets fixed."""
    from app.models.character import read_character_skill_config_text
    try:
        text = read_character_skill_config_text(name, skill)
        obj = {} if text is None else json.loads(text)
    except (UnicodeDecodeError, ValueError):
        obj = None
        text = ""
    if not isinstance(obj, dict):
        raise ToolRefusal(f"the skill config of {name} for {skill} is not readable — fix it "
                          "in the Skills tab (Game-Admin → Characters)")
    return text, obj


def _skill_toggle_states(name: str) -> List[Dict[str, Any]]:
    """The loaded skills as the Skills tab lists them, in loader order — only
    the fields the tools need: ``skill_id``, ``name``, ``enabled`` (the
    tab's rule, ``character_ops.skill_effective_enabled``) and the capability
    group (``capability_id``/``capability_label``, set only for a package
    with a capability label, as in ``build_available_skills``). Cheaper than
    the tab payload: no dependency blocks, option sources or locations."""
    from app.core import character_ops
    from app.core.dependencies import get_skill_manager
    from app.models.character import get_character_skill_config
    try:
        from app.plugins.registry import package_of_skill
    except Exception:
        package_of_skill = None
    out: List[Dict[str, Any]] = []
    for skill in get_skill_manager().skills:
        sid = skill.SKILL_ID
        if not sid:
            continue
        config = get_character_skill_config(name, sid)
        cap_pkg = None
        if package_of_skill is not None:
            try:
                p = package_of_skill(sid)
                if p is not None and p.capability_label:
                    cap_pkg = p
            except Exception:
                cap_pkg = None
        out.append({"skill_id": sid, "name": skill.name,
                    "enabled": character_ops.skill_effective_enabled(skill, name, config),
                    "capability_id": cap_pkg.id if cap_pkg else "",
                    "capability_label": cap_pkg.capability_label if cap_pkg else ""})
    return out


def _skill_lines(name: str) -> List[str]:
    """``<id> on|off (default|set)`` per loaded skill (from
    :func:`_skill_toggle_states`; "set" = the config file stores ``enabled``)."""
    out: List[str] = []
    for s in _skill_toggle_states(name):
        sid = str(s.get("skill_id") or "")
        try:
            _text, obj = _skill_config_obj(name, sid)
            how = "set" if "enabled" in obj else "default"
        except ToolRefusal:
            how = "config not readable"
        out.append(f"{sid} {'on' if s.get('enabled') else 'off'} ({how})")
    return out


def _skill_groups(name: str) -> List[Dict[str, Any]]:
    """The skill toggles the Skills tab shows for a character (plan
    2026-11-25-world-dev-free-complete-characters-budget, decision 9): ONE
    group per non-empty ``capability_id`` (every verb of the package), a skill
    without one is its own group. From :func:`_skill_toggle_states`
    in loader order, a group at its first member's position:
    ``{"id": capability id or skill id, "label", "members": [skill ids],
    "on": every member effectively enabled}`` — the tab's toggle is on only
    then. Generic: no skill or package is named here."""
    groups: List[Dict[str, Any]] = []
    by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for s in _skill_toggle_states(name):
        sid = str(s.get("skill_id") or "")
        if not sid:
            continue
        cap = str(s.get("capability_id") or "")
        key = ("capability", cap) if cap else ("skill", sid)
        group = by_key.get(key)
        if group is None:
            label = (s.get("capability_label") if cap else s.get("name")) or cap or sid
            group = {"id": cap or sid, "label": str(label), "members": [], "on": True}
            by_key[key] = group
            groups.append(group)
        group["members"].append(sid)
        group["on"] = group["on"] and bool(s.get("enabled"))
    return groups


def _skill_group_text(group: Dict[str, Any]) -> str:
    """``id`` for a one-member group, ``id (m1+m2)`` otherwise."""
    members = group.get("members") or []
    if len(members) <= 1:
        return str(group.get("id") or "")
    return f"{group.get('id')} ({'+'.join(members)})"


def _stored_enabled(name: str, skill: str) -> Optional[bool]:
    """The ``enabled`` value a skill config file STORES (None = not stored,
    not a real bool, or the file is not readable) — the same judgement as
    set_skill, which counts a member as decided only for an exact bool."""
    try:
        _text, obj = _skill_config_obj(name, skill)
    except ToolRefusal:
        return None
    value = obj.get("enabled")
    return value if isinstance(value, bool) else None


def _open_skill_decisions(name: str) -> List[Dict[str, Any]]:
    """The skill groups of a character nobody has decided yet: a group is
    DECIDED when it is on (the Skills tab shows it on) or when every member
    stores ``enabled`` with one common value; otherwise — a default-off
    group, a mixed or partly stored one — it is open. Each entry is the
    group of :func:`_skill_groups` plus ``text`` (:func:`_skill_group_text`)."""
    out: List[Dict[str, Any]] = []
    for group in _skill_groups(name):
        if group["on"]:
            continue
        stored = [_stored_enabled(name, m) for m in group["members"]]
        if stored and None not in stored and len(set(stored)) == 1:
            continue
        out.append({**group, "text": _skill_group_text(group)})
    return out


@_tool("set_skill", True, "set_skill{name, skill, enabled}",
       "switches a skill group (the toggle the Skills tab shows) on or off for a "
       "character — also to store a deliberate off for a group that is off by "
       "default; skill = a group id or any member's skill id (list_catalog skills); "
       "the skill's settings stay in the admin's Skills tab")
def _set_skill(step: _Step, args: Dict[str, Any]) -> str:
    """Plan p3 Task 9 (E6), widened to capability groups by plan
    2026-11-25-world-dev-free-complete-characters-budget, Task 4 (decision 9).
    ``skill`` names a group (capability id) or any member's skill id; both
    switch the WHOLE group (:func:`_skill_groups`), as the Skills tab's
    toggle does. Only the ``enabled`` key of each member's
    ``skills/<skill>.json`` changes (through ``save_character_skill_config``,
    the writer the toggle route uses), the other keys are kept. Refused up
    front, before any journal row: an unknown character, an unknown skill or
    group, a non-boolean ``enabled``, a member config file that does not
    parse as a JSON object, an enable the F9 dependency check blocks for any
    member this call would WRITE (``character_ops.skill_dependency_block`` —
    the first reason refuses the call; a member that already stores true is
    not written and not asked), and a group whose every member already STORES the
    requested value. Storing the value a member has by default is allowed:
    that is how a deliberate decision is recorded.
    Under ONE ``keyed_lock("skill_config", name)`` the checks are asked
    again; then every member whose stored ``enabled`` differs (absent
    included) gets its own journal row in group order (the multi-row pattern
    of update_character) with the RAW text of its file (or ABSENT).
    Inverse ``restore_skill_config`` (world_dev_undo) per row: the text
    written back verbatim, or the file removed. ``had_dir`` is the real
    value on the FIRST written member and True on every later one (that
    first write created the directory), so the reverse-order undo drops a
    ``skills/`` directory this call created exactly once, with the first
    member."""
    from app.core import character_ops
    from app.core.keyed_lock import keyed_lock
    from app.models.character import (character_row_exists, character_skills_dir_exists,
                                      read_character_skill_config_text,
                                      save_character_skill_config)
    _only_keys(args, {"name", "skill", "enabled"}, "set_skill")
    name = _str(args, "name", required=True)
    skill = _str(args, "skill", required=True)
    enabled = args.get("enabled")
    if not isinstance(enabled, bool):
        raise ToolRefusal("'enabled' must be true or false")
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    # Before any read (the reads are side-effect free; recorded so the undo
    # drops a skills/ directory this step created).
    had_dir = character_skills_dir_exists(name)
    word = "on" if enabled else "off"

    def resolve() -> Dict[str, Any]:
        groups = _skill_groups(name)
        group = (next((g for g in groups if skill in g["members"]), None)
                 or next((g for g in groups if g["id"] == skill), None))
        if group is None:
            raise ToolRefusal(f"no skill or skill group {skill!r} — "
                              f"list_catalog{{\"name\": \"skills\"}} lists the skill "
                              "ids and their group ids")
        return group

    def check() -> Tuple[Dict[str, Any], List[Tuple[str, Optional[str], Dict[str, Any]]]]:
        group = resolve()
        configs = [(m, *_skill_config_obj(name, m)) for m in group["members"]]
        todo = [(m, text, obj) for m, text, obj in configs if obj.get("enabled") is not enabled]
        if not todo:
            raise ToolRefusal(f"skill {group['id']} of {name} is already {word}")
        if enabled:
            # Only the members this call writes: a member that already
            # stores true is not touched, so its dependencies are not asked.
            for m, _text, _obj in todo:
                reason = character_ops.skill_dependency_block(name, m)
                if reason:
                    raise ToolRefusal(f"cannot switch {group['id']} on for {name}: {reason}")
        return group, todo

    check()
    step.prepare()
    rows: List[_Step] = []
    with keyed_lock("skill_config", name):
        group, todo = check()
        was_on = bool(group["on"])
        multi = len(group["members"]) > 1
        for member, before, obj in todo:
            # The call's own step first, then one more row per further member.
            mstep = step if not rows else _Step(step.ctx, step.tool, step.args, step)
            inverse = {"op": "restore_skill_config", "name": name, "skill": member,
                       "before": wu.ABSENT if before is None else before,
                       "had_dir": had_dir if not rows else True}
            rows.append(mstep)
            mstep.begin("character", name, inverse)

            def reconcile(member=member, before=before, inverse=inverse):
                try:
                    now = read_character_skill_config_text(name, member)
                except UnicodeDecodeError:
                    now = ""
                if now == before:
                    return None
                return name, inverse, now

            with mstep.writing(reconcile):
                save_character_skill_config(name, member, {**obj, "enabled": enabled})
                written = read_character_skill_config_text(name, member)
                stored = json.loads(written) if written is not None else None
                if not isinstance(stored, dict) or stored.get("enabled") is not enabled:
                    raise ValueError(f"the skill config of {name} for {member} was not stored")
            mstep.complete(written, f"skill {member} of {name}: {word}"
                           + ("" if multi or was_on is not enabled else " (decided)"))
    head = (f"skill group {_skill_group_text(group)}" if multi
            else f"skill {group['id']}")
    return f"{head} of {name}: {word}" + (" (decided)" if was_on is enabled else "")


# ── check_run / check_character ──────────────────────────────────────────

@_tool("check_character", False, "check_character{name}",
       "everything a character still lacks, in full (profile, soul, body slots, outfits, "
       "home, secrets, skills) and its pending media — use it when filling or checking "
       "existing characters")
def _check_character(step: _Step, args: Dict[str, Any]) -> str:
    """Plan 2026-11-25-world-dev-free-complete-characters-budget, Task 5
    (C1): world_dev_completeness.check_character_lines — the full gap list,
    whatever the run touched, plus the media gaps (with the run's media on
    it records the character's media baseline, run bookkeeping only)."""
    from app.models.character import character_row_exists
    _only_keys(args, {"name"}, "check_character")
    name = _str(args, "name", required=True)
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    return "\n".join(completeness.check_character_lines(step.ctx.run_id, name))


@_tool("check_run", False, "check_run{}",
       "what the elements this run created or changed still lack (call it before "
       "the summary; for an updated character only what the run changed — "
       "check_character lists everything)")
def _check_run(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, set(), "check_run")
    lines, complete, total = completeness.check_run_lines(step.ctx.run_id)
    tail = f"{complete} of {total} elements complete"
    return "\n".join(_cap_lines(lines, "fix these first, then call check_run again",
                                used=len(tail) + 1) + [tail])
