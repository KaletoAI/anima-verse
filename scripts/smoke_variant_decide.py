#!/usr/bin/env python3
"""Smoke: what an admin decides about conflicts and deviations of a variant (app/core/variant_decide.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_decide.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 5. Pure, on units written by hand; no world, no database. B is the base at the last
sync, N the base now, V the variant. After every decided plan the smoke carries it out (V and B as the plan says) and compares once more:
a decision that went through leaves an empty plan and its object is no conflict any more. Expected, from the definition (keep: B := N; take: V := N):

a) Rule r: text "old" / "base" / "ours", and its category "a" / "b" / "a". Without a decision: conflict on the text, the category b is taken.
   Keep: text stays "ours", B says "base", next time it is a deviation; category b. Take: "base"; nothing is left. Only r is decided about: rule s
   ("old"/"base2"/"mine") stays a conflict in both.
b) A deviation (B = N = "old", V = "ours"): take gives "old". Nothing else can be chosen.
c) The base deleted place P; in V its room R is renamed. Take: P and R go. Keep: they stay and are only here. A coin a player laid into R (an item
   that is not in B): in neither case a conflict of its own; with P it is dropped (the sync lays it elsewhere, smoke_variant_sync.py).
d) Both added rule x, "base" and "ours". Take: "base". Keep: "ours", a deviation next time.
e) Only here: rule y goes. Only here and shown by a world prop that stays: prop p stays, the decision is named as open and B is as it was.
f) Hidden: room R2 of place P comes back, with its name, and stands in the order where the base has it: [R1, R2].
g) The base deleted an item somebody holds: only "keep" can be chosen; then it is only here. Take is refused.
h) The small world of smoke_variant_plan.py: world prop w1 shows the lamp's variant "two" here ("one" in B and N); the base switches "two" off and
   calls the lamp "Light". That is a conflict of w1, and the lamp waits. Keep: "two" stays on, a deviation from now on, w1 still shows it, and the lamp
   is called "Light". Take: w1 shows "one", "two" is off, "Light".
   Own frames of the lamp's screen "two" and an own model; the base has other frames and a new model: one conflict, the frames. Take: frames and model
   are the base's. Keep: both stay. With frames alone in the base as they were, "take the base" of the deviation brings its model back as well.
   Own frames and an own size, other frames in the base. Take the frames: carried out, the model stays (its size is still another) and is out of date. Then
   the size: all is the base's. The size first: the same. Both at once: at once. The base made a hologram of the screen: one decision about all of it.
i) A decision about something that changed since, in V or in N, is refused; so is one about an object that is in no list.
j) Room item: the base takes 2 keys out of a room, V has 5 there and says they are hidden. Take: 5 stay, for players put 3 there; B forgets them.
k) Without a decision the plan is that of make_plan.
l) Every choice for every object in every case of smoke_variant_plan.py: carried out, either the object is in that list no more and there is nothing
   left to write, or the decision is named as open.
"""
import contextlib
import io
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import smoke_variant_plan as plans  # noqa: E402
from app.core.variant_decide import Decision, DecisionOutdated, States, about, choices, decide, mark  # noqa: E402
from app.core.variant_plan import Wanted, World, make_plan  # noqa: E402
from app.core.variant_units import ORDER, Joined  # noqa: E402

FAILURES = []


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def obj(kind, ident, **fields):
    return {(kind, ident, ""): True, **{(kind, ident, name.replace("__", ".")): value for name, value in fields.items()}}


def world(units, in_use=()):
    return World(units, Joined(), {}, frozenset(in_use))


class Case:
    def __init__(self, base, new, variant, in_use=(), waiting=()):
        self.b, self.n, self.v = base, Wanted(new, frozenset(waiting)), world(variant, in_use)
        self.plan = make_plan(self.b, self.n, variant, self.v.in_use)

    def decision(self, change, kind, ident, take):
        return Decision(change, kind, ident, take, mark(about(self.plan, change, (kind, ident)), States(self.b, self.n, self.v.units)))

    def after(self, *decisions):
        """V, B, the decided plan and the next one."""
        done = decide(self.b, self.n, self.v, [self.decision(*d) for d in decisions])
        variant = done.plan.target(self.v.units)
        base = {**self.b, **done.plan.base}
        base = {unit: value for unit, value in base.items() if value is not None}
        return variant, base, done, make_plan(base, self.n, variant, self.v.in_use)


def conflicts(plan):
    return [c[:3] for c in plan.conflicts]


def main():
    text, category = ("rule", "r", "text"), ("rule", "r", "category")
    print("a) both changed")
    case = Case({**obj("rule", "r", text="old", category="a"), **obj("rule", "s", text="old")},
                {**obj("rule", "r", text="base", category="b"), **obj("rule", "s", text="base2")},
                {**obj("rule", "r", text="ours", category="a"), **obj("rule", "s", text="mine")})
    other = ("rule", "s", "text")
    check("undecided", (conflicts(case.plan), case.plan.set), ([text, other], {category: "b"}))
    v, b, done, following = case.after(("conflict", "rule", "r", "variant"))
    check("keep", (v[text], v[category], b[text], done.open), ("ours", "b", "base", []))
    check("keep: a deviation next time", (following.empty, conflicts(following), following.own), (True, [other], [text]))
    v, b, done, following = case.after(("conflict", "rule", "r", "base"))
    check("take", (v[text], v[category], b[text], done.open), ("base", "b", "base", []))
    check("take: nothing is left", (following.empty, conflicts(following), following.own), (True, [other], []))
    v, _, _, following = case.after(("conflict", "rule", "r", "base"), ("conflict", "rule", "s", "variant"))
    check("both decided", (v[text], v[other], conflicts(following)), ("base", "mine", []))

    print("b) a deviation")
    case = Case(obj("rule", "r", text="old"), obj("rule", "r", text="old"), obj("rule", "r", text="ours"))
    v, b, _, following = case.after(("own", "rule", "r", "base"))
    check("take", (v[text], b[text], following.empty, following.own), ("old", "old", True, []))
    check("the only choice", choices(case.plan, "own", ("rule", "r")), ("base",))

    print("c) deleted in the base")
    place = {**obj("place", "P", name="Place"), ("place", "P", "rooms" + ORDER): ["R"]}
    room = ("room", "P/R", "name")
    coin = obj("room_item", "P/R/coin", quantity=3)
    case = Case({**place, **obj("room", "P/R", name="Room")}, {}, {**place, **obj("room", "P/R", name="Ours"), **coin})
    check("one conflict", conflicts(case.plan), [("place", "P", "")])
    v, b, done, following = case.after(("conflict", "place", "P", "base"))
    check("take", (v, b, done.open, following.empty), ({}, {}, [], True))
    v, b, done, following = case.after(("conflict", "place", "P", "variant"))
    check("keep", (v == case.v.units, b, following.empty, conflicts(following), ("place", "P") in following.added), (True, {}, True, [], True))

    print("d) the same id")
    new = ("rule", "x", "text")
    case = Case({}, obj("rule", "x", text="base"), obj("rule", "x", text="ours"))
    check("undecided", conflicts(case.plan), [("rule", "x", "")])
    v, b, _, following = case.after(("conflict", "rule", "x", "base"))
    check("take", (v[new], b[new], following.empty, conflicts(following)), ("base", "base", True, []))
    v, b, _, following = case.after(("conflict", "rule", "x", "variant"))
    check("keep", (v[new], b[new], following.empty, conflicts(following), following.own), ("ours", "base", True, [], [new]))

    print("e) only here")
    v, b, _, following = Case({}, {}, obj("rule", "y", text="ours")).after(("only_here", "rule", "y", "base"))
    check("it goes", (v, b, following.empty), ({}, {}, True))
    shown = obj("world_prop", "w", prop_id="p")
    case = Case({}, {}, {**obj("prop", "p", name="Lamp"), **shown})
    v, b, done, following = case.after(("only_here", "prop", "p", "base"))
    check("shown by what stays", (v == case.v.units, b, [d.about for d in done.open]), (True, {}, [("prop", "p")]))
    v, _, done, _ = case.after(("only_here", "prop", "p", "base"), ("only_here", "world_prop", "w", "base"))
    check("together they go", (v, done.open), ({}, []))

    print("f) hidden")
    order = ("place", "P", "rooms" + ORDER)
    full = {**obj("place", "P", name="Place"), order: ["R1", "R2"], **obj("room", "P/R1", name="One"), **obj("room", "P/R2", name="Two")}
    case = Case(full, full, {**obj("place", "P", name="Place"), order: ["R1"], **obj("room", "P/R1", name="One")})
    check("undecided", (case.plan.empty, case.plan.hidden), (True, [("room", "P/R2")]))
    v, b, done, following = case.after(("hidden", "room", "P/R2", "base"))
    check("it is back", (v, b, done.open, following.empty, following.hidden), (full, full, [], True, []))

    print("g) an item somebody holds")
    case = Case(obj("item", "key", name="Key"), {}, obj("item", "key", name="Key"), in_use=["key"])
    check("the only choice", choices(case.plan, "conflict", ("item", "key")), ("variant",))
    v, b, _, following = case.after(("conflict", "item", "key", "variant"))
    check("keep", (v == case.v.units, b, conflicts(following), following.added), (True, {}, [], [("item", "key")]))
    refused("take", lambda: case.after(("conflict", "item", "key", "base")))

    print("h) a variant the base has switched off")
    pick, name, active = ("world_prop", "w1", "variant"), ("prop", "lamp", "name"), (*plans.SCREEN_B, "active")

    def base_side(small):
        small["lamp"].update(name="Light")
        small["lamp"]["model_variants"][1].update(active=False)
    case = Case(plans.units(), plans.units(base_side), plans.units(lambda small: small["world_props"][0].update(variant=1)))
    check("undecided: w1 is the conflict and the lamp waits", (conflicts(case.plan), name in case.plan.set), ([pick], False))
    v, _, done, following = case.after(("conflict", "world_prop", "w1", "variant"))
    check("keep", (v[pick], v.get(active), v[name], conflicts(following), sorted(following.own)), (plans.B, None, "Light", [], sorted([pick, active])))
    v, _, done, following = case.after(("conflict", "world_prop", "w1", "base"))
    check("take", (v[pick], v[active], v[name], conflicts(following), following.own, done.open), (plans.A, False, "Light", [], [], []))

    def screen(text, version):
        def change(small):
            small["lamp"]["model_variants"][1]["screen"].update(frames=[{"text": text}])
            small["files"]["props/lamp/model-v2_1.glb"] = plans.file("model", version)
        return plans.units(change)
    frames, model = (*plans.SCREEN_B, "screen.frames"), (*plans.SCREEN_B, "#files")
    ours, theirs = screen("SHUT", 7), screen("SALE", 2)
    case = Case(plans.units(), theirs, ours)
    check("own frames: one conflict", conflicts(case.plan), [frames])
    v, _, done, following = case.after(("conflict", *plans.SCREEN_B, "base"))
    check("take: the model too", (v[frames], v[model], following.empty, following.own, done.open), (theirs[frames], theirs[model], True, [], []))
    v, _, _, following = case.after(("conflict", *plans.SCREEN_B, "variant"))
    check("keep: the model too", (v[frames], v[model], conflicts(following)), (ours[frames], ours[model], []))
    v, _, _, following = Case(plans.units(), plans.units(), ours).after(("own", *plans.SCREEN_B, "base"))
    check("a deviation given up: the model too", (v[frames], v[model], following.own), (plans.units()[frames], plans.units()[model], []))

    def of(version, frames="OPEN", size=(1, 1), hologram=False):
        def change(small):
            entry = small["lamp"]["model_variants"][1]
            entry["screen"].update(frames=[{"text": frames}], size_m=list(size))
            if hologram:
                entry["hologram"] = {"source": {"glyph": "bowl"}, "size_m": [1, 1]}
                del entry["screen"]
            small["files"]["props/lamp/model-v2_1.glb"] = plans.file("model", version)
        return plans.units(change)
    size, ours, theirs = (*plans.SCREEN_B, "screen.size_m"), of(7, "SHUT", (3, 2)), of(2, "SALE")
    case = Case(plans.units(), theirs, ours)
    v, b, done, following = case.after(("conflict", *plans.SCREEN_B, "base"))
    check("frames alone: carried out, the model stays and is out of date", (v[frames], v[size], v[model], done.open, done.plan.stale_media),
          (theirs[frames], [3, 2], ours[model], [], [plans.SCREEN_B]))
    v, _, done, following = Case(b, theirs, v).after(("own", *plans.SCREEN_B, "base"))
    check("then the size: all is the base's", (v[size], v[model], done.open, following.empty, following.own), ([1, 1], theirs[model], [], True, []))
    v, b, done, following = case.after(("own", *plans.SCREEN_B, "base"))
    check("the size alone", (v[frames], v[size], v[model], done.open), (ours[frames], [1, 1], ours[model], []))
    v, b, done, following = case.after(("own", *plans.SCREEN_B, "base"), ("conflict", *plans.SCREEN_B, "base"))
    check("both", (v[frames], v[size], v[model], done.open, following.empty, following.own), (theirs[frames], [1, 1], theirs[model], [], True, []))
    turned = of(2, hologram=True)
    case = Case(plans.units(), turned, of(7, "SHUT"))
    v, b, done, following = case.after(("conflict", *plans.SCREEN_B, "base"))
    check("a hologram there, take: nothing of the screen is left", ({u: x for u, x in v.items() if u[0] == "prop_variant"}, done.open, following.empty),
          ({u: x for u, x in turned.items() if u[0] == "prop_variant"}, [], True))
    v, b, done, following = case.after(("conflict", *plans.SCREEN_B, "variant"))
    check("keep: nothing of the hologram has come", (v == case.v.units, conflicts(following)), (True, []))

    print("i) out of date")
    before = Case(obj("rule", "r", text="old"), obj("rule", "r", text="base"), obj("rule", "r", text="ours"))
    old = before.decision("conflict", "rule", "r", "base")
    for label, new_text, own in (("V moved on", "base", "ours 2"), ("N moved on", "base 2", "ours")):
        refused(label, lambda: decide(before.b, Wanted(obj("rule", "r", text=new_text), frozenset()), world(obj("rule", "r", text=own)), [old]))  # noqa: B023
    refused("in no list", lambda: decide(before.b, before.n, before.v, [old._replace(object_id="zz")]))
    check("still the same: accepted", decide(before.b, before.n, before.v, [old]).plan.set, {text: "base"})

    print("j) things in a room")
    room_of = {**place, **obj("room", "P/R", name="Room")}
    case = Case({**room_of, **obj("room_item", "P/R/key", quantity=2)}, room_of, {**room_of, **obj("room_item", "P/R/key", quantity=5, hidden=True)})
    check("undecided", conflicts(case.plan), [("room_item", "P/R/key", "")])
    v, b, done, following = case.after(("conflict", "room_item", "P/R/key", "base"))
    check("take", (v[("room_item", "P/R/key", "quantity")], ("room_item", "P/R/key", "") in b, conflicts(following), done.open), (5, False, [], []))

    print("k) no decision")
    check("the same plan", decide(case.b, case.n, case.v, []).plan, case.plan)
    print("l) the cases of the plan")
    every_case()
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


def every_case():
    cases, plan_of = [], plans.plan_of

    def noted(label, base=None, new=None, variant=None, in_use=(), waiting=()):
        cases.append((label, *(one if isinstance(one, dict) else plans.units(one) for one in (base, new, variant)), set(in_use), set(waiting)))
        return plan_of(label, base, new, variant, in_use, waiting)
    plans.plan_of = noted
    with contextlib.redirect_stdout(io.StringIO()):
        plans.main()
    plans.plan_of = plan_of
    left, decided = [], 0
    for label, base, new, variant, in_use, waiting in cases:
        case = Case(base, new, variant, in_use, waiting)
        lists = {"conflict": [c[:2] for c in case.plan.conflicts], "own": [u[:2] for u in case.plan.own], "only_here": case.plan.added, "hidden": case.plan.hidden}
        for change, objects in lists.items():
            for one in dict.fromkeys(objects):
                for take in choices(case.plan, change, one):
                    decided += 1
                    done = decide(case.b, case.n, case.v, [case.decision(change, *one, take)])
                    b, v = plans.carried_out(done.plan, base, variant)
                    following = make_plan(b, case.n, v, in_use)
                    if not done.open and (about(following, change, one) or not following.empty):
                        left.append((label, change, one, take))
    check("nothing is left", (left, decided > 80), ([], True))


def refused(label, work):
    try:
        work()
        check(label, "accepted", "refused")
    except DecisionOutdated as e:
        check(label, "not as it was" in str(e))


if __name__ == "__main__":
    sys.exit(main())
