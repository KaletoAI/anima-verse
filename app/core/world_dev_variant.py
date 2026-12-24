"""World Dev in a variant: the tools that read where it stands, and what a line says about an object that is not as the base built it.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 8. In an ordinary world nothing of this shows: no tool, no manual section, no mark, no query
(``ToolSpec.only_in``, world_dev_tools.available). The tools are registered when this module is imported, at the end of world_dev_tools.

* The ids in the lists are those of core.variant_units. An object that lies in something has the ids of that in front ("place/room/placement"); behind it
  stand the arguments the other tools take for it.
* **The mark of a write** is found by comparing the one object with B right then (:func:`look` before it, :func:`mark_of_write` after it): of what the
  write changed, does anything differ from the base. It stands in the line the journal keeps.
* **The marks of a list** (:func:`marks`) compare the whole world once.
* A refusal of the variant modules is an answer to the model (:func:`answered`): let through, it would end the turn and undo it.
"""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import AbstractSet, Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence

from app.core import world_dev_tools as wt, write_gate
from app.core.build_names import Refusal
from app.core.log import get_logger
from app.core.variant_units import CACHES, GROUPS, OF_THE_BASE, ORDER, PARENTS, PRESENT, RECORDS, Object, Units, lies_in, object_id, parent_of, parts_of, same

logger = get_logger("world_dev_variant")

OWN, ONLY_HERE, INSIDE = " · own version", " · only here", " · own version inside"
#: Kind of a journal row -> kind of the object. The others are no part of the build.
UNIT_KINDS = {"location": "place", "terrain": "terrain_area", "height": "height_area", "quest_template": "quest", "walk_bounds": "settings", "world_setting": "config",
              **{kind: kind for kind in ("character", "world_prop", "prop", "terrain_type", "item", "rule", "world_light", "scenery", "building_style")}}
#: Kinds that are no object but a bag of values: only the values themselves are told apart.
_BAGS = ("config", "world_setup", "settings")
#: What lies in a room changes with play, and a cache is nobody's.
_SILENT = ("room_item", *CACHES)
KINDS = tuple(sorted({*(record.kind for record in RECORDS.values()), *PARENTS, *_BAGS, "prop", "ui_file", "door_model", "file", "character"}))
_ZONES = ("config", "", "atmosphere.zones")
_LINE_CHARS = 300


@contextmanager
def answered() -> Iterator[None]:
    """What the variant modules refuse, and a base that cannot be reached, as the refusal of a tool."""
    try:
        yield
    except (Refusal, OSError) as e:
        raise wt.ToolRefusal(str(e)) from e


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
    out: Dict[Object, str] = {}
    for unit in {**base, **now}:
        one = unit[:2]
        if one in out or one[0] in _SILENT:
            continue
        in_base, here = (*one, PRESENT) in base, (*one, PRESENT) in now
        if in_base != here:
            out[one] = ONLY_HERE if here else ""
        elif unit[2] not in OF_THE_BASE.get(one[0], ()) and not same(unit, now.get(unit), base.get(unit)):
            out[one] = OWN
    return out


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
    states, around = _states(base, now), set()
    for one in states:
        above = parent_of(*one)
        while above is not None:
            around.add(above)
            above = parent_of(*above)
    return Marks(base, now, states, around)


# --- lines -------------------------------------------------------------------------------------------------------------

def _named(entry: Mapping[str, Any]) -> str:
    """One object: kind, id, its name, what it lies in, and the arguments of the other tools."""
    from app.core.variant_names import cut
    kind, ident = entry["kind"], entry["id"]
    name = entry["name"] or str(entry.get("type") or "").replace("_", " ")
    out = f"{kind} {ident}" if ident else kind
    if name and ident and name not in (ident, parts_of(kind, ident)[-1]):
        out += f' "{wt._short(name, 40)}"'
    if entry["inside"]:
        out += " in " + " › ".join(wt._short(cut(one), 40) for one in entry["inside"])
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
        if used + len(line) + 1 + rest > wt.MAX_RESULT_CHARS:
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
        return wt._tool(name, write, signature, summary, only_in=write_gate.applies)(tool)
    return deco


@_variant_tool("variant_status", "variant_status{}",
               "where this variant stands: its base, the last sync, an export that waits, the automatic, how much is not as the base has it, the characters of the base by state; "
               "read_manual{variants} explains the words")
def _variant_status(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page
    wt._only_keys(args, set(), "variant_status")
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


@_variant_tool("preview_variant_sync", "preview_variant_sync{}", "what a sync with the base would change now, object by object; writes nothing")
def _preview_variant_sync(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_sync
    wt._only_keys(args, set(), "preview_variant_sync")
    compared = variant_sync.compare()
    units, new = compared.world.units, compared.export.wanted.units
    lists: Dict[str, List[Dict[str, Any]]] = {}
    for entry in variant_sync.items_of(compared.plan, units, new):
        lists.setdefault(entry["change"], []).append(entry)
    words = {"deleted": "goes", "parked": "is parked", "changed": "changes", "new": "comes"}
    coming = [f"{len(lists[change])} {change}" for change in words if change in lists]
    head = [f"export {compared.export.number} of the base: " + (", ".join(coming) if coming else "a sync would change nothing"),
            f"stays as it is here: {_deviations_of(compared)}"]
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
    wt._only_keys(args, {"kind", "id"}, "list_variant_overrides")
    kind, ident = wt._str(args, "kind"), wt._str(args, "id")
    if kind is not None:
        wt._one_of({"kind": kind}, "kind", KINDS)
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
        raise wt.ToolRefusal(f"no {kind or 'object'} {ident!r} here or in the base — use an id of list_variant_overrides, e.g. <place>/<room> for a room")
    return found


def _value(value: Optional[str]) -> str:
    return "nothing" if value is None else wt._short(value, 100)


@_variant_tool("list_variant_conflicts", "list_variant_conflicts{}",
               "what base and variant changed differently since the last sync, value by value; own objects that stand wrongly since a change of the base; texts that name a character who is not here")
def _list_variant_conflicts(step: Any, args: Dict[str, Any]) -> str:
    from app.core import variant_page, variant_sync
    wt._only_keys(args, set(), "list_variant_conflicts")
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
    wt._only_keys(args, set(), "list_variant_characters")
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
