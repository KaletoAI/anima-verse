"""What the page of a variant shows (Game-Admin -> Variant): where it stands, what a sync would do, what the last one did.

A world has thousands of units and an export hundreds of objects. So a comparison is kept here under a token, and the page fetches the
rows it shows: :func:`look_ahead` / :func:`look_back` answer with numbers per list and kind, :func:`rows` with one page of one list.

Lists: new, changed, deleted, parked (what a sync does, decisions included) · conflict, own, only_here, hidden (what an admin can decide about,
core.variant_decide; a row with several values has a mark for each, to decide about that one alone) · position (own objects that stand wrongly now,
core.variant_hints) · stale_media · held (what the base holds back until a character is released, with the characters).
"""
import hashlib
import json
import secrets
import threading
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from app.core import build_export, variant, variant_apply as apply, variant_decide, variant_gate, variant_hints, variant_parked, variant_sync
from app.core.build_names import Refusal
from app.core.db import get_connection
from app.core.paths import get_storage_dir
from app.core.variant_decide import Decision, States
from app.core.variant_names import cut, named
from app.core.variant_plan import Plan, read_world
from app.core.variant_units import AUTOMATIC, FILES, IMAGE, LOOSE_FILE, NO_LIGHT, PRESENT, Object, Unit, Units, automatic_text, parts_of

ROWS = 50
#: How many comparisons are kept: one per open page, about.
KEEP = 4
_AHEAD = ("new", "changed", "deleted", "parked", "stale_media")
#: Key of a manifest -> kind of the records it holds back, their table, and what names one.
_HELD = (("held_items", "item", "items", ("name",)), ("held_rules", "rule", "rules", ("name", "text")), ("held_quests", "quest", "quest_templates", ("title", "name")))


class LookGone(Refusal):
    """The comparison a page asks about is not kept any more."""


class _Look(NamedTuple):
    root: Path
    lists: Dict[str, List[Dict[str, Any]]]


_looks: "OrderedDict[str, _Look]" = OrderedDict()
_lock = threading.Lock()


# --- where it stands ---------------------------------------------------------------------------------------------------

class _Base(NamedTuple):
    """What the current export of the base says, as far as it is not a comparison."""
    problem: Optional[Refusal]
    engine_matches: bool
    held: List[Dict[str, Any]]


_base: Optional[Tuple[Tuple[Path, int], _Base]] = None


def _read_base() -> _Base:
    """Read once per export; a problem is looked at again every time."""
    global _base
    link = variant.link()
    try:
        key = (link.base, (link.base / build_export.EXPORT_DIR / "current.json").stat().st_mtime_ns)
    except OSError:
        key = None
    known = _base
    if key is not None and known is not None and known[0] == key:
        return known[1]
    try:
        variant_sync.read_export(link.base, link.base_id)
        found = _Base(None, True, _held(build_export.read_current(link.base) or {}))
    except variant_sync.EngineDiffers as e:
        return _Base(e, False, [])
    except Refusal as e:
        return _Base(e, True, [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return _Base(variant_sync.BaseUnreachable("The build export of the base cannot be read: {error}", error=str(e)), True, [])
    if key is not None:
        _base = (key, found)
    return found


def _held(manifest: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for key, kind, table, fields in _HELD:
        rows = {row["id"]: row for row in manifest["tables"].get(table, ())}
        for ident, characters in manifest[key].items():
            name = next((str(rows[ident][f]) for f in fields if ident in rows and rows[ident].get(f)), ident)
            out.append({"kind": kind, "id": ident, "name": name, "inside": [], "characters": sorted(characters)})
    out += [{"kind": "prop", "id": ident, "name": ident, "inside": [], "characters": sorted(characters)} for ident, characters in manifest["held_props"].items()]
    return out


def overview() -> Dict[str, Any]:
    """The head of the page. ``problem`` is the Refusal a sync would end with, or None."""
    said, base = variant_sync.status(), _read_base()
    return {**said, "problem": base.problem, "engine_matches": base.engine_matches, "retired": variant_gate.retired(), "homeless": variant_sync.homeless(), "parked": variant_parked.count()}


# --- comparisons -------------------------------------------------------------------------------------------------------

def shortened(entries: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """For a page: a rule is named by its whole text."""
    return [{**e, "name": cut(e["name"]), "inside": [cut(name) for name in e["inside"]]} for e in entries]


def _shown(unit: Unit, side: Units) -> Optional[str]:
    """What a side says, in one short line; None when it says nothing."""
    value = side.get(unit)
    if value is None or unit[2] == "#light" and value == NO_LIGHT:
        return None
    if unit[2] == "description" and value == AUTOMATIC:
        value = automatic_text(side, unit[:2])
    if unit[2] in (FILES, IMAGE) or unit[2].startswith(LOOSE_FILE):
        return "sha256 " + _digest(value)
    return cut(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))


def _digest(value: Any) -> str:
    """Enough to see that two files differ."""
    found = sorted(_hashes_in(value))
    return found[0][:8] if len(found) == 1 else hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:8]


def _hashes_in(value: Any) -> List[str]:
    if isinstance(value, dict):
        return [str(v) for k, v in value.items() if k == "sha256"] + [h for v in value.values() for h in _hashes_in(v)]
    return [h for v in value for h in _hashes_in(v)] if isinstance(value, list) else []


def _tell_apart(entries: Sequence[Dict[str, Any]]) -> None:
    """What reads the same in one list says ``apart``: its own id, or the whole one when that is the same too."""
    alike: Dict[Any, List[Dict[str, Any]]] = {}
    for entry in [e for row in entries for e in (row, row.get("other")) if e]:
        alike.setdefault((entry["kind"], entry.get("type"), cut(entry["name"]), *map(cut, entry["inside"])), []).append(entry)
    for same in alike.values():
        whole = {e["id"]: parts_of(e["kind"], e["id"])[-1] for e in same}
        if len(whole) > 1:
            for entry in same:
                entry["apart"] = whole[entry["id"]] if len(set(whole.values())) == len(whole) else entry["id"]


def _keep(lists: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    for entries in lists.values():
        _tell_apart(entries)
    token = secrets.token_hex(8)
    with _lock:
        _looks[token] = _Look(get_storage_dir(), lists)
        while len(_looks) > KEEP:
            _looks.popitem(last=False)
    return {"token": token, "groups": [{"change": change, "kind": kind, "count": count} for change, entries in lists.items()
                                       for kind, count in sorted(Counter(e["kind"] for e in entries).items())]}


def look_ahead(decisions: Sequence[Decision] = ()) -> Dict[str, Any]:
    """What a sync with these decisions would do, and everything that can be decided. ``open`` names the decisions that would not go through,
    ``outdated`` those about something that has changed since: it is computed without them, while a sync refuses them."""
    compared = variant_sync.compare()
    plan, units, new = compared.plan, compared.world.units, compared.export.wanted.units
    states = States(compared.base, compared.export.wanted, units)
    old = variant_decide.outdated(plan, states, decisions)
    decided = compared.with_decisions([one for one in decisions if one not in old])
    lists: Dict[str, List[Dict[str, Any]]] = {change: [] for change in (*_AHEAD, *variant_decide.CHOICES)}
    for entry in variant_sync.items_of(decided.plan, units, new):
        if entry["change"] in _AHEAD:
            lists[entry.pop("change")].append(entry)
    reasons = {conflict[:3]: conflict.reason for conflict in plan.conflicts}
    for change, objects in (("conflict", {c[:2] for c in plan.conflicts}), ("own", {u[:2] for u in plan.own}), ("only_here", set(plan.added)), ("hidden", set(plan.hidden))):
        for one in objects:
            about = variant_decide.about(plan, change, one)
            entry = named(about, units, new, compared.base)[0]
            values = [{"field": unit[2], "base": _shown(unit, states.b), "new": _shown(unit, states.n), "variant": _shown(unit, states.v),
                       "reason": reasons.get(unit, "") if change == "conflict" else "",
                       **({"mark": variant_decide.mark(variant_decide.single(about, unit[2]), states)} if len(about) > 1 else {})} for unit in about]
            lists[change].append({**entry, "values": values, "mark": variant_decide.mark(about, states), "choices": list(variant_decide.choices(plan, change, one))})
        lists[change].sort(key=lambda e: (e["kind"], e["id"]))
    lists["position"] = [_position(hint, plan, states, compared) for hint in variant_hints.hints(compared.base, compared.world)]
    lists["held"] = _read_base().held
    return {"number": compared.export.number, "open": shortened(variant_sync.named_decisions(decided.open, units, new)),
            "outdated": shortened(variant_sync.named_decisions(old, units, new, compared.base)), **_keep(lists)}


def _position(hint: variant_hints.Hint, plan: Plan, states: States, compared: variant_sync.Compared) -> Dict[str, Any]:
    """``other`` is None when it is about its own room or place. ``only_here_mark``: for the decision of the list only_here that gives the object up; "" when
    there is none, because the base has one with this id as well. ``mark``: "" when the hint cannot be dismissed (not checked)."""
    def called(one: Object) -> Dict[str, Any]:
        return shortened(named([(*one, PRESENT)], compared.world.units, compared.export.wanted.units, compared.base))[0]

    dropped = variant_decide.about(plan, "only_here", hint.about)
    return {**called(hint.about), "what": hint.what, "other": called(hint.other) if hint.other else None, "mark": hint.mark,
            "only_here_mark": variant_decide.mark(dropped, states) if dropped else ""}


def look_back() -> Dict[str, Any]:
    """What the last sync or undo changed. Without lists when that is not stored any more."""
    conn = get_connection()
    row = conn.execute("SELECT id, action, number, forgotten, counts FROM variant_syncs WHERE status IN ('committed', 'done', 'undone') AND action IN ('sync', 'undo') "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    if row is None or row[3]:
        return {"action": "", "number": 0, **_keep({})}
    journal = apply.read_journal(conn, row[0])
    plan = variant_sync.carried_out(journal)
    now = read_world(conn, get_storage_dir()).units
    stale = [(*one, PRESENT) for one in json.loads(row[4]).get("stale_media", ())]
    lists: Dict[str, List[Dict[str, Any]]] = {"new": [], "changed": [], "deleted": [], "stale_media": named(stale, now)}
    for entry in variant_sync.items_of(plan, {**now, **journal.before}, journal.after):
        lists[entry.pop("change")].append(entry)
    return {"action": row[1], "number": row[2], **_keep(lists)}


def rows(token: str, change: str, kind: str = "", text: str = "", offset: int = 0) -> Dict[str, Any]:
    """One page of a list; ``total`` counts what the kind and the text leave of it."""
    with _lock:
        look = _looks.get(token)
        if look is not None:
            _looks.move_to_end(token)
    if look is None or look.root != get_storage_dir():
        raise LookGone("This comparison is not kept any more. Load the preview again.")
    wanted = text.strip().casefold()
    found = [e for e in look.lists.get(change, ()) if (not kind or e["kind"] == kind)
             and (not wanted or any(wanted in part.casefold() for part in (e["name"], e["id"], *e["inside"])))]
    return {"total": len(found), "rows": shortened(found[offset:offset + ROWS])}


def forget() -> None:
    """After a sync or an undo no comparison says how things are."""
    with _lock:
        _looks.clear()
