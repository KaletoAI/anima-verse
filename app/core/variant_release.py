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
* **The age follows the base**: nobody else changes that of an arrived character (:func:`age_in_base`, variant_gate.refuses_change).

A release writes nothing but its row: what comes, comes with a sync.
"""
import json
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import variant, variant_gate, variant_plan
from app.core.build_names import Refusal
from app.core.db import get_connection, transaction
from app.core.i18n import t
from app.core.timeutils import utc_now_iso

RELEASED, EXCLUDED, OWN = "released", "excluded", "own"
#: What an admin decided about one that is here; a sync does not end these.
TAKEN_BACK, IS_EXCLUDED = "its release was taken back", "it is excluded"


class NotReleasable(Refusal):
    """What an admin asked for a character cannot be done."""

    def said(self, lang: str) -> str:
        """In the reader's language, with the reason in it."""
        return t(self.template, lang).format(**{k: t(v, lang) if k == "reason" else v for k, v in self.params.items()})


class Row(NamedTuple):
    state: str
    blocked: str
    arrived: bool


# --- reading -----------------------------------------------------------------------------------------------------------

def _rows() -> Dict[str, Row]:
    return {name: Row(state, blocked, bool(arrived)) for name, state, blocked, arrived in
            get_connection().execute("SELECT name, state, blocked, arrived FROM variant_characters ORDER BY name").fetchall()}


def _is_released(row: Optional[Row]) -> bool:
    return row is not None and row.state == RELEASED and row.blocked != TAKEN_BACK


def released() -> Set[str]:
    """Whom an admin wants here, vouched for or not."""
    return {name for name, row in _rows().items() if _is_released(row)}


def arrived() -> Set[str]:
    """Who came from the base and still belongs to it."""
    return {name for name, row in _rows().items() if row.arrived and row.state != OWN}


def _in_base(name: str, field: str) -> Any:
    row = get_connection().execute("SELECT value FROM variant_base WHERE kind='character' AND object_id=? AND field=?", (name, field)).fetchone()
    return json.loads(row[0]) if row else None


def _leaders(name: str) -> Set[str]:
    """Whose body it is: here, and in the base."""
    return {str(leader) for leader in ((variant_gate.stored_profile(name) or {}).get("linked_to"), (_in_base(name, "#links") or {}).get("linked_to")) if leader}


def block_of(name: str) -> str:
    """Why nobody vouches for this character any more, "" when there is no such reason. A body answers for its leader."""
    blocked = {who: row.blocked for who, row in _rows().items() if row.arrived and row.blocked and row.state != OWN}
    if not blocked:
        return ""
    return blocked.get(name) or next((blocked[leader] for leader in sorted(_leaders(name)) if leader in blocked), "")


def age_in_base(name: str) -> Any:
    """The age an arrived character has in the base, a body that of its leader; None for everybody else."""
    if name not in arrived():
        return None
    age = _in_base(name, "age")
    leader = (_in_base(name, "#links") or {}).get("linked_to")
    return _in_base(str(leader), "age") if age is None and leader else age


def _manifest() -> Dict[str, Any]:
    """The export of the base as it is now. NotReleasable when there is none to be read."""
    from app.core import build_export
    link = variant.link()
    if link is None:
        raise NotReleasable("This world is no variant.")
    try:
        manifest = build_export.read_current(link.base)
        if manifest is not None and not isinstance(manifest.get("characters"), list):
            raise ValueError("it names no characters")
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
    """Every character of this world, by its casefolded name."""
    return {name.casefold(): name for name, in get_connection().execute("SELECT name FROM characters").fetchall()}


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
    if entry["linked_to"] and not _is_released(rows.get(entry["linked_to"])):
        return NotReleasable("{name} is another body of {leader}. Release {leader} first.", name=name, leader=entry["linked_to"])
    others = {**here, **{other.casefold(): other for other, one in rows.items() if one.state == RELEASED and other != name}}
    if name.casefold() in others and not (row is not None and row.arrived):
        return NotReleasable("This world has a character of its own called {name}.", name=others[name.casefold()])
    return None


def listed() -> List[Dict[str, Any]]:
    """Every character the base names and every one an admin decided about, by name: ``{name, state, refusal, blocked, linked_to, secrets, can_release,
    why_not}``. ``refusal``: why the base does not accept it. ``blocked``: why nobody vouches for a released one, also when the next sync finds that out.
    ``why_not``: the NotReleasable a release would end with, or None; also when it is released already."""
    rows, here = _rows(), _here()
    manifest: Dict[str, Any] = {"characters": []}
    problem: Optional[NotReleasable] = None
    try:
        manifest = _manifest()
    except NotReleasable as e:
        problem = e
    entries, refusals = _entries(manifest), variant_plan.refusals(manifest)
    blocks = dict(variant_plan.blocks(manifest, {name for name, row in rows.items() if _is_released(row)})) if problem is None else {}
    out = []
    for name in sorted({*entries, *rows}):
        row, entry = rows.get(name), entries.get(name) or {}
        state = "waiting" if row is None else "arrived" if row.state == RELEASED and row.arrived else row.state
        why_not = problem or _why_not(name, manifest, rows, here)
        out.append({"name": name, "state": state, "refusal": refusals.get(name, ""), "blocked": (row.blocked if row else "") or blocks.get(name, ""),
                    "linked_to": entry.get("linked_to") or "", "secrets": entry.get("secrets") or 0,
                    "can_release": why_not is None and not _is_released(row), "why_not": why_not})
    return out


# --- deciding ----------------------------------------------------------------------------------------------------------

def _decide(name: str, state: Optional[str], *, blocked: str = "", forget_base: bool = False) -> None:
    """Write the row, None for no row, and let the character follow it at once: retired or back, with its bodies."""
    with transaction() as conn:
        if state is None:
            conn.execute("DELETE FROM variant_characters WHERE name=?", (name,))
        else:
            conn.execute("INSERT INTO variant_characters (name, state, blocked, decided_at) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                         "state=excluded.state, blocked=excluded.blocked, decided_at=excluded.decided_at", (name, state, blocked, utc_now_iso()))
        if forget_base:
            conn.execute("DELETE FROM variant_base WHERE kind='character' AND object_id=?", (name,))
        changes = variant_gate.settle_on(conn, name)
    variant_gate.finish(changes)


def release(name: str) -> None:
    """Let a character of the base come with the next sync, or let one that is here back whose release was taken back. For a route an admin calls,
    and for nothing else. Nothing happens when it is released already."""
    rows = _rows()
    row = rows.get(name)
    if _is_released(row):
        return
    problem = _why_not(name, _manifest(), rows, _here())
    if problem is not None:
        raise problem
    _decide(name, RELEASED)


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


def continue_as_own(name: str) -> None:
    """Keep a character the base deleted as one of this world: it follows nobody any more. Its age counts as ever."""
    row = _rows().get(name)
    if row is None or not row.arrived or row.state == OWN or name not in _here().values():
        raise NotReleasable("{name} did not come from the base.", name=name)
    if name in _entries(_manifest()):
        raise NotReleasable("{name} is still in the base. Only a character that was deleted there can go on as one of this world.", name=name)
    _decide(name, OWN, forget_base=True)


# --- what a sync finds out ---------------------------------------------------------------------------------------------

def note_blocks(conn: Any, blocked: Iterable[Tuple[str, str]]) -> List[str]:
    """Write down for whom the base does not vouch (variant_plan.Plan.blocked) and end the blocks of all others, except what an admin took back.
    Runs in the transaction of a sync. Whose row says something else now is the answer: the caller settles them (variant_gate.settle_on)."""
    said = dict(blocked)
    changed = [name for name, row in _rows().items() if _is_released(row) and row.arrived and row.blocked != said.get(name, "")]
    conn.executemany("UPDATE variant_characters SET blocked=? WHERE name=?", [(said.get(name, ""), name) for name in changed])
    return changed
