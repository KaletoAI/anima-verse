"""World Dev in a variant: the tools that read where it stands, decide and sync, and what a line says about an object that is not as the base built it.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 8. In an ordinary world nothing of this shows: no tool, no manual section, no mark, no query
(``ToolSpec.only_in``, world_dev.registry.available). The tools are registered when this module is imported (world_dev_tools).

* The ids in the lists are those of core.variant_units. An object that lies in something has the ids of that in front ("place/room/placement"); behind it
  stand the arguments the other tools take for it.
* **The mark of a write** is found by comparing the one object with B right then (:func:`look` before it, :func:`mark_of_write` after it): of what the
  write changed, does anything differ from the base. It stands in the line the journal keeps.
* **The marks of a list** (:func:`marks`) compare the whole world once.
* **One sync per run.** resolve_variant_conflict and reset_to_base only put a decision on the run (world_dev_runs.variant_decisions), with the mark of what
  the model saw; sync_variant carries all of them out with what waits in the base. The discard takes the sync back as one step (world_dev_undo.VARIANT_SYNC_OP).
* hide_base_object is the ordinary deletion of the kind, with its inverse, for what World Dev brings back exactly.
* Nothing here decides about a character: that is an admin's, on the tab Variant.
* A refusal of the variant modules is an answer to the model (:func:`answered`): let through, it would end the turn and undo it.
"""
import json
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import AbstractSet, Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import world_dev_runs as wr, world_dev_undo as wu, write_gate
from app.core.build_names import Refusal
from app.core.log import get_logger
from app.core.world_dev.args import _one_of, _only_keys, _str
from app.core.world_dev.buildings import _detach_sign
from app.core.world_dev.common import _short
from app.core.world_dev.delete import _delete_area, _delete_earlier_terrain_type, _delete_location_row, _delete_world_prop, _location_media
from app.core.world_dev.lights import _delete_light, _find_room_light
from app.core.world_dev.registry import _tool, MAX_RESULT_CHARS, ToolRefusal
from app.core.world_dev.room_props import _remove_room_prop
from app.core.world_dev.scenery import _delete_scenery
from app.core.variant_units import GROUPS, OF_THE_BASE, ORDER, PARENTS, PRESENT, RECORDS, Object, Units, lies_in, object_id, parent_of, parts_of, same

logger = get_logger("world_dev_variant")

OWN, ONLY_HERE, INSIDE = " · own version", " · only here", " · own version inside"
#: Kind of a journal row -> kind of the object. The others are no part of the build.
UNIT_KINDS = {"location": "place", "terrain": "terrain_area", "height": "height_area", "quest_template": "quest", "walk_bounds": "settings", "world_setting": "config",
              **{kind: kind for kind in ("character", "world_prop", "prop", "terrain_type", "item", "rule", "world_light", "scenery", "building_style")}}
#: Kinds that are no object but a bag of values: only the values themselves are told apart.
_BAGS = ("config", "world_setup", "settings")
KINDS = tuple(sorted({*(record.kind for record in RECORDS.values()), *PARENTS, *_BAGS, "prop", "ui_file", "door_model", "file", "character"}))
_ZONES = ("config", "", "atmosphere.zones")
_LINE_CHARS = 300


@contextmanager
def answered() -> Iterator[None]:
    """What the variant modules refuse, and a base that cannot be reached, as the refusal of a tool."""
    try:
        yield
    except (Refusal, OSError) as e:
        raise ToolRefusal(str(e)) from e


# --- marks -------------------------------------------------------------------------------------------------------------

def _object(kind: Optional[str], ident: Optional[str]) -> Optional[Object]:
    """The object a journal row is about."""
    unit_kind = UNIT_KINDS.get(kind or "")
    if unit_kind is None or not ident:
        return None
    return unit_kind, {"config": "", "settings": "walk.bounds"}.get(unit_kind, ident)


def look(kind: str, ident: Optional[str]) -> Optional[Units]:
    """What the target of a write is before it, None when that cannot be read; nothing in an ordinary world."""
    one = _object(kind, ident) if write_gate.applies() else None
    return _or_none(lambda: _now(one), None) if one else {}


def _now(one: Object) -> Units:
    from app.core import variant_base
    return variant_base.object_now(*one)


def _or_none(compare: Callable[[], Any], without: Any) -> Any:
    """What a comparison says, or ``without``: a mark is a hint, and whatever goes wrong with it ends no write and no turn."""
    try:
        return compare()
    except Exception as e:  # noqa: BLE001 — see above
        logger.warning("Could not be compared with the base: %s", e, exc_info=not isinstance(e, (Refusal, OSError)))
        return without(str(e) or type(e).__name__) if callable(without) else without


def mark_of_write(kind: Optional[str], ident: Optional[str], before: Optional[Units]) -> str:
    """Of what differs from ``before`` (None: not known), or, when nothing does, what a list says of the target. Of a character much is never compared
    (what it came with, where it is), so there nothing is said then."""
    one = _object(kind, ident) if write_gate.applies() else None
    return "" if one is None or before is None else _or_none(lambda: _mark_of(one, before), "")


def _mark_of(one: Object, before: Units) -> str:
    from app.core import variant_base
    base, now = variant_base.object_base(*one), _now(one)
    touched = {unit for unit in {**before, **now} if not same(unit, before.get(unit), now.get(unit)) and unit[2] not in OF_THE_BASE.get(unit[0], ())}
    if one[0] in _BAGS:
        said = {OWN for unit in touched - {_ZONES} if not same(unit, now.get(unit), base.get(unit))}
        if _ZONES in touched:
            zones, were = _zones(now), _zones(before)
            said |= {_zone_mark(ident, base, now) for ident in {**were, **zones} if zones.get(ident) != were.get(ident)}
    else:
        # A write also spells out defaults of what lies beside its object: what only gained fields counts when nothing else happened.
        meant = {unit[:2] for unit in touched if unit in before or unit[2] == PRESENT}
        states = _states(base, now)
        if not touched:
            return "" if one[0] == "character" else states.get(one) or (INSIDE if any(inner != one for inner in states) else "")
        said = {states.get(about) for about in (meant or {unit[:2] for unit in touched})}
    return next((mark for mark in (OWN, ONLY_HERE) if mark in said), "")


def _zones(units: Units) -> Dict[str, Any]:
    return {str(zone.get("id")): zone for zone in units.get(_ZONES) or () if isinstance(zone, dict)}


def _zone_mark(ident: str, base: Units, now: Units) -> str:
    """The zones are one value of the config, and each has a line of its own."""
    theirs, ours = _zones(base).get(ident), _zones(now).get(ident)
    return "" if ours == theirs else ONLY_HERE if theirs is None else OWN


def _states(base: Units, now: Units) -> Dict[Object, str]:
    """Every object that is not as the base built it -> its mark; "" for one that is hidden here."""
    from app.core import variant_base
    words = {variant_base.OWN: OWN, variant_base.ONLY_HERE: ONLY_HERE, variant_base.HIDDEN: ""}
    return {one: words[said] for one, said in variant_base.differences(base, now).items()}


def strongest(said: Iterable[str]) -> str:
    """The mark for a call that wrote several rows."""
    said = set(said)
    return next((mark for mark in (OWN, ONLY_HERE, INSIDE) if mark in said), "")


def marked(line: str, mark: str) -> str:
    """At the end of the first line: that one names the object."""
    first, newline, rest = line.partition("\n")
    return first + mark + newline + rest


class Marks(NamedTuple):
    """What the lines of a list say. ``problem``: a line that says why they say nothing."""
    base: Units = {}
    now: Units = {}
    states: Mapping[Object, str] = {}
    around: AbstractSet[Object] = frozenset()
    problem: str = ""

    def of(self, kind: str, *ids: str) -> str:
        """Of the target of a journal row, or of an object in a place (its unit kind)."""
        one = _object(kind, ids[0]) if len(ids) == 1 else (kind, object_id(*ids))
        if one is not None and one[0] in _BAGS:
            return self.of_setting(one, "value")
        return "" if one is None else self.states.get(one) or (INSIDE if one in self.around else "")

    def of_setting(self, one: Object, field: str) -> str:
        """Of a value with everything below it."""
        return OWN if any(unit[:2] == one and (unit[2] == field or unit[2].startswith(field + ".")) and not same(unit, self.now.get(unit), self.base.get(unit))
                          for unit in {**self.base, **self.now}) else ""

    def of_zone(self, ident: str) -> str:
        return _zone_mark(ident, self.base, self.now)


def marks() -> Marks:
    """For all objects of the world; nothing is read in an ordinary one. Not with a lock in hand."""
    return _or_none(_all_marks, lambda why: Marks(problem=f"own versions are not marked: {why}")) if write_gate.applies() else Marks()


def _all_marks() -> Marks:
    from app.core import variant_base
    base, now = variant_base.base_and_now()
    states = _states(base, now)
    return Marks(base, now, states, variant_base.around(states))


# --- lines -------------------------------------------------------------------------------------------------------------

def _named(entry: Mapping[str, Any]) -> str:
    """One object: kind, id, its name, what it lies in, and the arguments of the other tools."""
    from app.core.variant_names import cut
    kind, ident = entry["kind"], entry["id"]
    name = entry["name"] or str(entry.get("type") or "").replace("_", " ")
    out = f"{kind} {ident}" if ident else kind
    if name and ident and name not in (ident, parts_of(kind, ident)[-1]):
        out += f' "{_short(name, 40)}"'
    if entry["inside"]:
        out += " in " + " › ".join(_short(cut(one), 40) for one in entry["inside"])
    return out


#: Kind -> what the other tools call the parts of its id.
_ARGUMENTS = {"room": ("location_id", "room_id"), "placement": ("location_id", "room_id", "place_id"), "room_light": ("location_id", "", "id"), "facade_sign": ("location_id", "id"),
              "gallery_image": ("location_id", "file"), "npc_slot": ("location_id", "role"), "place_model": ("location_id", ""), "marker": ("location_id", "room_id", "")}


def _arguments(kind: str, ident: str, *states: Units) -> str:
    """" [location_id P, room_id hall]" of an object whose id has several parts, else ""."""
    parts = parts_of(kind, ident)
    if kind == "prop_variant":
        orders = (state.get(("prop", parts[0], "model_variants" + ORDER)) for state in states)
        order = next((found for found in orders if found), [parts[-1]])
        return f" [prop_id {parts[0]}" + (f", variant {order.index(parts[-1])}]" if parts[-1] in order else "]")
    said = [f"{name} {part}" for name, part in zip(_ARGUMENTS.get(kind, ()), parts) if name]
    return f" [{', '.join(said)}]" if said else ""


def _numbers(entries: Sequence[Mapping[str, Any]]) -> str:
    """"3 (placement 2, room 1)"."""
    kinds = Counter(entry["kind"] for entry in entries)
    return f"{len(entries)}" + (f" ({', '.join(f'{kind} {n}' for kind, n in sorted(kinds.items()))})" if entries else "")


def _clipped(line: str) -> str:
    return line if len(line) <= _LINE_CHARS else line[:_LINE_CHARS - 1] + "…"


def _listed(head: Iterable[str], lines: Sequence[str], hint: str) -> str:
    """At most MAX_RESULT_CHARS, the rest as "more: 12 — …"."""
    out = [_clipped(line) for line in head]
    used = sum(len(line) + 1 for line in out)
    for i, line in enumerate(map(_clipped, lines)):
        more = f"more: {len(lines) - i} — {hint}"
        rest = len(f"more: {len(lines) - i - 1} — {hint}") + 1 if i + 1 < len(lines) else 0
        if used + len(line) + 1 + rest > MAX_RESULT_CHARS:
            return "\n".join([*out, more])
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


# --- where it stands ---------------------------------------------------------------------------------------------------

def _deviations() -> str:
    """The numbers of all that is not as the base has it, or why they cannot be told."""
    def numbers() -> str:
        from app.core import variant_parked, variant_sync
        counts = variant_sync.compare().plan.counts()
        return (f"{counts['own']} own versions, {counts['only_here']} only here, {counts['hidden']} hidden, {counts['conflicts']} conflicts, "
                f"{variant_parked.count()} parked")
    return _or_none(numbers, lambda why: f"cannot be compared with the base now: {why}")


def overview_line() -> str:
    """"variant: …" of world_overview, "" in an ordinary world."""
    from app.core import variant
    if not write_gate.applies():
        return ""
    return f'variant of the base world "{variant.link().base.name}": {_deviations()} — variant_status, read_manual{{variants}}'


def manual_values() -> Dict[str, Any]:
    """What manual_variants.md renders from the code: the values that are decided as one."""
    return {"groups": [{"kind": kind, "name": name, "fields": ", ".join(fields)} for kind, groups in GROUPS.items() for name, fields in groups.items()]}


def _variant_tool(name: str, signature: str, summary: str, write: bool = False) -> Callable[..., Any]:
    """A tool that exists only in a variant, and whose refusals end no turn."""
    def deco(fn: Callable[[Any, Dict[str, Any]], str]) -> Callable[..., Any]:
        def tool(step: Any, args: Dict[str, Any]) -> str:
            with answered():
                return fn(step, args)
        return _tool(name, write, signature, summary, only_in=write_gate.applies)(tool)
    return deco


@_variant_tool("variant_status", "variant_status{}",
               "where this variant stands: its base, the last sync, an export that waits, the automatic, how much is not as the base has it, the characters of the base by state; "
               "read_manual{variants} explains the words")
def _variant_status(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page
    _only_keys(args, set(), "variant_status")
    said = variant_page.overview()
    last, number, offered = said["last"], said["number"], said["base_number"]
    problem = said["problem"] or said["base_problem"]
    if problem:
        waiting = f"the base cannot be read: {problem}"
    elif offered != number:
        waiting = f"export {offered} waits — preview_variant_sync"
    else:
        waiting = "none waits, this world stands at the newest one"
    states = Counter(one["state"] for one in variant_page.characters())
    lines = [f'variant "{said["name"]}" of the base world "{Path(said["base"]).name}"', "last sync: " + (_last(last) if last else "none"), f"export of the base: {waiting}",
             f"automatic: {'on, a new export is taken over by itself' if said['automatic'] else 'off'} (never while a run is open)", f"not as the base has it: {_deviations()}",
             "characters of the base: " + (", ".join(f"{n} {state}" for state, n in sorted(states.items())) or ("not known" if problem else "none"))
             + (f"; retired here {len(said['blocked']) + len(said['retired'])}" if said["blocked"] or said["retired"] else "") + " — list_variant_characters"]
    return _listed(lines, [], "")


def _last(row: Mapping[str, Any]) -> str:
    what = {"create": "created from", "undo": "undone, it was"}.get(row["action"], "took over")
    counts = ", ".join(f"{row['counts'][key]} {key}" for key in ("new", "changed", "deleted", "parked") if row["counts"].get(key))
    out = f"{what} export {row['number']}, {str(row['finished_at'] or row['started_at'])[:16]} UTC" + (f" ({counts})" if counts else "")
    if row["error"]:
        template, values = row["error"]
        out += f" — {template.format(**values) if values else template}"
    return out


@_variant_tool("preview_variant_sync", "preview_variant_sync{}",
               "what a sync with the base would change now, object by object, with what this run decided; writes nothing")
def _preview_variant_sync(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_sync
    _only_keys(args, set(), "preview_variant_sync")
    compared = variant_sync.compare()
    decisions, old = _that_fit(compared, [] if wu.has_synced(step.ctx.run_id) else _noted(step.ctx.run_id))
    if decisions:
        compared = compared._replace(plan=compared.with_decisions(decisions).plan)
    units, new = compared.world.units, compared.export.wanted.units
    lists: Dict[str, List[Dict[str, Any]]] = {}
    for entry in variant_sync.items_of(compared.plan, units, new):
        lists.setdefault(entry["change"], []).append(entry)
    words = {"deleted": "goes", "parked": "is parked", "changed": "changes", "new": "comes"}
    coming = [f"{len(lists[change])} {change}" for change in words if change in lists]
    head = [f"export {compared.export.number} of the base: " + (", ".join(coming) if coming else "a sync would change nothing"),
            f"stays as it is here: {_deviations_of(compared)}"]
    if decisions or old:
        head.append(f"with {len(decisions)} decisions of this run" + (f"; decide anew about {_first_names(old, compared)}, it is not as it was" if old else ""))
    if "conflict" in lists:
        head.append(f"undecided conflicts stay as they are here: {_numbers(lists['conflict'])} — list_variant_conflicts")
    if "stale_media" in lists:
        head.append(f"models that show an older description afterwards: {_numbers(lists['stale_media'])}")
    lines = [f"{word}: {_named(entry)}{_arguments(entry['kind'], entry['id'], units, new)}" + (f": {', '.join(entry['fields'])}" if change == "changed" else "")
             for change, word in words.items() for entry in lists.get(change, ())]
    return _listed(head, lines, "the tab Variant in Game-Admin lists all")


def _deviations_of(compared: Any) -> str:
    counts = compared.plan.counts()
    return f"{counts['own']} own versions, {counts['only_here']} only here, {counts['hidden']} hidden — list_variant_overrides"


@_variant_tool("list_variant_overrides", "list_variant_overrides{kind?, id?}",
               "what is not as the base has it: own versions, objects only here, objects of the base hidden here. With an id: that object and all that lies in it, value by value")
def _list_variant_overrides(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page, variant_sync
    _only_keys(args, {"kind", "id"}, "list_variant_overrides")
    kind, ident = _str(args, "kind"), _str(args, "id")
    if kind is not None:
        _one_of({"kind": kind}, "kind", KINDS)
    compared = variant_sync.compare()
    units, new = compared.world.units, compared.export.wanted.units
    outer = _known(ident, kind, units, new, compared.base) if ident is not None else []
    lists = {change: [row for row in rows if (any(lies_in((row["kind"], row["id"]), one) for one in outer) if ident is not None else kind in (None, row["kind"]))]
             for change, rows in variant_page.to_decide(compared).items() if change != "conflict"}
    if not any(lists.values()):
        return "nothing of this differs from the base" if ident is not None or kind else "nothing differs from the base"
    head = " · ".join(f"{word} {_numbers(lists[change])}" for change, word in (("own", "own version"), ("only_here", "only here"), ("hidden", "hidden")) if lists[change])
    lines = []
    for change, word in (("own", "own version"), ("only_here", "only here"), ("hidden", "hidden")):
        for row in lists[change]:
            fields = [value["field"] for value in row["values"]] if change == "own" else []
            lines.append(f"{word}: {_named(row)}{_arguments(row['kind'], row['id'], units, new)}" + (f": {', '.join(fields)}" if fields and ident is None else ""))
            if ident is not None and fields:
                lines += [f"  {value['field']}: here {_value(value['variant'])}, base {_value(value['new'])}" for value in row["values"]]
    return _listed([head], lines, "narrow with kind, or with the id of an object or of the place it lies in")


def _known(ident: str, kind: Optional[str], *states: Units) -> List[Object]:
    """The objects with this id. ToolRefusal when no side has one."""
    found = sorted({unit[:2] for state in states for unit in state if unit[1] == ident and kind in (None, unit[0])})
    if not found:
        raise ToolRefusal(f"no {kind or 'object'} {ident!r} here or in the base — use an id of list_variant_overrides, e.g. <place>/<room> for a room")
    return found


def _value(value: Optional[str]) -> str:
    return "nothing" if value is None else _short(value, 100)


@_variant_tool("list_variant_conflicts", "list_variant_conflicts{}",
               "what base and variant changed differently since the last sync, value by value; own objects that stand wrongly since a change of the base; texts that name a character who is not here")
def _list_variant_conflicts(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page, variant_sync
    _only_keys(args, set(), "list_variant_conflicts")
    compared = variant_sync.compare()
    units, new = compared.world.units, compared.export.wanted.units
    conflicts, looked = variant_page.to_decide(compared)["conflict"], variant_page.to_look_at(compared)
    positions, mentions = looked["position"], looked["mention"]
    if not conflicts and not positions and not mentions:
        return "no conflicts, nothing stands wrongly, nobody is named who is not here"
    head = [f"conflicts {_numbers(conflicts)} · stands wrongly {_numbers(positions)} · names somebody who is not here {_numbers(mentions)}"]
    lines = []
    for row in conflicts:
        only = f" (can only keep: {', '.join(row['choices'])})" if len(row["choices"]) < 2 else ""
        lines.append(f"conflict: {_named(row)}{_arguments(row['kind'], row['id'], units, new, compared.base)}{only}")
        for value in row["values"]:
            lines.append(f"  {value['field'] or 'the whole object'} ({value['reason']}): here {_value(value['variant'])}, base now {_value(value['new'])}, "
                         f"at the last sync {_value(value['base'])}")
    lines += [f"stands wrongly: {_named(row)}{_arguments(row['kind'], row['id'], units, new)}: {row['what']}" + (f" — {_named(row['other'])}" if row["other"] else "") for row in positions]
    lines += [f"names {', '.join(row['names'])}: {_named(row)}: {', '.join(row['fields'])}" for row in mentions]
    return _listed(head, lines, "the tab Variant in Game-Admin lists all")


@_variant_tool("list_variant_characters", "list_variant_characters{}",
               "the characters of the base and whether they are here (read only: who may come is decided by an admin alone)")
def _list_variant_characters(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page
    _only_keys(args, set(), "list_variant_characters")
    rows = variant_page.characters()
    if not rows:
        if (problem := variant_page.overview()["problem"]) is not None:
            raise problem       # nobody is listed because the base cannot be read
        return "the base has no characters"
    states = Counter(row["state"] for row in rows)
    lines = []
    for row in rows:
        notes = [f"the base does not accept it: {row['refusal']}" if row["refusal"] else "", f"retired: {row['blocked']}" if row["blocked"] else "",
                 f"a body of {row['linked_to']}" if row["linked_to"] else "", f"came without {len(row['missing'])} things" if row["missing"] else ""]
        lines.append(f"{row['name']} — {row['state']}" + "".join(f"; {note}" for note in notes if note))
    head = [", ".join(f"{n} {state}" for state, n in sorted(states.items())) + " — an admin decides in Game-Admin → Variant → Characters"]
    return _listed(head, lines, "the tab Variant in Game-Admin lists all")


# --- deciding: once per run, carried out by one sync ---------------------------------------------------------------------

_BY_AN_ADMIN = "Decided on the tab Variant: a character of the base is an admin's to decide about"
#: At most this many objects are named in the answer of a sync.
_NAMES = 10


def _refuse_after_sync(run_id: str) -> None:
    if wu.has_synced(run_id):
        raise ToolRefusal("this run has had its sync. Accept this run first: only an admin can, and another run can decide and sync again")


def _noted(run_id: str) -> List[Any]:
    """The decisions of this run. Of two about the same the later one counts: one about all of an object replaces those about its fields, and the other way round."""
    from app.core.variant_decide import Decision
    out: Dict[Tuple[str, str, str, str], Any] = {}
    for entry in wr.variant_decisions(run_id):
        one = Decision(**{key: value for key, value in entry.items() if key != "turn"})
        for key in [key for key in out if key[:3] == one[:3] and (not one.field or not key[3])]:
            del out[key]
        out[(*one[:3], one.field)] = one
    return list(out.values())


def _note(step: Any, decisions: Sequence[Any]) -> None:
    run_id = step.ctx.run_id
    wr.set_variant_decisions(run_id, [*wr.variant_decisions(run_id), *({"turn": step.ctx.turn, **one._asdict()} for one in decisions)])


def forget_turn(run_id: str, turn: int) -> None:
    """A turn that is taken back has decided nothing; nothing is asked in an ordinary world."""
    if write_gate.applies() and (noted := wr.variant_decisions(run_id)) and (left := [one for one in noted if one["turn"] != turn]) != noted:
        wr.set_variant_decisions(run_id, left)


def _that_fit(compared: Any, decisions: Sequence[Any]) -> Tuple[List[Any], List[Any]]:
    """(those about what is still there as it was, the others)."""
    from app.core.variant_decide import States, outdated
    old = outdated(compared.plan, States(compared.base, compared.export.wanted, compared.world.units), decisions) if decisions else []
    return [one for one in decisions if one not in old], old


def _first_names(decisions: Iterable[Any], compared: Any) -> str:
    states = (compared.world.units, compared.export.wanted.units, compared.base)
    return _few([_with_field(one, *states) for one in decisions])


def _with_field(decision: Any, *states: Units) -> str:
    from app.core.variant_names import named
    return _named(named([(*decision.about, PRESENT)], *states)[0]) + (f" ({decision.field})" if decision.field else "")


def _few(names: Sequence[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _listed_row(compared: Any, changes: Sequence[str], kind: Optional[str], ident: str, where: str) -> Tuple[str, Mapping[str, Any]]:
    """(list, row) of the one object these lists name by that id."""
    from app.core import variant_page
    lists = variant_page.to_decide(compared)
    found = [(change, row) for change in changes for row in lists[change] if row["id"] == ident and kind in (None, row["kind"])]
    if not found:
        raise ToolRefusal(f"no {kind or 'object'} {ident!r} in {where} — use kind and id exactly as listed")
    if len(found) > 1:
        raise ToolRefusal(f"{ident!r} is the id of several: give 'kind', one of {', '.join(sorted(row['kind'] for _, row in found))}")
    if found[0][1]["kind"] == "character":
        raise ToolRefusal(_BY_AN_ADMIN)
    return found[0]


def _kind_and_id(args: Dict[str, Any], required: bool) -> Tuple[Optional[str], str]:
    """A bag of values has no id."""
    kind = _str(args, "kind", required=required)
    if kind is not None:
        _one_of({"kind": kind}, "kind", KINDS)
        if kind == "character":
            raise ToolRefusal(_BY_AN_ADMIN)
    return kind, (args.get("id") or "" if kind in _BAGS and args.get("id") in (None, "") else _str(args, "id", required=True))


def _decide(step: Any, compared: Any, decisions: Sequence[Any], row: Mapping[str, Any], values: Sequence[Mapping[str, Any]], what: str) -> str:
    """Put them on the run, when they go together with those that are there."""
    before = _noted(step.ctx.run_id)
    mine = {one[:3] for one in decisions}
    whole = any(not one.field for one in decisions)
    fields = {one.field for one in decisions}
    others = [one for one in before if one[:3] not in mine or not whole and one.field and one.field not in fields]
    fit, _ = _that_fit(compared, others)
    decided = compared.with_decisions([*fit, *decisions])
    _note(step, decisions)
    lines = [f"  {value['field'] or 'the whole object'}: here {_value(value['variant'])}, base {_value(value['new'])}" for value in values]
    head = [f"noted: {_named(row)}: {what} — carried out by sync_variant ({len(others) + len(decisions)} noted in this run)"]
    if any(one in decisions for one in decided.open):
        head.append("something here is in its way now (it is still used, or held): then it stays as it is, and sync_variant says so")
    return _listed(head, lines, "list_variant_overrides with the id lists all")


@_variant_tool("resolve_variant_conflict", "resolve_variant_conflict{id, keep, kind?}",
               "decide one conflict of list_variant_conflicts for this run: keep variant (what is here becomes an own version) or base; only noted, carried out by sync_variant")
def _resolve_variant_conflict(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_sync
    from app.core.variant_decide import BASE, VARIANT, Decision
    _only_keys(args, {"id", "keep", "kind"}, "resolve_variant_conflict")
    kind, ident = _kind_and_id(args, required=False)
    keep = _str(args, "keep", required=True)
    _one_of(args, "keep", (VARIANT, BASE))
    _refuse_after_sync(step.ctx.run_id)
    compared = variant_sync.compare()
    change, row = _listed_row(compared, ("conflict",), kind, ident, "list_variant_conflicts")
    if keep not in row["choices"]:
        raise ToolRefusal(f"{_named(row)} can only keep: {', '.join(row['choices'])} — somebody holds it, or something parked is made of it")
    return _decide(step, compared, [Decision(change, row["kind"], row["id"], keep, row["mark"])], row, row["values"],
                   "what is here stays, as an own version" if keep == VARIANT else "the base's state comes")


@_variant_tool("reset_to_base", "reset_to_base{kind, id, fields?}",
               "give up an own version, an object only here (it is deleted) or a hidden one (it comes back), as list_variant_overrides lists it; fields: only these values of an own version. "
               "Only noted, carried out by sync_variant")
def _reset_to_base(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_sync
    from app.core.variant_decide import BASE, Decision
    _only_keys(args, {"kind", "id", "fields"}, "reset_to_base")
    kind, ident = _kind_and_id(args, required=True)
    fields = args.get("fields")
    if fields is not None and not (isinstance(fields, list) and fields and all(isinstance(one, str) and one for one in fields)):
        raise ToolRefusal("'fields' must be a list of the names list_variant_overrides gives with the id")
    _refuse_after_sync(step.ctx.run_id)
    compared = variant_sync.compare()
    change, row = _listed_row(compared, ("own", "only_here", "hidden"), kind, ident, "list_variant_overrides (a conflict: resolve_variant_conflict)")
    what = {"own": "the base's state comes back", "only_here": "it is deleted, with all that is in it", "hidden": "it comes back as the base has it"}[change]
    values = row["values"] if change == "own" else []
    if fields is None:
        return _decide(step, compared, [Decision(change, row["kind"], row["id"], BASE, row["mark"])], row, values, what)
    if change != "own":
        raise ToolRefusal("'fields' goes with an own version only, this is " + {"only_here": "an object only here", "hidden": "a hidden object"}[change])
    known = {value["field"]: value for value in values}
    strange = [name for name in fields if name not in known]
    if strange:
        raise ToolRefusal(f"no own value {', '.join(map(repr, strange))} of {_named(row)} — its own values: {', '.join(known)}")
    chosen = [known[name] for name in dict.fromkeys(fields)]
    # A single value is the whole of what is listed, and has no mark of its own.
    decisions = [Decision(change, row["kind"], row["id"], BASE, value.get("mark", row["mark"]), value["field"] if "mark" in value else "") for value in chosen]
    return _decide(step, compared, decisions, row, chosen, what)


# --- the sync ------------------------------------------------------------------------------------------------------------

@_variant_tool("sync_variant", "sync_variant{}",
               "take over ALL that waits in the base and carry out what this run decided; once per run, afterwards only an admin's Accept makes room for another. The discard of the run takes it back", write=True)
def _sync_variant(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_sync, world_dev_media
    from app.core.variant_decide import Contradiction
    _only_keys(args, set(), "sync_variant")
    run_id = step.ctx.run_id
    _refuse_after_sync(run_id)
    decisions = _still_good(run_id)
    step.prepare()
    inverse = {"op": wu.VARIANT_SYNC_OP, "after": variant_sync.newest_id()}
    step.begin("variant_sync", None, inverse)

    def reconcile() -> Optional[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
        found = variant_sync.sync_after(inverse["after"])
        return (str(found[0]), {**inverse, "id": found[0]}, {"id": found[0], "number": found[1]}) if found else None

    with step.writing(reconcile):
        try:
            with world_dev_media.not_by_the_run(run_id):
                result = variant_sync.sync(decisions, run_id=run_id)
        except Contradiction:
            wr.set_variant_decisions(run_id, [])
            raise
    found = reconcile()
    if found is None:
        line = _nothing_taken(result)
        step.complete(None, line, kind="read")      # nothing to take back, and the run still has its sync
        return line
    step.attach(*found[:2])
    line = _taken_over(int(found[0]), result, decisions)
    step.complete(found[2], line)
    return line


def _still_good(run_id: str) -> List[Any]:
    """The decisions of the run. ToolRefusal when something changed since: then those are forgotten, the others stay, and nothing is written."""
    from app.core import variant_sync
    noted = _noted(run_id)
    if not noted:
        return []
    compared = variant_sync.compare()
    fit, old = _that_fit(compared, noted)
    if old:
        gone = {one[:3] for one in old}
        wr.set_variant_decisions(run_id, [one for one in wr.variant_decisions(run_id) if (one["change"], one["kind"], one["object_id"]) not in gone])
        raise ToolRefusal(f"not as it was when you decided about it: {_first_names(old, compared)}. Nothing was written, and that decision is dropped: read the list again and decide anew, "
                             "or sync without it")
    return fit


def _nothing_taken(result: Mapping[str, Any]) -> str:
    said = f"nothing to take over: this world stands at export {result['number']} of the base. No sync was made, so this run still has its one"
    return said + (f"\nnot carried out, something here is in the way: {_few([_named(one) for one in result['open']])}" if result["open"] else "")


def _taken_over(sync_id: int, result: Mapping[str, Any], decisions: Sequence[Any]) -> str:
    from app.core import variant_sync
    head = [f"took over export {result['number']} of the base: {counts_of_sync(sync_id)}"]
    if decisions:
        head.append(f"decisions carried out: {len(decisions) - len(result['open'])}"
                    + (f"; not carried out, something here is in the way: {_few([_named(one) for one in result['open']])}" if result["open"] else ""))
    if result["counts"].get("conflicts"):
        head.append(f"undecided conflicts, as they are here: {result['counts']['conflicts']} — list_variant_conflicts")
    if result["arrived"]:
        head.append(f"characters an admin released, now here: {_few(result['arrived'])}")
    if result["homeless"]:
        head.append(f"stand nowhere now: {_few(result['homeless'])}")
    head.append("a discard of this run takes the sync back" + (" and switches the automatic sync off" if variant_sync.automatic() else "")
                + "; no further decision or sync in this run")
    lines = _changes_of(sync_id)
    more = [f"more: {len(lines) - _NAMES} — the tab Variant in Game-Admin lists all"] if len(lines) > _NAMES else []
    return _listed(head, lines[:_NAMES] + more, "the tab Variant in Game-Admin lists all")


def _journal_of(sync_id: int) -> Any:
    from app.core import variant_apply
    from app.core.db import get_connection
    return variant_apply.read_journal(get_connection(), sync_id)


def _changes_of(sync_id: int) -> List[str]:
    """What a sync did, object by object, in the words of the preview."""
    from app.core import variant_sync
    from app.core.db import get_connection
    from app.core.paths import get_storage_dir
    from app.core.variant_plan import read_world
    journal, now = _journal_of(sync_id), read_world(get_connection(), get_storage_dir()).units
    lists: Dict[str, List[Dict[str, Any]]] = {}
    for entry in variant_sync.items_of(variant_sync.carried_out(journal), {**now, **journal.before}, journal.after):
        lists.setdefault(entry["change"], []).append(entry)
    return [f"{word}: {_named(entry)}" + (f": {', '.join(entry['fields'])}" if change == "changed" else "")
            for change, word in (("deleted", "went"), ("new", "came"), ("changed", "changed")) for entry in lists.get(change, ())]


def counts_of_sync(sync_id: int) -> str:
    """"2 new, 1 changed"."""
    from app.core.db import get_connection
    row = get_connection().execute("SELECT counts FROM variant_syncs WHERE id=?", (sync_id,)).fetchone()
    counts = json.loads(row[0])
    return ", ".join(f"{counts[key]} {key}" for key in ("new", "changed", "deleted", "parked") if counts.get(key)) or "nothing here changed, only what it is compared with"


def came_with_sync(sync_id: int) -> List[str]:
    """The characters a sync brought, whom its undo retires."""
    from app.core import variant_release, variant_undo
    return sorted(variant_undo.came_with(_journal_of(sync_id)) & variant_release.released_here())


def touched_by_sync(sync_id: int) -> Set[Tuple[str, str]]:
    """The targets of journal rows a sync wrote something of."""
    out: Set[Tuple[str, str]] = set()
    for kind, ident, _ in _journal_of(sync_id).units:
        while (above := parent_of(kind, ident)) is not None:
            kind, ident = above
        for target, unit_kind in UNIT_KINDS.items():
            if unit_kind == kind and target not in ("walk_bounds", "world_setting"):
                out.add((target, ident))
        if kind == "settings":
            out.add(("walk_bounds", "world"))
        elif kind == "config":
            out |= {("world_setting", name) for name in ("atmosphere", "atmosphere_zones", "backdrop")}
    return out


# --- hiding --------------------------------------------------------------------------------------------------------------

def _hide_light(step: Any, ident: str, line: str) -> str:
    place, room, light = parts_of("room_light", ident)
    from app.models.world import get_location_by_id
    found, _ = _find_room_light(get_location_by_id(place) or {}, light)
    if found is None or str(found["id"]) != room:
        raise ToolRefusal(f"the light {light} exists in another room of {place} as well — delete_light")
    return _delete_light(step, {"location_id": place, "id": light})


#: Kind -> the deletion of World Dev for it, whose inverse brings the object back exactly.
_HIDES: Dict[str, Callable[[Any, str, str], str]] = {
    "place": lambda step, ident, line: _delete_location_row(step, ident, line, empty=True),
    "terrain_area": lambda step, ident, line: _delete_area(step, {"kind": "terrain", "id": ident}),
    "height_area": lambda step, ident, line: _delete_area(step, {"kind": "height", "id": ident}),
    "world_prop": lambda step, ident, line: _delete_world_prop(step, {"id": ident}),
    "world_light": lambda step, ident, line: _delete_light(step, {"id": ident}),
    "scenery": lambda step, ident, line: _delete_scenery(step, {"id": ident}),
    "terrain_type": lambda step, ident, line: _delete_earlier_terrain_type(step, ident, {}, line),
    "placement": lambda step, ident, line: _remove_room_prop(step, dict(zip(("location_id", "room_id", "place_id"), parts_of("placement", ident)))),
    "facade_sign": lambda step, ident, line: _detach_sign(step, dict(zip(("location_id", "id"), parts_of("facade_sign", ident)))),
    "room_light": _hide_light}


@_variant_tool("hide_base_object", "hide_base_object{kind, id}",
               f"delete ONE object of the base here, now ({', '.join(_HIDES)}): it stays hidden after every sync, the base keeps it; the discard brings it back", write=True)
def _hide_base_object(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_base
    from app.core.variant_names import called, named
    _only_keys(args, {"kind", "id"}, "hide_base_object")
    kind, ident = _kind_and_id(args, required=True)
    if kind not in _HIDES:
        raise ToolRefusal(f"World Dev cannot bring a {kind} back exactly, so it hides none — an admin deletes it in Game-Admin; it hides: {', '.join(_HIDES)}")
    outer = one = (kind, ident)
    while (above := parent_of(*outer)) is not None:
        outer = above
    base, now = variant_base.object_base(*outer), variant_base.object_now(*outer)
    if (*one, PRESENT) not in now:
        raise ToolRefusal(f"no {kind} {ident!r} here" + (": it is hidden already" if (*one, PRESENT) in base else " — use kind and id exactly as listed"))
    if (*one, PRESENT) not in base:
        raise ToolRefusal(f"the base does not have {kind} {ident!r}, it is only here: there is nothing to hide — delete it with the tool of its kind, or give it up with reset_to_base")
    states = _states(base, now)
    entry = named([(*one, PRESENT)], now, base)[0]
    mine = [inner for inner, mark in states.items() if mark == ONLY_HERE and lies_in(inner, one)]
    if mine:
        raise ToolRefusal(f"{_named(entry)} holds what only this world has, and that would go with it: {_few([called(row) for row in named([(*inner, PRESENT) for inner in mine], now)])}")
    if kind == "place" and (media := _location_media(ident)):
        raise ToolRefusal(f"{_named(entry)} has images or models ({', '.join(media)}) World Dev could not bring back — an admin deletes it in Game-Admin")
    own = any(mark == OWN and lies_in(inner, one) for inner, mark in states.items())
    step.adds = " — hidden here, the base keeps it" + ("; the own values it had here went with it" if own else "")
    line = _HIDES[kind](step, ident, f"deleted {_named(entry)}")
    return marked(line, step.adds)
