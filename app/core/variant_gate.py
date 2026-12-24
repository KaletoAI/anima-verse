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
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set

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
#: A refusal of ``refuses_change`` that is not about being an adult, and what it says.
AGE_FOLLOWS = "the age follows the base"
AGE_FOLLOWS_TEXT = "The age of {name} follows the base and cannot be changed in this world."


class _Reasoned(Exception):
    """An error about one character that a route can say in the reader's language."""
    template = "{name}: {reason}"

    @classmethod
    def about(cls, name: str, reason: str) -> "_Reasoned":
        template = AGE_FOLLOWS_TEXT if reason == AGE_FOLLOWS else cls.template
        error = cls(template.format(name=name, reason=reason))
        error.name, error.reason, error.template = name, reason, template
        return error

    def said(self, lang: str) -> str:
        return t(self.template, lang).format(name=self.name, reason=t(self.reason, lang))


class AgeRefused(_Reasoned, ValueError):
    """A write that would leave a character without an accepted age (HTTP 422)."""
    template = AGE_REFUSED_TEXT


class CharacterRetired(_Reasoned, RuntimeError):
    """The character is not active in this world (HTTP 409)."""
    template = RETIRED_TEXT


class Change(NamedTuple):
    """What a settle did to one row, for the follow-ups after the commit."""
    name: str
    what: str           # "retired" | "restored"
    location: str
    room: str


# --- may this be written? -----------------------------------------------------------------------------------------------

def _linked_to(profile: Dict[str, Any]) -> str:
    return str(profile.get("linked_to") or "").strip()


def _verdict(stored: Dict[str, Any]) -> str:
    """The refusal of a profile as it is stored: a body is judged by the age it states itself, then by its leader."""
    leader = _linked_to(stored)
    if leader:
        return variant_age.own_refusal(stored) or variant_age.refusal_of(leader)
    return variant_age.refusal(stored)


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
    """Whether this gives a character that came from the base another age than it has there."""
    if not old or old.get("age") == profile.get("age"):
        return False
    from app.core.variant_release import age_in_base
    age = age_in_base(name)
    return age is not None and variant_age.years_of(profile.get("age")) != variant_age.years_of(age)


def refuses_change(name: str, old: Optional[Dict[str, Any]], profile: Dict[str, Any]) -> str:
    """Why ``profile`` must not replace the stored profile ``old`` of ``name`` (None = a new character), "" when it may.

    Refused: a given age that is not accepted, every way to take the accepted age from a character that has one, and
    linking as a way back in: neither side may be refused, and a refused body does not get its leader's age by leaving
    it; and another age than the base's for one that came from there. Not refused: a new character without an age, and a retired one saved with the age it has; both stay retired.
    """
    if not is_variant():
        return ""
    old_leader = _linked_to(old) if old else ""
    leader = _linked_to(profile)
    if leader and leader == old_leader:
        return ""           # a body's age is not written: this changes nothing about it (own_refused_age)
    if leader:
        if old is None:
            return variant_age.own_refusal(profile)     # a refused leader retires the new body, see settle_on
        return _verdict(old) or variant_age.refusal_of(leader)
    reason = variant_age.refusal(profile)
    if not reason:
        own = variant_age.own_refusal(old) if old_leader else ""
        if own and profile.get("age") == (stored_profile(old_leader) or {}).get("age"):
            return own
        return AGE_FOLLOWS if _leaves_the_base(name, old, profile) else ""
    if old and not _verdict(old):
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
    return stored.get("age") if _linked_to(stored) and variant_age.own_refusal(stored) else None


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
        "THEN json_extract(profile_json, '$.linked_to') END = ? ORDER BY name", (name,)).fetchall()]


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
    """Settle ``name`` and the bodies it leads on ``conn``, inside the writer's transaction. The caller hands the
    result to ``finish`` after its commit."""
    if not is_variant():
        return []
    read_scope.clear()      # judged is what this transaction has written
    try:
        return [c for c in (_settle_row(conn, who) for who in [name, *_bodies_on(conn, name)]) if c]
    finally:
        read_scope.clear()


def status_on(conn, name: str) -> Optional[str]:
    """The stored status before a profile save, None for a new row. Outside a variant nobody asks."""
    if not is_variant():
        return ""
    row = conn.execute("SELECT COALESCE(status,'') FROM characters WHERE name=?", (name,)).fetchone()
    return row[0] if row else None


def settle_saved(conn, name: str, profile: Dict[str, Any], status: Optional[str]) -> List[Change]:
    """``settle_on`` for the hot path, the profile save: a character that was active and still has an accepted age, or
    still follows the same leader and states no refused age itself, needs no query. ``status`` is that of ``status_on`` before the write."""
    if not is_variant():
        return []
    if status is not None and status != RETIRED_STATUS:
        from app.core.linked_characters import leader_of
        leader = _linked_to(profile)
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


def finish(changes: List[Change]) -> None:
    """What a settle has to do outside its transaction, once this thread holds no lock any more."""
    if not changes:
        return
    from app.core.keyed_lock import _after_locks
    for change in changes:
        if change.what == "retired":
            _after_locks(lambda change=change: _leave(change))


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
    """Out of everything that assumes a present character, like ``npc_pool.pool_npc``. The row is retired already: a step
    that fails leaves something lying about, never an active character."""
    from app.core import npc_pool
    from app.core.interaction_engine import clear_invites_for
    from app.core.linked_characters import _publish_presence
    from app.models.character import _interrupt_prop_action, _notify_prop_presence
    name = change.name
    for step in (lambda: _interrupt_prop_action(name, "pooled"), lambda: npc_pool._end_party(name),
                 lambda: npc_pool._end_journey(name), lambda: npc_pool._end_interaction(name),
                 lambda: clear_invites_for(name), lambda: _drop_seat(name), lambda: _release_players(name),
                 lambda: _notify_prop_presence(change.location, change.room),
                 lambda: _publish_presence(name, change.location, "", "")):
        try:
            step()
        except Exception as e:  # noqa: BLE001
            logger.warning("Retiring %s: a step failed: %s", name, e, exc_info=True)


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
    finish(changes)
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
