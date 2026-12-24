"""The age gate of world variants: no active character without an unambiguous age of 18 or more.

Whether an age is accepted is decided by ``variant_age`` alone; this module acts on the answer. There is no switch, no
parameter and no exception, not for admins, NPCs or animals, and in doubt (damaged row, missing leader) the answer is no.
Outside a variant every function does nothing.

* A write that would give a character a refused age, or take an accepted one away, is not stored (``refuses``).
* Whoever is in the table without an accepted age, or with nobody to vouch for it, is RETIRED (``characters.status``): in no roster, nowhere in the world,
  controlled by nobody. Chats, memories and inventory stay. A valid age brings the character back with the status it had.
  A linked body answers for its leader, so a leader takes its bodies along.
* Every writer of the table ``characters`` settles: inside its own transaction (``settle_on``, then ``finish`` after the
  commit), so that no reader ever sees a refused character active, or with ``settle``.
* ``require_active`` stands in front of everything that renders a character, takes it over or lets it speak.

The status before the retirement is kept in ``character_state.meta`` under ``retired_from``: that column is merged by
every writer, while a profile is written back as a whole from copies that may be older.

A character that came from the base is judged the same way by whether the base and the admin still vouch for it
(``variant_release.block_of``), and its age is the base's.

Spec: ``docs/superpowers/specs/2026-12-23-world-variants-design.md``.
"""
from __future__ import annotations

import json
from functools import wraps
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import read_scope, variant_age
from app.core.i18n import t
from app.core.log import get_logger
from app.core.paths import StorageNotInitialised
from app.core.variant import is_variant
from app.models.character import DORMANT_STATUS, RETIRED_STATUS, _is_real_character

logger = get_logger("variant_gate")

#: Key in ``character_state.meta``: the status a retired character had before.
RETIRED_FROM = "retired_from"

AGE_REFUSED_TEXT = "{name} needs an unambiguous age of 18 or more in this world ({reason})."
RETIRED_TEXT = "{name} is retired in this world: {reason}."
#: Refusals of ``refuses_change`` that are not about being an adult, and what they say.
AGE_FOLLOWS, NAME_OF_THE_BASE, LINK_FOLLOWS = "the age follows the base", "a name of the base", "the link follows the base"
_SENTENCES = {
    AGE_FOLLOWS: "The age of {name} follows the base and cannot be changed in this world.",
    NAME_OF_THE_BASE: "{name} is a character of the base here. Exclude it first, then the name is free for one of this world.",
    LINK_FOLLOWS: "{name} comes from the base and can only be linked to the leader it has there.",
}


class _Reasoned(Exception):
    """An error about one character that a route can say in the reader's language."""
    template = "{name}: {reason}"

    @classmethod
    def about(cls, name: str, reason: str) -> "_Reasoned":
        template = _SENTENCES.get(reason, cls.template)
        error = cls(template.format(name=name, reason=reason))
        error.name, error.reason, error.template = name, reason, template
        return error

    def said(self, lang: str) -> str:
        return t(self.template, lang).format(name=self.name, reason=t(self.reason, lang))


class AgeRefused(_Reasoned, ValueError):
    """A write that would leave a character without an accepted age, or with another age, leader or name than the base allows (HTTP 422)."""
    template = AGE_REFUSED_TEXT


class CharacterRetired(_Reasoned, RuntimeError):
    """The character is not active in this world (HTTP 409)."""
    template = RETIRED_TEXT


class Change(NamedTuple):
    """What a settle did to one row, for the follow-ups after the commit."""
    name: str
    what: str           # "retired" | "restored"; of a linked family also "stands" | "dormant" (one_stands)
    location: str
    room: str


# --- may this be written? -----------------------------------------------------------------------------------------------

def leader_in(profile: Mapping[str, Any]) -> str:
    """The leader a profile names, "" for none."""
    return str(profile.get("linked_to") or "").strip()


def _verdict(name: str, stored: Dict[str, Any]) -> str:
    """The refusal of a profile as it is stored: a body is judged by the age it states itself, then by its leader."""
    leader = leader_in(stored)
    if leader:
        return variant_age.own_refusal(stored) or variant_age.refusal_of(leader) or age_not_its_own(name)
    return variant_age.refusal(stored)


def age_not_its_own(name: str) -> str:
    """Why a body of this world cannot take the age of its leader along when it leaves that one, "" when it can: the leader came from the base, and nobody vouches
    for it any more. One of the base can: its own row still says whether it is active, and it is asked for an age when it goes on as one of this world."""
    from app.core.variant_release import arrived, block_of
    return "" if not is_variant() or name in arrived() else block_of(name)


def stored_profile(name: str) -> Optional[Dict[str, Any]]:
    """The profile as it is in the row, {} for one that cannot be read, None without a row."""
    from app.core.db import get_connection
    row = get_connection().execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()
    if row is None:
        return None
    try:
        stored = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        stored = {}
    return stored if isinstance(stored, dict) else {}


def _leaves_the_base(name: str, old: Optional[Dict[str, Any]], profile: Dict[str, Any]) -> bool:
    """Whether this gives a character that came from the base another age than it has there. A row that says nothing is no excuse."""
    if old is None or old.get("age") == profile.get("age"):
        return False
    from app.core.variant_release import age_in_base
    age = age_in_base(name)
    return age is not None and variant_age.years_of(profile.get("age")) != variant_age.years_of(age)


def is_name_of_the_base(name: str) -> bool:
    """Whether no new character may have this name: one that came from the base has it, here or deleted here."""
    if not is_variant():
        return False
    from app.core.variant_release import holds_name
    return holds_name(name)


def refuses_change(name: str, old: Optional[Dict[str, Any]], profile: Dict[str, Any]) -> str:
    """Why ``profile`` must not replace the stored profile ``old`` of ``name`` (None = a new character), "" when it may.

    Refused: a given age that is not accepted, every way to take the accepted age from a character that has one, and
    linking as a way back in: neither side may be refused, and a refused body does not get its leader's age by leaving
    it. Of one that came from the base: another age than it has there, another leader than there (its shown age would be
    that one's), and a new character under its name. Not refused: a new character without an age, and a retired one saved
    with the age it has; both stay retired.
    """
    if not is_variant():
        return ""
    if old is None and is_name_of_the_base(name):
        return NAME_OF_THE_BASE
    old_leader = leader_in(old) if old else ""
    leader = leader_in(profile)
    if leader and leader == old_leader:
        return ""           # a body's age is not written: this changes nothing about it (own_refused_age)
    if leader:
        if old is None:
            return variant_age.own_refusal(profile)     # a refused leader retires the new body, see settle_on
        from app.core.variant_release import may_follow
        return _verdict(name, old) or variant_age.refusal_of(leader) or ("" if may_follow(name, leader) else LINK_FOLLOWS)
    reason = variant_age.refusal(profile)
    if not reason:
        own = variant_age.own_refusal(old) or age_not_its_own(name) if old_leader else ""
        if own and profile.get("age") == (stored_profile(old_leader) or {}).get("age"):
            return own
        return AGE_FOLLOWS if _leaves_the_base(name, old, profile) else ""
    if old and not _verdict(name, old):
        return reason
    if reason == variant_age.NO_AGE:
        return ""
    return "" if old and old.get("age") == profile.get("age") else reason


def own_refused_age(name: str) -> Any:
    """The refused age a linked body states in its own row, None when there is none. A save strips a body's age (it is
    shown its leader's); this one has to stay, or the next save would make the body acceptable."""
    if not is_variant():
        return None
    stored = stored_profile(name) or {}
    return stored.get("age") if leader_in(stored) and variant_age.own_refusal(stored) else None


def age_on_its_own(name: str, shown: Dict[str, Any]) -> Any:
    """The age a linked body has once it leaves its leader, None for none: the refused one it states itself; the one the base has for it when it follows the base;
    else the one it showed (``shown``, its profile while it is linked). Only a retired one loses that: when it is refused, or nobody vouches for it any more."""
    from app.core.variant_release import age_in_base
    for age in (own_refused_age(name), age_in_base(name)):
        if age is not None:
            return age
    return None if is_retired(name) and (variant_age.refusal(shown) or age_not_its_own(name)) else shown.get("age")


def refuses(name: str, profile: Dict[str, Any]) -> str:
    """``refuses_change`` against what is stored under ``name``."""
    if not is_variant():
        return ""
    return refuses_change(name, stored_profile(name), profile)


def age_gap(draft: Dict[str, Any]) -> str:
    """Why a draft that is to become an active character (a generated NPC) lacks an accepted age. No age is a gap too."""
    return variant_age.refusal(draft) if is_variant() else ""


def refusal_text(name: str, reason: str) -> str:
    return str(AgeRefused.about(name, reason))


def check_new_name(name: str) -> None:
    """``AgeRefused`` when no new character may be called ``name``, not even in the place of the one that is there."""
    if is_name_of_the_base(name):
        raise AgeRefused.about(name, NAME_OF_THE_BASE)


def check_new_character(name: str, profile: Dict[str, Any]) -> None:
    """``check`` for an import, which puts another character in the place of the one that is there. What binds one of the base to it
    (``_SENTENCES``) does not count: only under an excluded name does it get this far, and that one leaves with its bonds."""
    check_new_name(name)
    reason = refuses(name, profile)
    if reason and reason not in _SENTENCES:
        raise AgeRefused.about(name, reason)


def check(name: str, profile: Dict[str, Any]) -> None:
    """Raise ``AgeRefused`` when ``profile`` must not be stored."""
    reason = refuses(name, profile)
    if reason:
        raise AgeRefused.about(name, reason)


# --- settling -----------------------------------------------------------------------------------------------------------

def status_reason(name: str) -> str:
    """Why ``name`` is to be retired, "" when it is not: its age, or nobody vouches for it any more."""
    from app.core.variant_release import block_of
    return variant_age.refusal_of(name) or block_of(name)


def _bodies_on(conn, name: str) -> List[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM characters WHERE CASE WHEN json_valid(profile_json) "
        "THEN TRIM(json_extract(profile_json, '$.linked_to')) END = ? ORDER BY name", (name,)).fetchall()]


def family_on(conn, name: str) -> List[str]:
    """Who has to be settled when something about ``name`` changes: it, its bodies here, and those the base links to it, linked
    here or not."""
    from app.core.variant_release import bodies_in_base
    return list(dict.fromkeys([name, *_bodies_on(conn, name), *bodies_in_base(name)]))


def _state_on(conn, name: str):
    """(location, room, whether a point is stored, meta), None without a state row."""
    row = conn.execute("SELECT current_location, current_room, pos_x, pos_z, meta FROM character_state "
                       "WHERE character_name=?", (name,)).fetchone()
    if row is None:
        return None
    try:
        meta = json.loads(row[4] or "{}")
    except (TypeError, ValueError):
        meta = {}
    return row[0] or "", row[1] or "", row[2] is not None or row[3] is not None, meta if isinstance(meta, dict) else {}


def _set_status(conn, name: str, status: str) -> None:
    from app.core.timeutils import utc_now_iso
    conn.execute("UPDATE characters SET status=?, updated_at=? WHERE name=?", (status, utc_now_iso(), name))


def _take_away(conn, name: str, came_from: Optional[str]) -> None:
    """No place, no point; ``came_from`` is remembered (None = what is remembered stays)."""
    state = _state_on(conn, name)
    if state is None:
        conn.execute("INSERT INTO character_state (character_name, meta) VALUES (?, '{}')", (name,))
        state = ("", "", False, {})
    meta = dict(state[3])
    if came_from is not None:
        meta[RETIRED_FROM] = came_from
    conn.execute("UPDATE character_state SET current_location='', current_room='', pos_x=NULL, pos_z=NULL, pos_yaw=NULL, "
                 "pos_session=NULL, pos_seq=NULL, meta=? WHERE character_name=?",
                 (json.dumps(meta, ensure_ascii=False), name))


def _status_to_return_to(conn, name: str, meta: Dict[str, Any]) -> str:
    """The remembered status, unless the family has changed since: one member stands in the world, and only a member can
    be dormant."""
    leader = conn.execute("SELECT CASE WHEN json_valid(profile_json) THEN json_extract(profile_json, '$.linked_to') END "
                          "FROM characters WHERE name=?", (name,)).fetchone()[0] or ""
    others = [m for m in [leader or name, *_bodies_on(conn, leader or name)] if m != name]
    if not others:
        came_from = meta.get(RETIRED_FROM) or ""
        return "" if came_from == DORMANT_STATUS else came_from
    came_from = meta.get(RETIRED_FROM, DORMANT_STATUS if leader else "")
    present = conn.execute(f"SELECT 1 FROM characters WHERE name IN ({','.join('?' * len(others))}) "
                           "AND COALESCE(status,'')=''", others).fetchone()
    return DORMANT_STATUS if present else came_from


def _settle_row(conn, name: str) -> Optional[Change]:
    row = conn.execute("SELECT COALESCE(status,'') FROM characters WHERE name=?", (name,)).fetchone()
    if row is None or not _is_real_character(name):
        return None
    reason, status = status_reason(name), row[0]
    state = _state_on(conn, name) or ("", "", False, {})
    if reason:
        if status == RETIRED_STATUS:
            if state[0] or state[1] or state[2]:
                _take_away(conn, name, None)
            return None
        _set_status(conn, name, RETIRED_STATUS)
        _take_away(conn, name, status)
        logger.warning("%s is retired: %s", name, reason)
        return Change(name, "retired", state[0], state[1])
    if status != RETIRED_STATUS:
        return None
    back = _status_to_return_to(conn, name, state[3])
    _set_status(conn, name, back)
    conn.execute("UPDATE character_state SET meta=? WHERE character_name=?", (json.dumps(
        {k: v for k, v in state[3].items() if k != RETIRED_FROM}, ensure_ascii=False), name))
    logger.info("%s is no longer retired (%s)", name, back or "in the world")
    return Change(name, "restored", "", "")


def settle_on(conn, name: str) -> List[Change]:
    """Settle ``name`` and its bodies (``family_on``) on ``conn``, inside the writer's transaction. The caller hands the
    result to ``finish`` after its commit."""
    if not is_variant():
        return []
    read_scope.clear()      # judged is what this transaction has written
    try:
        return [c for c in (_settle_row(conn, who) for who in family_on(conn, name)) if c]
    finally:
        read_scope.clear()


def one_stands(conn, names: Iterable[str], changes: Iterable[Change] = (), leaders_before: Mapping[str, str] = MappingProxyType({})) -> List[Change]:
    """Let exactly one member of each family of ``names`` stand in the world, of those who are not retired: who has no leader and no bodies is a family of one, and
    never dormant. For who writes links or retires somebody in the same transaction, after settle_on; ``changes`` is what that said, ``leaders_before`` whose
    body somebody was before ("" for nobody's). Of several that stand, the one a user plays stays, the leader before its bodies; else a body that is new to the family
    steps back, like one linked by hand. Where it stood is kept for the repair, as by a swap. Who stands up does so where the family stood."""
    if not is_variant():
        return []
    from app.core.linked_characters import DORMANT_FROM_KEY, _placement_of, _read_presence
    from app.models.account import get_all_avatars
    rows = {name: (status, leader or "") for name, status, leader in conn.execute(
        "SELECT name, COALESCE(status,''), CASE WHEN json_valid(profile_json) THEN TRIM(json_extract(profile_json, '$.linked_to')) END FROM characters ORDER BY name").fetchall()}
    names = [name for name in names if name in rows]
    heads = dict.fromkeys(head for name in names for head in (rows[name][1] or name, leaders_before.get(name)) if head in rows)
    left = {change.name: (change.location, change.room) for change in changes if change.what == "retired"}
    out: List[Change] = []

    def spot(name: str) -> Tuple[str, str]:
        state = _state_on(conn, name)
        return (state[0], state[1]) if state and state[0] else left.get(name, ("", ""))

    for head in heads:
        family = [head, *(name for name, (_, leader) in rows.items() if leader == head)]
        active = [name for name in family if rows[name][0] in ("", DORMANT_STATUS)]
        standing = [name for name in active if rows[name][0] == ""]
        if active and not standing:
            who = active[0]         # the leader, unless it is retired
            kin = [*family, leaders_before.get(who, ""), *(name for name, leader in leaders_before.items() if leader == head)]
            where = next((found for name in kin if name in rows and (found := spot(name))[0]), ("", ""))
            _set_status(conn, who, "")
            conn.execute(f"UPDATE characters SET profile_json=json_remove(profile_json, '$.{DORMANT_FROM_KEY}') WHERE name=? AND json_valid(profile_json)", (who,))
            out.append(Change(who, "stands", *where))
        elif len(standing) > 1:
            avatars = get_all_avatars()
            known = [name for name in standing if leaders_before.get(name, rows[name][1]) == rows[name][1]]
            keeper = ([name for name in standing if name in avatars] or known or standing)[0]
            for name in standing:
                if name != keeper:
                    where = spot(name)
                    conn.execute(f"UPDATE characters SET profile_json=json_set(profile_json, '$.{DORMANT_FROM_KEY}', json(?)) WHERE name=? AND json_valid(profile_json)",
                                 (json.dumps(_placement_of(_read_presence(conn, name)[1]), ensure_ascii=False), name))
                    _set_status(conn, name, DORMANT_STATUS)
                    _take_away(conn, name, None)
                    out.append(Change(name, "dormant", *where))
    if out:
        read_scope.clear()
        logger.info("Linked families: %s", ", ".join(f"{change.name} {change.what}" for change in out))
    return out


def status_on(conn, name: str) -> Optional[str]:
    """The stored status before a profile save, None for a new row. Outside a variant nobody asks."""
    if not is_variant():
        return ""
    row = conn.execute("SELECT COALESCE(status,'') FROM characters WHERE name=?", (name,)).fetchone()
    return row[0] if row else None


def take_over_name(conn, name: str) -> None:
    """For who makes a new character or puts one in the place of another: an excluded name of the base is this world's from now on."""
    if is_variant():
        from app.core.variant_release import free_name
        free_name(conn, name)


def settle_saved(conn, name: str, profile: Dict[str, Any], status: Optional[str]) -> List[Change]:
    """``settle_on`` for the hot path, the profile save: a character that was active and still has an accepted age, or
    still follows the same leader and states no refused age itself, is only asked for a block. ``status`` is that of ``status_on``
    before the write; None is a new character, which takes an excluded name over."""
    if not is_variant():
        return []
    from app.core.variant_release import block_of
    if status is None:
        take_over_name(conn, name)
    elif status != RETIRED_STATUS and not block_of(name):
        from app.core.linked_characters import leader_of
        leader = leader_in(profile)
        if (leader_of(name) == leader and not variant_age.own_refusal(profile)) if leader else not variant_age.refusal(profile):
            return []
    return settle_on(conn, name)


def settle_row(conn, name: str) -> List[Change]:
    """``settle_saved`` for a writer that has not touched the profile's age: the row is judged as it is stored."""
    if not is_variant():
        return []
    row = conn.execute("SELECT profile_json, COALESCE(status,'') FROM characters WHERE name=?", (name,)).fetchone()
    try:
        profile = json.loads(row[0] or "{}") if row else {}
    except (TypeError, ValueError):
        profile = None
    return settle_saved(conn, name, profile, row[1]) if row and isinstance(profile, dict) else settle_on(conn, name)


def write_status(conn, name: str, status: str) -> List[Change]:
    """Give ``name`` a status, or, when it is to be retired, only remember it for later."""
    read_scope.clear()
    if not status_reason(name):
        _set_status(conn, name, status)
        return []
    changes = settle_on(conn, name)
    _take_away(conn, name, status)
    return changes


def retired_from(name: str) -> Optional[str]:
    """The status a retired character returns to, None for everybody else."""
    if not is_retired(name):
        return None
    from app.core.db import get_connection
    state = _state_on(get_connection(), name)
    return str(state[3].get(RETIRED_FROM) or "") if state else ""


def remember(name: str, came_from: str) -> None:
    """Put ``retired_from`` back after a reset emptied the state row."""
    from app.core.db import transaction
    with transaction() as conn:
        _take_away(conn, name, came_from)


def finish(changes: List[Change], *, quiet: bool = False, place: bool = True) -> None:
    """What a settle has to do outside its transaction, once this thread holds no lock any more: who is retired leaves everything, who is back and stands
    nowhere is put where they belong. ``quiet``: without a picture of it, for a sync or a release. Without ``place``: somebody else does that."""
    if not changes:
        return
    from app.core.keyed_lock import _after_locks
    for change in changes:
        if change.what in ("retired", "dormant"):
            _after_locks(lambda change=change: _leave(change))
        elif place:
            _after_locks(lambda change=change: _come_back(change.name, quiet, (change.location, change.room)))


def _come_back(name: str, quiet: bool, where: Tuple[str, str]) -> None:
    """``where`` its family stood, else as belonging.place_unplaced_characters does it at a start."""
    from app.core.belonging import needs_placing, place_where_they_belong
    from app.core.variant_base import carried
    from app.core.variant_characters import place_quietly
    try:
        if where[0] and needs_placing(name):
            place_quietly(name, where)
        if needs_placing(name):
            (place_quietly if quiet or carried("character", name) else place_where_they_belong)(name)
    except Exception as e:  # noqa: BLE001 — the row counts; the next start looks again
        logger.warning("%s is back and could not be placed: %s", name, e, exc_info=True)


def _release_players(name: str) -> None:
    """Nobody controls ``name`` any more; the user is a spectator until taking over somebody else."""
    from app.core import sync_topics
    from app.core.keyed_lock import keyed_lock
    from app.core.users import get_user_by_id, list_users, update_user
    from app.models.account import get_user_profile, save_user_profile
    gone = {"active_character": "", "current_character": ""}

    def controls(settings: Dict[str, Any]) -> bool:
        return name in (settings.get("active_character"), settings.get("current_character"))
    released = []
    with keyed_lock("avatar_state", name):
        for user_id in [str(u.get("id") or "") for u in list_users()]:
            with keyed_lock("user_settings", user_id):
                settings = dict((get_user_by_id(user_id) or {}).get("settings") or {})
                if controls(settings):
                    update_user(user_id, settings={**settings, **gone, "avatar_released": True})
                    released.append(user_id)
        account = get_user_profile()
        if controls(account):
            save_user_profile({**account, **gone})
    for user_id in released:
        sync_topics.rebind_user(user_id)


def _hand_players_on(name: str) -> None:
    from app.core.linked_characters import _switch_avatars, present_member
    present = present_member(name)
    if present:
        _switch_avatars(name, present)


def _drop_seat(name: str) -> None:
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        held = [k for k in ("place", "_offmap_return_location", "_offmap_return_room") if profile.get(k)]
        if held:
            for key in held:
                profile.pop(key)
            save_character_profile(name, profile)


def _leave(change: Change) -> None:
    """Out of everything that assumes a present character, like ``npc_pool.pool_npc``. The row is retired or dormant already: a step
    that fails leaves something lying about, never an active character. Who played one that is dormant now plays the member of its family that stands."""
    from app.core import npc_pool
    from app.core.interaction_engine import clear_invites_for
    from app.core.linked_characters import _publish_presence
    from app.models.character import _interrupt_prop_action, _notify_prop_presence
    name = change.name
    for step in (lambda: _interrupt_prop_action(name, "pooled"), lambda: npc_pool._end_party(name),
                 lambda: npc_pool._end_journey(name), lambda: npc_pool._end_interaction(name),
                 lambda: clear_invites_for(name), lambda: _drop_seat(name), lambda: _hand_players_on(name) if change.what == "dormant" else _release_players(name),
                 lambda: _notify_prop_presence(change.location, change.room),
                 lambda: _publish_presence(name, change.location, "", "")):
        try:
            step()
        except Exception as e:  # noqa: BLE001
            logger.warning("%s leaves the world: a step failed: %s", name, e, exc_info=True)


def settle(name: str) -> str:
    """Make the status of ``name`` (and of the bodies it leads) fit its age: "" | "retired" | "restored"."""
    if not is_variant():
        return ""
    from app.core.db import transaction
    with transaction() as conn:
        changes = settle_on(conn, name)
    finish(changes)
    return next((c.what for c in changes if c.name == name), "")


def settle_all() -> Dict[str, str]:
    """``settle`` for every row, at boot. An error is raised: a server that could not check does not start."""
    if not is_variant():
        return {}
    from app.core.db import transaction
    with transaction() as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM characters ORDER BY name").fetchall()]
        read_scope.clear()
        changes = [c for c in (_settle_row(conn, name) for name in names) if c]
    read_scope.clear()
    finish(changes, place=False)        # the start does that for the whole roster, once the world is loaded
    return {c.name: c.what for c in changes}


# --- asking -------------------------------------------------------------------------------------------------------------

def is_retired(name: str) -> bool:
    """Whether the row says retired. For rosters and places; an entry that lets somebody act asks ``require_active``."""
    if not name or not is_variant():
        return False
    from app.core.db import get_connection
    row = get_connection().execute("SELECT status FROM characters WHERE name=?", (name,)).fetchone()
    return bool(row) and row[0] == RETIRED_STATUS


def retired() -> List[Dict[str, str]]:
    """Every retired character with the reason, by name."""
    if not is_variant():
        return []
    from app.core.db import get_connection
    rows = get_connection().execute("SELECT name FROM characters WHERE status=? ORDER BY name", (RETIRED_STATUS,)).fetchall()
    return [{"name": r[0], "reason": status_reason(r[0])} for r in rows if _is_real_character(r[0])]


def inactive_reason(name: str) -> str:
    """Why ``name`` may not act, speak or be shown, "" when it may. It is judged again: the status alone would trust
    whoever wrote it. A name without a row (an item, the storyteller) is no character."""
    if not name:
        return ""
    try:
        if not is_variant() or not _is_real_character(name):
            return ""
    except StorageNotInitialised:
        return ""           # a tool without any world: no characters
    from app.core.db import get_connection
    row = get_connection().execute("SELECT status FROM characters WHERE name=?", (name,)).fetchone()
    if row is None:
        return ""
    return status_reason(name) or ("not checked again yet" if row[0] == RETIRED_STATUS else "")


def require_active(name: str, error: type = CharacterRetired) -> None:
    """Raise ``CharacterRetired`` (409) for a character that is not active in this variant."""
    reason = inactive_reason(name)
    if reason:
        raise error.about(name, reason)


def active_character(character_name: str) -> None:
    """For a route that starts something for the character in its path (``dependencies=[Depends(active_character)]``): 409
    before anything of the route runs, whatever it does with errors."""
    require_active(character_name)


def characters_in(values: Any) -> Set[str]:
    """The characters in whose folders the files lie that ``values`` (the parameters of a render) name, links resolved."""
    from app.models.character import get_user_characters_dir
    root = get_user_characters_dir().resolve()
    found: Set[str] = set()

    def look(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                look(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                look(item)
        elif isinstance(value, Path) or isinstance(value, str) and ("/" in value or "\\" in value) and len(value) < 4096:
            try:
                found.add(Path(value).resolve().relative_to(root).parts[0])
            except (ValueError, OSError, IndexError, RuntimeError):
                pass        # no path, or one that lies elsewhere
    look(values)
    return found


def needs_active(start: Callable) -> Callable:
    """``require_active`` in front of a function whose first argument is the character (``character_name``)."""
    @wraps(start)
    def guarded(character_name, *args, **kwargs):
        require_active(character_name)
        return start(character_name, *args, **kwargs)
    return guarded
