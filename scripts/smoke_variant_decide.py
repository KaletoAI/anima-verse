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
   left to write, or the decision is named as open. The same for every single field of every object, where besides no other deviation is lost. (The size of
   a screen that is 5 m wide here is three fields and goes back as one: the base has it as it was built.)
m) One field. "" means all of it, as above; what goes together goes together all the same.
   Rule r, own text and own category ("old"/"a" in the base): take the text: "old", the category stays own. Both changed ("base"/"b" there): keep the text, take
   the category: "ours", "b". The base changes the category after somebody decided about the text: still good, and one about all of r is out of date.
   Lamp l1 was moved and turned here and has a height tag of its own: take its position, the tag stays. Sign "two", own text, own letters' build, own model: take
   the text: the build stays own, and so the model, which is out of date. Screen with own frames, size and model: the same with the frames; then the size alone brings the
   model as well. The model alone: it is made from frames and size, so all three are the base's. Own frames and own model only: the frames bring the model.
   Own size and model and a conflict about the frames: the model cannot come, the size stays too, and the decision is named as open. With the frames
   decided for the base in the same request all is the base's.
n) What contradicts itself is refused, and nothing is planned. All of r and its text. World prop w1 shows a table in the base and the lamp's variant "two" here, which the base
   switches off: prop and variant are own, and the variant is a conflict as well. Prop back to the base and the variant kept: they belong together, refused. "two" is off in the base and
   on here, w1 shows "one", "three" and here "two". To keep that pick and give up that "two" is on: refused, for w1 could not show it. Two fields of r, decided differently: fine; one field
   decided both ways: refused. A refusal names the object as the page does, with its own id behind it: rule r is "ours (r)", w1 is "Lamp (w1)", and a lamp in a room "Place › Hall › Lamp (l1)".
   A field the list does not name, and one of an object that is only here: out of date. All own versions of r and one field of its conflicts are two lists, and
   nothing in both: category "a", text kept. A screen's own frames and model: model 7 was seen, and there is a model 8 by now: a decision about the frames
   would take that one, so it is out of date. A new size does not matter to it.
o) A size is whole or not there. The table is a screen of 2 x 1 m, in the base with the size it was built with, here 5 x 1 x 2 by hand. Width given up, or all of it: it has the
   base's three sides again, and nothing is left. With a spec of 3 x 2 m of its own as well, and a model for it: the size that this gives. A light by hand is
   given up the same way. The light of any other prop is one value as well: the table has none in the base and a red one here. Its colour and brightness are one row, and given up nothing of it is left.
   As built in the base once, set on both sides now: width and height are two decisions.
p) A number is a number. The admin decided about lamp l1 at [3, 2]; the editor stores the same as [3.0, 2.0]: still good. 3.5 is another number: out of date. The same in the
   choice of a model that goes with what describes it. true is no 1.
"""
import contextlib
import io
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import smoke_variant_plan as plans  # noqa: E402
from app.core.variant_decide import Contradiction, Decision, DecisionOutdated, States, _concerned, about, choices, decide, mark, parse  # noqa: E402
from app.core.variant_plan import Wanted, World, make_plan  # noqa: E402
from app.core.variant_units import FILES, ORDER, Joined, same  # noqa: E402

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

    def decision(self, change, kind, ident, take, field=""):
        return Decision(change, kind, ident, take, mark(about(self.plan, change, (kind, ident), field), States(self.b, self.n, self.v.units)), field)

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
    print("m) one field")
    one_field()
    print("n) contradictions")
    contradictions()
    names()
    print("o) a size is whole")
    sizes()
    print("p) a number is a number")
    numbers()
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
    left, lost, decided, fields = [], [], 0, 0
    for label, base, new, variant, in_use, waiting in cases:
        case = Case(base, new, variant, in_use, waiting)
        lists = {"conflict": [c[:2] for c in case.plan.conflicts], "own": [u[:2] for u in case.plan.own], "only_here": case.plan.added, "hidden": case.plan.hidden}
        for change, objects in lists.items():
            for one in dict.fromkeys(objects):
                for take, field in [(take, unit[2]) for take in choices(case.plan, change, one) for unit in [("", "", ""), *about(case.plan, change, one)]]:
                    decided, fields = decided + 1, fields + bool(field)
                    done = decide(case.b, case.n, case.v, [case.decision(change, *one, take, field)])
                    b, v = plans.carried_out(done.plan, base, variant)
                    following = make_plan(b, case.n, v, in_use)
                    if not done.open and (about(following, change, one, field) or not following.empty):
                        left.append((label, change, one, take, field))
                    going = {(*one, FILES), *_concerned(about(case.plan, change, one, field), States(case.b, case.n, variant))}
                    if field:
                        lost += [(label, change, take, field, unit) for unit in (*case.plan.own, *conflicts(case.plan))
                                 if unit not in going and not same(unit, variant.get(unit), base.get(unit)) and not same(unit, variant.get(unit), v.get(unit))]
    check("nothing is left", (left, decided > 160, fields > 60), ([], True, True))
    check("a field takes nothing else along", lost, [])


def one_field():
    text, category = ("rule", "r", "text"), ("rule", "r", "category")
    old, here = obj("rule", "r", text="old", category="a"), obj("rule", "r", text="ours", category="c")
    case = Case(old, old, here)
    v, b, done, following = case.after(("own", "rule", "r", "base", "text"))
    check("an own text given up", (v[text], v[category], b == old, done.open, following.own, following.empty), ("old", "c", True, [], [category], True))
    there = obj("rule", "r", text="base", category="b")
    case = Case(old, there, here)
    v, b, done, following = case.after(("conflict", "rule", "r", "variant", "text"), ("conflict", "rule", "r", "base", "category"))
    check("one kept, one taken", (v[text], v[category], b == there, done.open, conflicts(following), following.own), ("ours", "b", True, [], [], [text]))
    v, _, _, following = case.after(("conflict", "rule", "r", "base", "text"))
    check("the other one is still open", (v[text], v[category], conflicts(following)), ("base", "c", [category]))
    single, whole = case.decision("conflict", "rule", "r", "base", "text"), case.decision("conflict", "rule", "r", "base")
    moved_on = Wanted({**there, category: "b2"}, frozenset())
    check("another field changes in the base: still good", decide(case.b, moved_on, case.v, [single]).plan.set, {text: "base"})
    refused("... and one about all of it is not", lambda: decide(case.b, moved_on, case.v, [whole]))
    refused("the field itself changes", lambda: decide(case.b, Wanted({**there, text: "base 2"}, frozenset()), case.v, [single]))
    refused("a field no list names", lambda: decide(case.b, case.n, case.v, [single._replace(field="zz")]))
    refused("a field of what is only here", lambda: Case({}, {}, here).after(("only_here", "rule", "r", "base", "text")))
    entry = {"change": "own", "kind": "rule", "id": "r", "take": "base", "mark": "x"}
    check("a request: each field once, and without one all of it", [d.field for d in parse([entry, {**entry, "field": "text"}, {**entry, "field": "text"}])], ["", "text"])

    place, tag = ("placement", "P/hall/l1", "#position"), ("placement", "P/hall/l1", "zz_tag")
    case = Case(plans.units(), plans.units(), plans.units(lambda w: plans.room(w, "hall")["layout"]["props"][1].update(at=[0.2, 0], yaw=30, zz_tag="low")))
    v, _, done, following = case.after(("own", "placement", "P/hall/l1", "base", "#position"))
    check("a position", (v[place], v[tag], done.open, following.own), (plans.units()[place], "low", [], [tag]))

    def sign(version, words, form):
        def change(small):
            entry = small["lamp"]["model_variants"][1]
            del entry["screen"]
            entry["sign"] = {"text": words, "form": form}
            small["files"]["props/lamp/model-v2_1.glb"] = plans.file("model", version)
        return plans.units(change)
    words, form, model = ((*plans.SCREEN_B, f) for f in ("#text", "#form", FILES))
    b, ours = sign(1, "OPEN", "flat"), sign(7, "SHUT", "raised")
    v, _, done, following = Case(b, b, ours).after(("own", *plans.SCREEN_B, "base", "#text"))
    check("the text of a sign", (v[words], v[form], v[model], done.open, done.plan.stale_media, sorted(following.own)),
          (b[words], ours[form], ours[model], [], [plans.SCREEN_B], sorted([form, model])))

    def screen(version, shown="OPEN", metres=(1, 1)):
        def change(small):
            small["lamp"]["model_variants"][1]["screen"].update(frames=[{"text": shown}], size_m=list(metres))
            small["files"]["props/lamp/model-v2_1.glb"] = plans.file("model", version)
        return plans.units(change)
    frames, size = ((*plans.SCREEN_B, f) for f in ("screen.frames", "screen.size_m"))
    b, ours = screen(1), screen(7, "SHUT", (3, 2))
    case = Case(b, b, ours)
    check("three values", sorted(case.plan.own), sorted([frames, size, model]))
    v, _, done, following = case.after(("own", *plans.SCREEN_B, "base", "screen.frames"))
    check("the frames of a screen", (v[frames], v[size], v[model], done.open, done.plan.stale_media, sorted(following.own)),
          (b[frames], [3, 2], ours[model], [], [plans.SCREEN_B], sorted([size, model])))
    v, _, done, following = Case(b, b, v).after(("own", *plans.SCREEN_B, "base", "screen.size_m"))
    check("... then the size: the model comes", (v == b, done.open, following.own, following.empty), (True, [], [], True))
    v, _, done, following = case.after(("own", *plans.SCREEN_B, "base", FILES))
    check("the model, with what it is made from", (v == b, done.open, following.own), (True, [], []))
    v, _, done, following = Case(b, b, screen(7, "SHUT")).after(("own", *plans.SCREEN_B, "base", "screen.frames"))
    check("own frames only: the model comes", (v == b, done.open, following.own), (True, [], []))
    there = screen(1, "SALE")
    case = Case(b, there, ours)
    check("a conflict beside it", (conflicts(case.plan), sorted(case.plan.own)), ([frames], sorted([size, model])))
    v, after, done, following = case.after(("own", *plans.SCREEN_B, "base", FILES))
    check("... the model cannot come: all stays", (v == ours, after == b, [(d.about, d.field) for d in done.open]), (True, True, [(plans.SCREEN_B, FILES)]))
    v, _, done, _ = case.after(("own", *plans.SCREEN_B, "base", FILES), ("conflict", *plans.SCREEN_B, "base", "screen.frames"))
    check("... both", (v == there, done.open), (True, []))


def contradictions():
    text = ("rule", "r", "text")
    case = Case(obj("rule", "r", text="old", category="a"), obj("rule", "r", text="base", category="b"), obj("rule", "r", text="ours", category="c"))
    for take in ("base", "variant"):
        refused(f"all of it and a field, {take}", lambda: case.after(("conflict", "rule", "r", "base"), ("conflict", "rule", "r", take, "text")), Contradiction, "ours (r): you decided about all of it")  # noqa: B023
    check("two fields, two answers", case.after(("conflict", "rule", "r", "base", "text"), ("conflict", "rule", "r", "variant", "category"))[0],
          {**case.v.units, text: "base"})

    both = [case.decision("conflict", "rule", "r", take, "text")._asdict() for take in ("base", "variant")]
    refused("one field, two answers", lambda: decide(case.b, case.n, case.v, parse([{**d, "id": d["object_id"]} for d in both])), Contradiction, "ours (r): you decided differently")

    def shows(prop, position, on=True, name="two"):
        def change(small):
            small["world_props"][0].update(prop_id=prop, variant=position)
            small["lamp"]["model_variants"][1].update(name=name, active=on)
        return plans.units(change)
    case = Case(shows("table", 0), shows("table", 0, on=False), shows("lamp", 1))
    one = ("world_prop", "w1")
    check("own, and a conflict as well", (conflicts(case.plan), sorted(case.plan.own)), ([(*one, "variant")], [(*one, "prop_id"), (*one, "variant")]))
    refused("a prop and its variant", lambda: case.after(("own", *one, "base", "prop_id"), ("conflict", *one, "variant", "variant")), Contradiction, "Lamp (w1): you decided differently")
    v, _, done, following = case.after(("own", *one, "base", "prop_id"))
    check("the prop brings its variant", (v == case.n.units, done.open, following.own), (True, [], []))
    lamps = lambda position, on: plans.units(lambda w: (w["world_props"][0].update(variant=position), w["lamp"]["model_variants"][1].update(active=on)))  # noqa: E731
    case = Case(lamps(0, False), lamps(1, False), lamps(1, True))       # position 1 is "three" where "two" is off
    check("switched on here, and shown", (conflicts(case.plan), case.plan.own), ([(*one, "variant")], [(*plans.SCREEN_B, "active")]))
    keep, off = ("conflict", *one, "variant", "variant"), ("own", *plans.SCREEN_B, "base", "active")
    refused("shown, and switched off", lambda: case.after(keep, off), Contradiction, "belong together")
    v, _, done, _ = case.after(("conflict", *one, "base", "variant"), off)
    check("both the base's", (v == case.n.units, done.open), (True, []))

    case = Case(obj("rule", "r", text="old", category="a"), obj("rule", "r", text="base", category="a"), obj("rule", "r", text="ours", category="c"))
    v, _, done, following = case.after(("own", "rule", "r", "base"), ("conflict", "rule", "r", "variant", "text"))
    check("all of one list and a field of the other", (v[text], v[("rule", "r", "category")], done.open, following.own), ("ours", "a", [], [text]))

    def screen(version, shown="OPEN", metres=(1, 1)):
        def change(small):
            small["lamp"]["model_variants"][1]["screen"].update(frames=[{"text": shown}], size_m=list(metres))
            small["files"]["props/lamp/model-v2_1.glb"] = plans.file("model", version)
        return plans.units(change)
    for change, new in (("own", screen(1)), ("conflict", screen(2, "SALE"))):
        case = Case(screen(1), new, screen(7, "SHUT"))
        for field in ("", "screen.frames"):
            old = case.decision(change, *plans.SCREEN_B, "base", field)
            refused(f"{change} {field}: another model by now", lambda: decide(case.b, case.n, world(screen(8, "SHUT")), [old]))  # noqa: B023
    old = Case(screen(1), screen(1), screen(7, "SHUT")).decision("own", *plans.SCREEN_B, "base", "screen.frames")
    check("another size by now: still good", decide(screen(1), Wanted(screen(1), frozenset()), world(screen(7, "SHUT", (3, 2))), [old]).open, [])


def sizes():
    one, set_by_hand = ("prop_variant", f"table/{plans.T}"), {"width_m": 5.0, "depth_m": 1.0, "height_m": 2.0}
    board = lambda version=1, **more: plans.units(plans.board("OPEN", "#ff0000", version, **more))  # noqa: E731
    base, size = board(), plans.size_of
    check("as built", (size(base)[0], None in size(base)), (2.0, False))
    for fields in ([""], ["width_m"], ["height_m"], ["width_m", "depth_m"]):
        case = Case(base, base, board(**set_by_hand))
        v, _, done, following = case.after(*(("own", *one, "base", field) for field in fields))
        check(f"given up by {fields}", (size(v), done.open, following.own, following.empty), (size(base), [], [], True))
    case = Case(base, base, board(7, size=(3, 2), **set_by_hand))
    v, _, done, following = case.after(("own", *one, "base", "depth_m"))
    check("with a model of its own", (size(v), done.open, sorted(u[2] for u in following.own), following.empty),
          (size(board(size=(3, 2))), [], ["#files", "screen.size_m"], True))
    for label, light in (("dimmed", lambda light: {**light, "intensity": 0.5}), ("off", None)):
        v, _, done, following = Case(base, base, board(light=light)).after(("own", *one, "base"))
        check(f"a light {label}", (v[(*one, FILES)]["built"].get("light"), done.open, following.own, following.empty), (base[(*one, FILES)]["built"]["light"], [], [], True))
    dark, lit = plans.units(), plans.units(lambda small: small["props"]["table"]["model_variants"][0].update(light={"color": "#ff0000", "intensity": 3.0, "points": [[0.5, 0.9, 0.5]]}))
    case = Case(dark, dark, lit)
    check("the light of a prop is one value", case.plan.own, [(*one, "#lamp")])
    for field in ("", "#lamp"):
        v, _, done, following = case.after(("own", *one, "base", field))
        check(f"... given up by {field!r}, nothing is left", (v == dark, done.open, following.own, following.empty), (True, [], [], True))
    dimmed = plans.units(lambda small: small["props"]["table"]["model_variants"][0].update(light={"color": "#ff0000", "intensity": 3.0, "flicker": "none", "when": "always"}))
    check("... its defaults say nothing", Case(lit, lit, dimmed).plan.own, [])
    there = board(width_m=4.0, depth_m=1.0, height_m=1.5)
    v, _, _, following = Case(base, there, board(**set_by_hand)).after(("conflict", *one, "base", "width_m"))
    check("set on both sides: one side of it", (size(v), conflicts(following)), ([4.0, 1.0, 2.0], [(*one, "height_m")]))


def names():
    """The base moved l1, the variant did too; the mark is of something else."""
    moved = lambda *at: plans.units(lambda w: plans.room(w, "hall")["layout"]["props"][1].update(at=list(at)))  # noqa: E731
    case = Case(plans.units(), moved(3, 3), moved(2, 2))
    old = case.decision("conflict", "placement", "P/hall/l1", "base")._replace(mark="zz")
    refused("out of date, by name", lambda: decide(case.b, case.n, case.v, [old]), words="Place › Hall › Lamp (l1) is not as it was")


def numbers():
    lamp = ("placement", "P/R/l1")
    at = lambda *spot: obj(*lamp, **{"#position": {"at": list(spot), "yaw": 0}})  # noqa: E731
    base, new = at(1, 1), at(2, 2)
    old = Case(base, new, at(3, 2)).decision("conflict", *lamp, "base")
    for label, own in (("stored as floats", at(3.0, 2.0)), ("one of them", at(3, 2.0))):
        check(label, not raised(lambda: decide(base, Wanted(new, frozenset()), world(own), [old])))  # noqa: B023
    check("another number", raised(lambda: decide(base, Wanted(new, frozenset()), world(at(3.5, 2)), [old])))
    text, nothing = (*plans.SCREEN_B, "screen.frames"), Wanted({}, frozenset())
    for label, unit in (("the choice of a model", (*plans.SCREEN_B, FILES)), ("a value", text)):
        three, whole, true, single = [mark([text], States({}, nothing, {unit: {"files": {}, "selected": {"of": [number]}}})) for number in (3, 3.0, True, 1)]
        check(label, (three == whole, three == single, true == single), (True, False, False))


def raised(work):
    try:
        work()
    except DecisionOutdated:
        return True
    return False


def refused(label, work, kind=DecisionOutdated, words="not as it was"):
    try:
        work()
        check(label, "accepted", "refused")
    except kind as e:
        check(label, words in str(e))


if __name__ == "__main__":
    sys.exit(main())
