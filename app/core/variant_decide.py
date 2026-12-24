"""What an admin decides about the conflicts and deviations of a variant, as part of a sync (core.variant_sync) or of its preview.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 5: "keep the variant" sets B to N, "take the base" writes N. Nothing is
stored: a decision changes B for ONE comparison, and the ordinary plan does the rest. So a decision follows the same rules as everything else
(what is pointed to stays, an item somebody holds stays), is written in the same transaction and taken back by the same undo.

    keep the variant   B' = N    the variant's value is a deviation from now on, and no conflict any more
    take the base      B' = V    as if nobody had changed it here: N is taken

A decision is about one object in one list (:data:`CHOICES`), or about a single field a list of conflicts or own versions names there, and
carries the :func:`mark` of what the admin saw. When the base or the variant says something else by now, it is refused; what they say about other
fields does not matter. What goes together goes together for a single field as well: a prop and its variant, a model and all it is made from.
Decisions of one request that contradict each other are refused (:class:`Contradiction`).

The base's model comes with its frames, sign or screen, unless something else here still describes the model otherwise: then the
variant's own stays until somebody builds it anew (``stale_media``), and the decision is carried out all the same.

"Take the base" about a deleted room lets the variant's additions in it go with it: nothing of them is parked.

An own picture of a place that goes is taken out of the backgrounds, and what was put aside for it is seen again (core.variant_pictures).

What players laid into rooms is never part of a decision about the room or place around it.

Pure: no database, no storage; only a refusal about an area looks up what its ground is called (core.variant_names).
"""
import hashlib
import json
from dataclasses import replace
from typing import Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core.build_names import Refusal
from app.core.variant_names import called, named
from app.core.variant_pictures import given_up
from app.core.variant_plan import IN_USE, PARKED, Plan, Wanted, World, as_the_base_has_it, describes_model, is_another_thing, keeps_model, make_plan, one_size
from app.core.variant_units import CACHES, FILES, ID_LISTS, NOT_COMPARED, ORDER, PRESENT, Object, Unit, Units, object_id, parent_of, parts_of, same, showing

BASE, VARIANT = "base", "variant"
#: List -> what can be decided there. To keep a deviation needs no decision.
CHOICES: Dict[str, Tuple[str, ...]] = {"conflict": (BASE, VARIANT), "own": (BASE,), "only_here": (BASE,), "hidden": (BASE,)}

#: What says whether a prop variant can be shown (variant_units: active, with a mesh, not by season).
_SHOWABLE = ("active", "seasons", FILES)


class DecisionOutdated(Refusal):
    """What was decided about is not what is there."""


class Contradiction(Refusal):
    """Two decisions of one request cannot both be carried out."""


class Decision(NamedTuple):
    """``field``: "" for all the list names of the object."""
    change: str
    kind: str
    object_id: str
    take: str
    mark: str
    field: str = ""

    @property
    def about(self) -> Object:
        return self.kind, self.object_id


class Decided(NamedTuple):
    """``base`` is what the plan compared with. ``plan.base`` is complete: it says what B is afterwards for the decided units too. ``open``:
    decisions for the base that something stands in the way of."""
    plan: Plan
    base: Units
    open: List[Decision]


class States:
    """B, N and V, and what lies in what."""

    def __init__(self, base: Units, new: Wanted, variant: Units):
        self.b, self.n, self.v = base, as_the_base_has_it(base, new), variant
        self.units: Dict[Object, List[Unit]] = {}
        for unit in {**self.b, **self.n, **self.v}:
            self.units.setdefault(unit[:2], []).append(unit)
        self.inside: Dict[Object, List[Object]] = {}
        for one in self.units:
            above = parent_of(*one)
            if above in self.units:
                self.inside.setdefault(above, []).append(one)

    def tree(self, one: Object) -> Iterator[Object]:
        yield one
        for child in self.inside.get(one, ()):
            yield from self.tree(child)


def about(plan: Plan, change: str, one: Object, field: str = "") -> List[Unit]:
    """The units a list names for this object; [(``one``, "")] when it is about the whole of it, [] when it does not name it. With a ``field`` that one
    alone; with the files of a model whatever else of the list it is made from."""
    if field:
        return single(about(plan, change, one), field)
    if change == "conflict":
        return sorted({conflict[:3] for conflict in plan.conflicts if conflict[:2] == one})
    if change == "own":
        return sorted({unit for unit in plan.own if unit[:2] == one})
    return [(*one, PRESENT)] if one in {"only_here": plan.added, "hidden": plan.hidden}.get(change, ()) else []


def single(named: Sequence[Unit], field: str) -> List[Unit]:
    """Of the units a list names for an object, those a decision about this field alone is about."""
    return [unit for unit in named if unit[2] == field or field == FILES and describes_model(unit)] if any(unit[2] == field for unit in named) else []


def choices(plan: Plan, change: str, one: Object) -> Tuple[str, ...]:
    """An item somebody holds cannot go, nor can the prop of something parked."""
    held = change == "conflict" and any(c[:3] == (*one, PRESENT) and c.reason in (IN_USE, PARKED) for c in plan.conflicts)
    return (VARIANT,) if held else CHOICES.get(change, ())


def _together(units: Iterable[Unit], states: States) -> List[Unit]:
    """With what goes along: a prop and its variant are one decision, so is a screen the base made a hologram of, and so is the size
    that one side has by hand and the other as it was built."""
    out = set(units)
    for one in {unit[:2] for unit in units if describes_model(unit)}:
        described = [unit for unit in states.units[one] if describes_model(unit)]
        if is_another_thing(described, states.b, states.n, states.v):
            out |= set(described)
    for unit in list(out):
        if unit[2] in ("prop_id", "variant"):
            out |= {(*unit[:2], field) for field in ("prop_id", "variant")} & set(states.units[unit[:2]])
        size = one_size(states.units[unit[:2]], states.n, states.v)
        if unit in size:
            out |= set(size)
    return sorted(out)


def _concerned(units: List[Unit], states: States) -> List[Unit]:
    if any(unit[2] == PRESENT for unit in units):
        return [unit for part in states.tree(units[0][:2]) if part[0] not in CACHES for unit in states.units[part]
                if part == units[0][:2] or part[0] != "room_item"]
    return _together(units, states)


def mark(units: List[Unit], states: States) -> str:
    """A short name for what all three sides say about these units and what is in them; and for the variant's model, when it would go with what describes it."""
    concerned = _concerned(units, states)
    said = [(unit, states.b.get(unit), states.n.get(unit), states.v.get(unit)) for unit in sorted(concerned)
            if unit[2] not in NOT_COMPARED.get(unit[0], ())]
    models = [(one, *((states.v.get((*one, FILES)) or {}).get(key) for key in ("files", "selected"))) for one in sorted({unit[:2] for unit in concerned if describes_model(unit)})]
    return hashlib.sha256(json.dumps(_one_form([said, models]), sort_keys=True, default=str).encode()).hexdigest()[:16]


def _one_form(value: Any) -> Any:
    """3.0 becomes 3: a writer of the core may store the one as the other. true is no number."""
    if isinstance(value, dict):
        return {key: _one_form(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [_one_form(one) for one in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


class _Shifted:
    """B while decisions are worked into it."""

    def __init__(self, states: States):
        self.states, self.base = states, dict(states.b)
        self.kept: List[Unit] = []                              # follow N, whatever the plan says
        self.taken: List[Tuple[Decision, List[Unit]]] = []      # follow N when the variant does

    def _say(self, unit: Unit, side: Units) -> None:
        if side.get(unit) is None:
            self.base.pop(unit, None)
        else:
            self.base[unit] = side[unit]

    def concerned(self, decision: Decision, units: List[Unit]) -> List[Unit]:
        concerned = _concerned(units, self.states)
        return self._to_keep(units, concerned) if decision.take == VARIANT else concerned

    def apply(self, decision: Decision, units: List[Unit]) -> None:
        concerned = self.concerned(decision, units)
        if decision.take == VARIANT:
            for unit in concerned:
                self._say(unit, self.states.n)
            self.kept += concerned
            return
        states, one = self.states, decision.about
        for unit in concerned:
            if unit[0] != "room_item" or unit[2] not in NOT_COMPARED["room_item"]:      # what players took or laid down stays theirs
                self._say(unit, states.v)
        if concerned and units[0][2] == PRESENT:
            for part in states.tree(one):       # what the base laid there: as it lies, but for how many and where
                if part[0] == "room_item" and part != one and (*part, PRESENT) in states.b and (*part, PRESENT) in states.v:
                    for unit in states.units[part]:
                        if unit[2] not in NOT_COMPARED["room_item"]:
                            self._say(unit, states.v)
        if decision.change == "hidden":
            self._forget_place_in_order(one)
        self.taken.append((decision, concerned))

    def settle_models(self) -> None:
        """After all decisions: the base's model comes with its description, as soon as nothing here describes it otherwise."""
        states = self.states
        for at, (decision, units) in enumerate(self.taken):
            one, files = decision.about, (*decision.about, FILES)
            if not any(map(describes_model, units)):
                continue
            if keeps_model([unit for unit in states.units[one] if describes_model(unit)], self.base, states.n, states.v):
                self._say(files, states.b)
                self.taken[at] = decision, [unit for unit in units if unit != files]
                if decision.field == FILES:     # it was about the model, which cannot come: then nothing it is made from goes either
                    others = {unit for other, theirs in self.taken if other is not decision for unit in theirs}
                    for unit in set(units) - others:
                        self._say(unit, states.b)
                    self.taken[at] = decision, [files]
            else:
                self._say(files, states.v)
                self.taken[at] = decision, list(dict.fromkeys([*units, files]))

    def _to_keep(self, units: List[Unit], concerned: List[Unit]) -> List[Unit]:
        states = self.states
        for unit in units:
            if unit[2] != PRESENT:
                concerned = concerned + self._what_shows(unit)
            elif unit not in states.n:  # with the base's things in it, for nothing of it is the base's any more
                concerned = concerned + [u for part in states.tree(unit[:2]) if part[0] == "room_item" for u in states.units[part]]
        return concerned

    def _what_shows(self, pick: Unit) -> List[Unit]:
        """To go on showing a prop variant the base has switched off, that variant has to stay switched on: a deviation of its own."""
        states, value = self.states, self.states.v.get(pick)
        if value is None:
            return []
        shown = [(states.v.get((*pick[:2], "prop_id")), value)] if pick[2] == "variant" else [
            (prop, entry.get("variant")) for prop, entry in showing(pick[0], pick[2], value)]
        return [unit for prop, picked in shown for unit in states.units.get(("prop_variant", object_id(str(prop), str(picked))), ())
                if unit[2] in _SHOWABLE and (unit[2] != FILES or unit not in states.n)]

    def _forget_place_in_order(self, one: Object) -> None:
        """As a new one it needs its place in the order of what it is in."""
        above = parent_of(*one)
        for name, (kind, _) in ID_LISTS.get(above[0] if above else "", {}).items():
            order = (*above, name + ORDER) if above else None
            if kind == one[0] and self.base.get(order):
                self.base[order] = [ident for ident in self.base[order] if ident != parts_of(*one)[-1]]


def outdated(plan: Plan, states: States, decisions: Sequence[Decision]) -> List[Decision]:
    """Those about something else than what is there. ``plan`` is the one without decisions."""
    def fits(one: Decision) -> bool:
        units = about(plan, one.change, one.about, one.field)
        return bool(units) and one.take in choices(plan, one.change, one.about) and mark(units, states) == one.mark
    return [one for one in decisions if not fits(one)]


def _refuse_contradictions(concerned: Sequence[Tuple[Decision, List[Unit]]], *states: Units) -> None:
    """Without a field in it a request means what its lists say: they are about different things."""
    whole = {(decision.change, decision.about) for decision, _ in concerned if not decision.field}
    takes: Dict[Unit, Set[str]] = {}
    for decision, units in concerned:
        if decision.field and (decision.change, decision.about) in whole:
            raise Contradiction("{name}: you decided about all of it and about a single field of it as well. Only one of the two can count.",
                                name=_called(decision, *states))
        for unit in units:
            takes.setdefault(unit, set()).add(decision.take)
    for decision, units in concerned:
        if decision.field and any(len(takes[unit]) > 1 for unit in units):
            raise Contradiction("{name}: you decided differently about things that belong together. Decide the same for all of them.", name=_called(decision, *states))


def _called(decision: Decision, *states: Units) -> str:
    return called(named([(*decision.about, PRESENT)], *states)[0])


def decide(base: Units, new: Wanted, world: World, decisions: Sequence[Decision]) -> Decided:
    """The plan of a sync with these decisions in it. DecisionOutdated when one is about something else than what is there, Contradiction when they do
    not go together."""
    plan = make_plan(base, new, world.units, world.in_use, world.parked_props)
    if not decisions:
        return Decided(plan, base, [])
    states, names = States(base, new, world.units), (world.units, new.units, base)
    for decision in outdated(plan, states, decisions):
        raise DecisionOutdated("{name} is not as it was when you decided about it. Look at the preview again and decide anew.",
                               name=_called(decision, *names))
    shifted = _Shifted(states)
    about_what = [(decision, about(plan, decision.change, decision.about, decision.field)) for decision in decisions]
    _refuse_contradictions([(decision, shifted.concerned(decision, units)) for decision, units in about_what], *names)
    for decision, units in about_what:
        shifted.apply(decision, units)
    shifted.settle_models()
    decided = {unit for _, units in shifted.taken for unit in units} | set(shifted.kept)
    pictures = [parts_of(*one.about) for one in decisions if one.kind == "gallery_image" and one.take == BASE]
    seen = {unit: value for unit, value in given_up(pictures, base, states.n, world.units).items() if unit not in decided}
    after = make_plan(shifted.base, Wanted(states.n, frozenset(), new.blocked), {**world.units, **seen}, world.in_use, world.parked_props)
    after = replace(after, set={**{unit: value for unit, value in seen.items() if unit not in after.drop}, **after.set})
    target, said = after.target(world.units), dict(after.base)

    def follow(unit: Unit) -> None:
        if unit not in said and base.get(unit) != states.n.get(unit):
            said[unit] = states.n.get(unit)

    for unit in shifted.kept:
        follow(unit)
    in_the_way = []
    for decision, units in shifted.taken:
        taken = [unit in after.base or same(unit, target.get(unit), states.n.get(unit)) for unit in units]
        if all(taken):
            for unit in units:
                follow(unit)
        else:
            in_the_way.append(decision)
    return Decided(replace(after, base=said), shifted.base, in_the_way)


def parse(entries: Optional[Iterable[Mapping[str, Any]]]) -> List[Decision]:
    """The decisions of a request, each object and each field once per list. A field decided both ways stays in it twice, to be refused."""
    found = [Decision(e["change"], e["kind"], e["id"], e["take"], e["mark"], e.get("field", "")) for e in entries or ()]
    return list({(one.change, one.about, one.field, one.field and one.take): one for one in found}.values())
