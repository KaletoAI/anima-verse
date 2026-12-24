"""Which characters of the base come into this variant: an admin releases them one by one.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md. The answers are the rows of ``variant_characters``; who has none waits:

    waiting     in the base, and in this world nothing says so but the page
    released    comes with the next sync, as long as the base vouches for it (variant_plan.blocks)
    arrived     came, and follows the base
    excluded    an admin does not want it
    own         came once, was deleted in the base and belongs to this world now

* **Only an admin releases.** Nothing in the program calls :func:`release` but the route for it, no automatic and no tool.
* **Blocked**: an arrived character nobody vouches for any more is retired (core.variant_gate) and never deleted: the base refuses or deleted it,
  its leader is not released, or its release was taken back. Its bodies answer for it. The sync notes what the base says (:func:`note_blocks`);
  what an admin takes back counts at once.
* **The age follows the base**: nobody else changes that of an arrived character (:func:`age_in_base`, variant_gate.refuses_change). So nobody links it
  to another leader (:func:`may_follow`), and nobody makes a new one of its name, also after it was deleted here (:func:`holds_name`). Excluded, its
  name is free: whoever is made under it belongs to this world (:func:`free_name`).
* **Going on as one of this world takes an age from the admin** (:func:`continue_as_own`), never the one that came from the base: nobody vouches for that any more.

A release writes nothing but its row: what comes, comes with a sync. Of one that was deleted here it forgets what the base said, and the next sync brings
it like a new one.
"""
import json
from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import variant, variant_age, variant_gate, variant_plan
from app.core.build_names import Refusal
from app.core.character_name import name_key
from app.core.db import get_connection, transaction
from app.core.i18n import t
from app.core.timeutils import utc_now_iso
from app.core.variant_apply import OF_A_FIGURE
from app.core.variant_paths import check_characters
from app.core.variant_plan import GONE, LEADER_DELETED, LEADER_WAITS

RELEASED, EXCLUDED, OWN = "released", "excluded", "own"
#: What an admin decided about one that is here; a sync does not end these. The last one: by undoing the sync that brought it.
TAKEN_BACK, IS_EXCLUDED, UNDONE = "its release was taken back", "it is excluded", "release undone"
#: The base deleted it, and has somebody of that name now: this one again or another one, nobody can tell. So that ended the release, like the ones above.
AGAIN = "in the base again: release it again"
_ENDED = (TAKEN_BACK, UNDONE, GONE, AGAIN)
#: It is here, and what it brings along is not (core.variant_characters).
ARRIVING = "it is still arriving"
#: Released, and meanwhile somebody here got that name.
NAME_TAKEN = "this world has a character of that name"
#: An age an admin may enter: old enough for every being of a fantasy world, and no endless number.
MOST_YEARS = 100_000
#: What is said about an export of an older format, here and by a sync.
OLDER_EXPORT = "The build export of the base was written by an older version of the program. Write a new one there."


class NotReleasable(Refusal):
    """What an admin asked for a character cannot be done."""

    def said(self, lang: str) -> str:
        """In the reader's language, with the reason in it."""
        return t(self.template, lang).format(**{k: t(v, lang) if k == "reason" else v for k, v in self.params.items()})


class UnknownCharacter(NotReleasable):
    """Neither this world nor the base has anybody of that name."""


class Row(NamedTuple):
    state: str
    blocked: str
    arrived: bool
    arriving: bool = False

    @property
    def reason(self) -> str:
        """Why it is retired although its age is accepted."""
        return self.blocked or (ARRIVING if self.arriving else "")


# --- reading -----------------------------------------------------------------------------------------------------------

def _rows() -> Dict[str, Row]:
    return {name: Row(state, blocked, bool(arrived), bool(arriving)) for name, state, blocked, arrived, arriving in
            get_connection().execute("SELECT name, state, blocked, arrived, equipment<>'' FROM variant_characters ORDER BY name").fetchall()}


def _is_released(row: Optional[Row]) -> bool:
    return row is not None and row.state == RELEASED and row.blocked not in _ENDED


def released() -> Set[str]:
    """Whom an admin wants here, vouched for or not."""
    return {name for name, row in _rows().items() if _is_released(row)}


def coming() -> Dict[str, str]:
    """The released ones a sync takes, and when an admin decided so: not one whose name somebody else has here since."""
    wanted = released() - set(name_taken())
    return {name: decided for name, decided in get_connection().execute("SELECT name, decided_at FROM variant_characters").fetchall() if name in wanted}


def name_taken() -> List[str]:
    rows, here = _rows(), None
    out = []
    for name, row in rows.items():
        if _is_released(row) and not row.arrived:
            here = _here() if here is None else here
            if name_key(name) in here:
                out.append(name)
    return out


def deleted_here() -> Set[str]:
    """Who came from the base and was deleted in this world."""
    return {name for name, in get_connection().execute("SELECT v.name FROM variant_characters v LEFT JOIN characters c ON c.name = v.name "
                                                       "WHERE v.arrived AND v.state<>'own' AND c.name IS NULL").fetchall()}


def blocked() -> List[Dict[str, str]]:
    """The characters of the base that are here and retired for another reason than their age, with it."""
    away = deleted_here()
    return [{"name": name, "reason": row.reason} for name, row in _rows().items() if row.arrived and row.state != OWN and row.reason and name not in away]


def missing() -> Dict[str, List[Dict[str, str]]]:
    """What characters that are here brought along and did not get, because this world does not have it: {what, id} by name. Until :func:`seen`."""
    return {name: json.loads(left) for name, left in get_connection().execute(
        "SELECT v.name, v.missing FROM variant_characters v JOIN characters c ON c.name = v.name WHERE v.missing<>'' ORDER BY v.name").fetchall()}


def seen(name: str) -> None:
    """An admin knows what is :func:`missing` with this one."""
    with transaction() as conn:
        conn.execute("UPDATE variant_characters SET missing='' WHERE name=?", (name,))


def arrived() -> Set[str]:
    """Who came from the base and still belongs to it."""
    return {name for name, row in _rows().items() if row.arrived and row.state != OWN}


def _in_base(name: str, field: str) -> Any:
    row = get_connection().execute("SELECT value FROM variant_base WHERE kind='character' AND object_id=? AND field=?", (name, field)).fetchone()
    return json.loads(row[0]) if row else None


def _leader_in_base(name: str) -> str:
    return variant_gate.leader_in(_in_base(name, "#links") or {})


def _leaders(name: str) -> Set[str]:
    """Whose body it is: here, and in the base."""
    return {variant_gate.leader_in(variant_gate.stored_profile(name) or {}), _leader_in_base(name)} - {""}


def bodies_in_base(leader: str) -> List[str]:
    """The characters the base links to this one, by name."""
    found = get_connection().execute("SELECT object_id, value FROM variant_base WHERE kind='character' AND field='#links' ORDER BY object_id").fetchall()
    return [name for name, value in found if variant_gate.leader_in(json.loads(value)) == leader]


def block_of(name: str) -> str:
    """Why nobody vouches for this character any more, "" when there is no such reason. A body answers for its leader here and for the one
    the base gives it, which has to be released too: one that is of this world by now does not vouch for it."""
    rows = _rows()
    if not rows:
        return ""

    def said(who: str) -> str:
        row = rows.get(who)
        return row.reason if row is not None and row.arrived and row.state != OWN else ""

    found = said(name) or next(filter(None, map(said, sorted(_leaders(name)))), "")
    if found or name not in rows or not rows[name].arrived or rows[name].state == OWN:
        return found
    leader = _leader_in_base(name)
    return LEADER_WAITS if leader and not _is_released(rows.get(leader)) else ""


def age_in_base(name: str) -> Any:
    """The age an arrived character has in the base, a body that of its leader; None for everybody else."""
    if name not in arrived():
        return None
    age, leader = _in_base(name, "age"), _leader_in_base(name)
    return _in_base(leader, "age") if age is None and leader else age


def may_follow(name: str, leader: str) -> bool:
    """Whether this one may be linked to that one here: a character of the base only to the leader it has there."""
    return name not in arrived() or _leader_in_base(name) == leader


def holds_name(name: str) -> bool:
    """Whether a character that came from the base has this name, and no admin excluded it. It does not have to be here any more."""
    return any(row.arrived and row.state == RELEASED and name_key(who) == name_key(name) for who, row in _rows().items())


def _forget_base(conn: Any, name: str) -> None:
    conn.execute("DELETE FROM variant_base WHERE kind IN ('character', ?) AND object_id=?", (OF_A_FIGURE, name))


def free_name(conn: Any, name: str) -> None:
    """A new character of this name was made, and belongs to this world: nothing here speaks of the excluded one any more, unless that is still here
    under a name of other letters. What the old one had not got yet is for nobody any more, also when that had gone on as one of this world. In the
    transaction that makes it."""
    for who, row in _rows().items():
        if row.state in (EXCLUDED, OWN) and row.arrived and name_key(who) == name_key(name) and (who == name or variant_gate.stored_profile(who) is None):
            conn.execute("UPDATE variant_characters SET equipment='', missing='' WHERE name=?", (who,))
            if row.state == EXCLUDED:
                conn.execute("UPDATE variant_characters SET arrived=0, blocked='' WHERE name=?", (who,))
                _forget_base(conn, who)


def _manifest() -> Dict[str, Any]:
    """The export of the base as it is now. NotReleasable when there is none to be read."""
    from app.core import build_export
    link = variant.link()
    if link is None:
        raise NotReleasable("This world is no variant.")
    try:
        manifest = build_export.read_current(link.base)
        if manifest is not None:
            if not isinstance(manifest.get("characters"), list):
                raise ValueError("it names no characters")
            check_characters(manifest)
    except build_export.OlderFormat as e:
        raise NotReleasable(OLDER_EXPORT) from e
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise NotReleasable("The build export of the base cannot be read: {error}", error=str(e)) from e
    if manifest is None:
        raise NotReleasable("The base has no build export at {path}.", path=str(link.base))
    if manifest.get("world_id") != link.base_id:
        raise NotReleasable("At {path} lies another world than the base of this variant.", path=str(link.base))
    return manifest


def _entries(manifest: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    return {entry["name"]: entry for entry in manifest["characters"]}


def _here() -> Dict[str, str]:
    """Every character of this world, by :func:`character_name.name_key`."""
    return {name_key(name): name for name, in get_connection().execute("SELECT name FROM characters").fetchall()}


def _why_not(name: str, manifest: Mapping[str, Any], rows: Mapping[str, Row], here: Mapping[str, str]) -> Optional[NotReleasable]:
    """What stands in the way of a release, None when nothing does."""
    row, entry = rows.get(name), _entries(manifest).get(name)
    if row is not None and row.state == EXCLUDED:
        return NotReleasable("{name} is excluded. Take that back first.", name=name)
    if row is not None and row.state == OWN:
        return NotReleasable("{name} belongs to this world and does not follow the base any more.", name=name)
    if entry is None:
        return NotReleasable("{name} is not in the build export of the base.", name=name)
    reason = variant_plan.refusals(manifest)[name]
    if reason:
        return NotReleasable("{name} cannot be released: {reason}.", name=name, reason=reason)
    leader = entry["linked_to"]
    if leader and not _is_released(rows.get(leader)):
        return NotReleasable("{name} is another body of {leader}. Release {leader} first.", name=name, leader=leader)
    if leader and rows[leader].arrived and here.get(name_key(leader)) != leader:
        return NotReleasable("{name} is another body of {leader}, who was deleted here. Bring back {leader} first.", name=name, leader=leader)
    arrived_here = row is not None and row.arrived and here.get(name_key(name)) == name
    others = {**here, **{name_key(other): other for other, one in rows.items() if one.state == RELEASED and other != name}}
    if name_key(name) in others and not arrived_here:
        return NotReleasable("This world has a character of its own called {name}.", name=others[name_key(name)])
    return None


def listed() -> List[Dict[str, Any]]:
    """Every character the base names and every one an admin decided about, by name: ``{name, state, refusal, blocked, linked_to, body_of, secrets,
    can_release, why_not, missing, here, came, in_base}``. ``refusal``: why the base does not accept it. ``blocked``: why nobody vouches for a released one, also when the next sync finds that out.
    ``linked_to``: its leader in the base; ``body_of``: that of the base's one here, in this world. ``why_not``: the NotReleasable a release would end with, or None; also when it is released already. ``here``: whether
    this world has a character of that name; ``came``: whether that is the base's one, or was until an admin kept it as one of this world; ``in_base``:
    whether the base names it."""
    rows, here = _rows(), _here()
    manifest: Dict[str, Any] = {"characters": []}
    problem: Optional[NotReleasable] = None
    try:
        manifest = _manifest()
    except NotReleasable as e:
        problem = e
    taken, left, away = name_taken(), missing(), deleted_here()
    entries, refusals = _entries(manifest), variant_plan.refusals(manifest)
    blocks = dict(variant_plan.blocks(manifest, {name for name, row in rows.items() if _is_released(row)})) if problem is None else {}
    out = []
    for name in sorted({*entries, *rows}):
        row, entry = rows.get(name), entries.get(name) or {}
        reason = (row.reason if row else "") or (NAME_TAKEN if name in taken else "") or blocks.get(name, "")
        if reason == GONE and entry:
            reason = AGAIN
        if name in away:
            reason = ""         # nobody is here who could be retired
        elif not reason and _is_released(row) and entry.get("linked_to") in away:
            reason = LEADER_DELETED
        state = "waiting" if row is None else "arrived" if row.state == RELEASED and row.arrived else row.state
        why_not = problem or _why_not(name, manifest, rows, here)
        is_here = here.get(name_key(name)) == name
        came = is_here and row is not None and row.arrived
        out.append({"name": name, "state": state, "refusal": refusals.get(name, ""), "blocked": reason,
                    "linked_to": entry.get("linked_to") or "", "body_of": variant_gate.leader_in(variant_gate.stored_profile(name) or {}) if came else "", "secrets": entry.get("secrets") or 0,
                    "can_release": why_not is None and (not _is_released(row) or state == "arrived" and not came), "why_not": why_not, "missing": left.get(name, []),
                    "here": is_here, "came": came, "in_base": name in entries})
    return out


def undecided(manifest: Mapping[str, Any]) -> List[str]:
    """Who could be released, and no admin has decided about. Of the export only the characters are read."""
    rows, here = _rows(), _here()
    return [name for name in _entries(manifest) if name not in rows and _why_not(name, manifest, rows, here) is None]


def check_known(name: str) -> None:
    """UnknownCharacter when neither this world nor the base has this one."""
    if name not in _rows() and _here().get(name_key(name)) != name and name not in _entries(_manifest()):
        raise UnknownCharacter("There is no character called {name}, neither in this world nor in the base.", name=name)


# --- deciding ----------------------------------------------------------------------------------------------------------

def _decide(name: str, state: Optional[str], *, blocked: str = "", forget_base: bool = False, anew: bool = False, age: Optional[int] = None,
            waited: Iterable[str] = ()) -> None:
    """Write the row, None for no row, and let the character follow it at once: retired or back, with its bodies. ``anew``: as if it had never come.
    ``age``: what it is from now on, NotReleasable when its profile cannot take that; the caller holds the lock of its profile. ``waited``: whom nothing but its release was missing."""
    with transaction() as conn:
        if state is None:
            conn.execute("DELETE FROM variant_characters WHERE name=?", (name,))
        else:
            conn.execute("INSERT INTO variant_characters (name, state, blocked, decided_at) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                         "state=excluded.state, blocked=excluded.blocked, decided_at=excluded.decided_at", (name, state, blocked, utc_now_iso("microseconds")))
        if anew:
            conn.execute("UPDATE variant_characters SET arrived=0, equipment='', missing='' WHERE name=?", (name,))
        if age is not None:
            written = conn.execute("UPDATE characters SET profile_json=json_set(profile_json, '$.age', json(?)), updated_at=? "
                                   "WHERE name=? AND CASE WHEN json_valid(profile_json) THEN json_type(profile_json)='object' END", (str(age), utc_now_iso(), name))
            if written.rowcount != 1:       # nothing of this counts
                raise NotReleasable("{name} cannot go on as one of this world: {reason}.", name=name, reason=variant_age.UNREADABLE)
        if forget_base or anew:
            _forget_base(conn, name)
        conn.executemany("UPDATE variant_characters SET blocked='' WHERE name=?", [(other,) for other in waited])
        changes = [change for one in (name, *waited) for change in variant_gate.settle_on(conn, one)]
        changes += variant_gate.one_stands(conn, [other for one in (name, *waited) for other in variant_gate.family_on(conn, one)], changes)
    variant_gate.finish(changes, quiet=True)


def release(name: str) -> None:
    """Let a character of the base come with the next sync, or let one that is here back whose release was taken back. One that came and was deleted here
    comes like a new one, with what it brings along. Its bodies come back with it, also those of which a sync has noted that they wait for it. For a route an admin calls, and for nothing else. Nothing happens when it is released already."""
    rows, here = _rows(), _here()
    row = rows.get(name)
    deleted = row is not None and row.arrived and here.get(name_key(name)) != name
    if _is_released(row) and not deleted:
        return
    manifest = _manifest()
    problem = _why_not(name, manifest, rows, here)
    if problem is not None:
        raise problem
    refusals = variant_plan.refusals(manifest)
    waited = [other for other, entry in _entries(manifest).items() if not refusals[other] and entry["linked_to"] == name and other in rows and rows[other].blocked == LEADER_WAITS]
    _decide(name, RELEASED, anew=deleted, waited=waited)
    if row is not None and row.arrived and not deleted:
        _back_in_the_world(name)


def _back_in_the_world(name: str) -> None:
    """A retired one stands nowhere, and nor do its bodies: put who is active now where they belong."""
    from app.core.variant_characters import place
    for one in variant_gate.family_on(get_connection(), name):
        place(one)


def withdraw(name: str) -> None:
    """Take a release back. One that has not come yet waits again, one that is here is retired."""
    row = _rows().get(name)
    if not _is_released(row):
        raise NotReleasable("{name} is not released.", name=name)
    _decide(name, RELEASED if row.arrived else None, blocked=TAKEN_BACK if row.arrived else "")


def exclude(name: str) -> None:
    """Never offer this one again; one that is here is retired."""
    row = _rows().get(name)
    if row is not None and row.state == OWN:
        raise NotReleasable("{name} belongs to this world and does not follow the base any more.", name=name)
    if row is None and name not in _entries(_manifest()):
        raise NotReleasable("{name} is not in the build export of the base.", name=name)
    _decide(name, EXCLUDED, blocked=IS_EXCLUDED if row is not None and row.arrived else "")


def include(name: str) -> None:
    """Take an exclusion back: it waits for a release again, and one that is here stays retired until then."""
    row = _rows().get(name)
    if row is None or row.state != EXCLUDED:
        raise NotReleasable("{name} is not excluded.", name=name)
    _decide(name, RELEASED if row.arrived else None, blocked=TAKEN_BACK if row.arrived else "")


def _own_age(name: str, age: Any) -> int:
    """The age an admin gives for one that goes on as one of this world. NotReleasable when it is not accepted (core.variant_age), no whole number or more than MOST_YEARS."""
    years = variant_age.years_of(age)
    reason = variant_age.refusal({"age": age}) or ("" if years == int(years) else variant_age.NOT_PLAIN)
    if reason:
        raise NotReleasable(variant_gate.AGE_REFUSED_TEXT, name=name, reason=reason)
    if years > MOST_YEARS:
        raise NotReleasable("{name} cannot be older than {most} years in this world.", name=name, most=MOST_YEARS)
    return int(years)


def continue_as_own(name: str, age: Any = None) -> None:
    """Keep a character the base deleted as one of this world, and put it where it belongs: it follows nobody any more. So nobody vouches for the age it
    came with, and the admin says which one it has. Only one that is linked here goes on with its leader, and has the age of that one."""
    from app.core.keyed_lock import keyed_lock
    from app.core.variant_characters import refresh
    row = _rows().get(name)
    if row is None or not row.arrived or row.state == OWN or variant_gate.stored_profile(name) is None:
        raise NotReleasable("{name} did not come from the base.", name=name)
    if name in _entries(_manifest()):
        raise NotReleasable("{name} is still in the base. Only a character that was deleted there can go on as one of this world.", name=name)
    with keyed_lock("character_profile", name):
        leader = variant_gate.leader_in(variant_gate.stored_profile(name) or {})
        if leader and age is not None:
            raise NotReleasable("{name} is another body of {leader} and has the age of that one.", name=name, leader=leader)
        _decide(name, OWN, forget_base=True, age=None if leader else _own_age(name, age))
    refresh([name], ())
    _back_in_the_world(name)


# --- what a sync finds out ---------------------------------------------------------------------------------------------

def note_blocks(conn: Any, blocked: Iterable[Tuple[str, str]], named: AbstractSet[str]) -> None:
    """Write down for whom the base does not vouch (variant_plan.Plan.blocked) and end the blocks of all others, except what an admin took back. ``named``: everybody the export names.
    A deletion there ends the release: one that is here stays retired until an admin releases it anew, whoever has its name there later, and one that has not come
    waits for a decision like everybody else. Runs in the transaction of a sync, after its rows; the caller settles who came from the base
    (variant_gate.settle_on)."""
    said, rows = dict(blocked), _rows()
    conn.executemany("DELETE FROM variant_characters WHERE name=?", [
        (name,) for name, row in rows.items() if _is_released(row) and not row.arrived and name not in named])

    def says(name: str, row: Row) -> str:
        if row.blocked in (GONE, AGAIN):
            return AGAIN if name in named else GONE
        return said.get(name, "") if _is_released(row) else row.blocked

    changed = {name: now for name, row in _rows().items() if row.state == RELEASED and row.arrived and (now := says(name, row)) != row.blocked}
    conn.executemany("UPDATE variant_characters SET blocked=? WHERE name=?", [(now, name) for name, now in changed.items()])


def released_here() -> Set[str]:
    """Who came and is released, no decision since."""
    return {name for name, row in _rows().items() if _is_released(row) and row.arrived}


def undone(conn: Any, names: Iterable[str]) -> List[str]:
    """The sync that brought these is taken back, in the transaction that does it: they stay, retired, and their release is gone. Not of one an admin has
    decided something else about since. Whose row says something else now is the answer: the caller settles them."""
    here = released_here()
    changed = [name for name in names if name in here]
    conn.executemany("UPDATE variant_characters SET blocked=? WHERE name=?", [(UNDONE, name) for name in changed])
    return changed
