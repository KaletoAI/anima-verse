#!/usr/bin/env python3
"""Smoke: texts of a variant that name a character of the base who is not here (app/core/variant_mentions.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_mentions.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4.

PURE, by hand:
a) "demo-far" is found in "Ask Demo-Far." and in "demo-far's", not in "demo-farm" and not in "demo-far stone" while somebody of that name is here. "demo-zoë" is
   found whether the ë is one letter or two, in the name and in the text.
b) The person of a slot and the value of a condition count, wherever they lie; an id, a file name, a file, a door's model, an order and the owner of an item do not.
   "Dr.Demo" looks like the name of a file: a value that is just that counts when somebody is called so, "Dr.Demo.png" does not.
c) One per value, with every name in it. The mark of a name is that of the texts that name it: another text beside them changes nothing.
d) The piece around a name: 70 letters before and after, cut with "…"; two names less than 140 apart are in one piece; at most 3 pieces. "ß" is two letters
   when it is folded, and the marked part is the name all the same.

WORLD. The base: demo-one 30, demo-far 40, demo-young 17. Place P says "Demo-Far lives here"; the variant's own rule "mine" names demo-young; its own demo-own
has "a friend of demo-young" in the profile and "misses demo-far" in the soul; demo-old (no age, so retired) has a text about demo-far; a memory, a chat and the
goals of demo-own name demo-far. Expected:
e) nobody released: rows for P (demo-far), demo-own (both) and mine (demo-young), by names; nothing for demo-old, memory, chat, goals.
f) P is left as it is -> gone. An outdated mark is refused. Another word in P's text -> back. A text that names somebody else too -> that one alone is said.
g) dismissing a hint of the other list does not drop what was left here, not even that of demo-own, who is no unit.
h) demo-far released and arrived: nothing names him any more but those who name demo-young too. Excluded: all back but what was left as it is.
i) a GET of the state computes neither hints nor mentions.
j) TIME: 16 places, 160 props, 30 rules, 20 names of the base. Printed; it has to stay below 2 seconds.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check, FAILURES = worlds.check, worlds.FAILURES
ONE, FAR, YOUNG, OWN, OLD, ZOE = "demo-one", "demo-far", "demo-young", "demo-own", "demo-old", "demo-zoë"


def pure():
    from app.core import variant_mentions as vm

    def found(units, *names, here=()):
        return {one[:3]: one.names for one in vm.mentions(units, names, here)}

    def text(value):
        return {("rule", "r", "text"): value}
    hit = {("rule", "r", "text"): (FAR,)}
    print("a) whole names")
    check("a) capital letters", found(text("Ask Demo-Far."), FAR), hit)
    check("a) an apostrophe ends it", found(text("demo-far's hat"), FAR), hit)
    check("a) another word", found(text("the demo-farm"), FAR), {})
    check("a) somebody else's longer name", [found(text("demo-far stone"), FAR, here=here) for here in ((), ("Demo-Far Stone",))], [hit, {}])
    ways = [unicodedata.normalize(form, ZOE) for form in ("NFC", "NFD")]
    check("a) the accent", [found(text(f"See {said.upper()}!"), name) for said in ways for name in ways], [{("rule", "r", "text"): (name,)} for _ in ways for name in ways])

    print("b) where")
    units = {("placement", "P/a/t", "npc_slots"): [{"npc": FAR}], ("rule", "r", "condition"): {"all": [{"value": FAR}]}, ("rule", "s", "x"): {"character_id": FAR, "ids": [FAR], "image": f"{FAR}.png"},
             ("item", "coat", "meta.owner"): FAR, ("place", "P", "rooms.#order"): [FAR], ("place", "P", "#files.a"): FAR, ("file", FAR, ""): FAR, ("door_model", FAR, "name"): FAR,
             ("item", "coat", "meta.text"): FAR}
    check("b) of nine, three", found(units, FAR), {("item", "coat", "meta.text"): (FAR,), ("placement", "P/a/t", "npc_slots"): (FAR,), ("rule", "r", "condition"): (FAR,)})

    dotted = {("placement", "P/a/t", "npc_slots"): [{"npc": "Dr.Demo"}, {"npc": "dr.demo "}], ("rule", "r", "text"): "Dr.Demo", ("rule", "s", "x"): {"picture": "Dr.Demo.png", "id": "Dr.Demo"}}
    check("b) a name with a dot is no file name", found(dotted, "Dr.Demo"), {("placement", "P/a/t", "npc_slots"): ("Dr.Demo",), ("rule", "r", "text"): ("Dr.Demo",)})

    print("c) one per value")
    first, = vm.mentions(text({"a": f"{FAR} and {YOUNG}", "b": f"only {YOUNG}", "c": "nobody"}), (YOUNG, FAR))
    other, = vm.mentions(text({"a": f"{FAR} and {YOUNG}", "b": f"but {YOUNG}", "c": "somebody"}), (YOUNG, FAR))
    check("c) both names", (first.names, first.texts), ((FAR, YOUNG), (f"{FAR} and {YOUNG}", f"only {YOUNG}")))
    check("c) one text is another: only its name has another mark", [a == b for a, b in zip(first.marks, other.marks)], [True, False])

    print("d) the piece")
    check("d) short", vm._excerpt("Ask Demo-Far now", (FAR,)), [["Ask ", False], ["Demo-Far", True], [" now", False]])
    check("d) long", vm._excerpt("x" * 99 + " Demo-Far " + "y" * 99, (FAR,)), [["…" + "x" * 69 + " ", False], ["Demo-Far", True], [" " + "y" * 69 + "…", False]])
    check("d) two in one", vm._excerpt(f"{FAR} {'z' * 100} {FAR}", (FAR,)), [[FAR, True], [f" {'z' * 100} ", False], [FAR, True]])
    check("d) at most three", sum(is_name for _, is_name in vm._excerpt((FAR + " " * 200) * 5, (FAR,))), 3)
    check("d) ß", vm._excerpt("Straße: Demo-Weiß, ß", ("demo-weiss",)), [["Straße: ", False], ["Demo-Weiß", True], [", ß", False]])


# --- inside a world ----------------------------------------------------------------------------------------------------

def people(root):
    from app.models import world
    worlds.make_base(root)
    for name, age in ((ONE, 30), (FAR, 40), (YOUNG, 17)):
        gate.make(name, age, "human-default")
    assert worlds.save({**world.get_location_by_id("P"), "description": "Demo-Far lives here."})
    return worlds.write_export(root)


def says(root, text):
    from app.models import world
    assert worlds.save({**world.get_location_by_id("P"), "description": text})
    return worlds.write_export(root)


def variant(root, base):
    base = Path(base)
    from app.core import variant_hints, variant_mentions as vm, variant_page as page, variant_release as release, variant_sync
    from app.core.build_names import Refusal
    from app.core.db import transaction
    from app.models import rules
    calls = worlds.no_jobs()

    def look():
        kept = page.look_ahead()
        return {row["id"]: row for row in page.rows(kept["token"], "mention")["rows"]}

    def short():
        return {ident: row["names"] for ident, row in look().items()}

    def leave(row):
        try:
            page.dismiss_mention(row["kind"], row["id"], row["mark"])
        except Refusal as e:
            return type(e).__name__
        return "left"

    rules.add_rule({"id": "mine", "type": "custom", "text": f"Never ask {YOUNG}.", "category": "world"})
    rules.update_rule("mine", {})       # writes the text a second time, as its message
    assert gate.make(OWN, 30, "human-default", character_appearance=f"a friend of {YOUNG}")
    assert gate.make(OLD, None, "human-default", character_appearance=f"knows {FAR}")
    for section, text in (("personality", f"misses {FAR}"), ("goals", f"find {FAR}")):
        worlds.put(root, f"characters/{OWN}/soul/{section}.md", text)
    with transaction() as conn:
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, ?, '2026-01-01T00:00:00+00:00', 'user', ?)", (OWN, OLD, f"where is {FAR}"))

    print("e) nobody is released")
    seen = look()
    check("e) three objects", {ident: row["names"] for ident, row in seen.items()}, {"P": [FAR], OWN: [FAR, YOUNG], "mine": [YOUNG]})
    check("e) by the names", list(seen), ["P", OWN, "mine"])
    check("e) the text", seen["P"]["texts"], [{"field": "description", "pieces": [[["Demo-Far", True], [" lives here.", False]]], "more": 0}])
    check("e) the fields of a character", {one["field"].partition(".")[0] for one in seen[OWN]["texts"]}, {"#look", "soul"})
    token = page.look_ahead()["token"]
    check("e) the filter finds the name", [row["id"] for row in page.rows(token, "mention", text="young")["rows"]], [OWN, "mine"])

    print("f) left as it is")
    check("f) an old mark", leave({**seen["P"], "mark": "x"}), "DecisionOutdated")
    check("f) P", (leave(seen["P"]), short()), ("left", {OWN: [FAR, YOUNG], "mine": [YOUNG]}))
    check("f) twice", leave(seen["P"]), "DecisionOutdated")
    worlds.run(base, "says", "Demo-Far lived here.", script=__file__), variant_sync.sync()
    check("f) another word", short().get("P"), [FAR])
    check("f) the old row is outdated", leave(seen["P"]), "DecisionOutdated")
    leave(look()["P"]), leave(look()[OWN]), leave(look()["mine"])
    check("f) nothing is left", short(), {})
    rules.update_rule("mine", {"note": f"nor {FAR}"})
    check("f) one more name: that alone", short(), {"mine": [FAR]})

    print("g) the other list")
    try:
        variant_hints.dismiss("place", "P", "overlaps", None, "x")
    except Refusal:
        pass
    with transaction() as conn:
        conn.execute("INSERT INTO variant_dismissed (kind, object_id, what, other, mark) VALUES ('place', 'gone', 'overlaps', '', 'x')")
    leave(look()["mine"])
    from app.core.db import get_connection
    kept = [tuple(r) for r in get_connection().execute("SELECT DISTINCT object_id FROM variant_dismissed ORDER BY object_id")]
    check("g) a hint's row and those of demo-own stay", kept, [("P",), (OWN,), ("gone",), ("mine",)])

    print("h) released")
    with transaction() as conn:
        conn.execute("DELETE FROM variant_dismissed WHERE what=?", (variant_hints.MENTIONED,))
    release.release(FAR), variant_sync.sync()
    check("h) demo-far is here", short(), {OWN: [YOUNG], "mine": [YOUNG]})
    leave(look()["mine"])
    release.exclude(FAR)
    check("h) excluded", short(), {"P": [FAR], OWN: [FAR, YOUNG], "mine": [FAR]})

    print("i) the state")
    asked = []
    real = vm.rows, variant_hints.hints
    vm.rows, variant_hints.hints = (lambda *a: asked.append("mentions") or real[0](*a)), (lambda *a: asked.append("hints") or real[1](*a))
    page.overview(), page.characters()
    check("i) asks for neither", asked, [])
    page.look_ahead()
    check("i) a comparison asks for both", sorted(asked), ["hints", "mentions"])
    check("nothing started a job", calls, [])
    return FAILURES


def large(root):
    from app.core import variant_mentions as vm
    from app.core.db import get_connection
    from app.core.variant_plan import read_world
    from app.models import rules
    words = "A quiet house by the river, where people meet in the evening and talk about the day. " * 4
    names = [f"demo-n{i:02}" for i in range(20)]
    for i in range(16):
        assert worlds.save({"id": f"B{i}", "name": f"House {i}", "description": words + names[i], "pos_x": 1000.0 + 50 * i, "pos_z": 900.0, "rooms": [
            {"id": f"B{i}-{r}", "name": f"Room {r}", "description": words, "layout": {"x": 7 * r, "y": 0, "w": 6, "d": 4, "props": [
                worlds.placed(f"q{i}-{r}-{p}", "table", (0.5 + 0.9 * p, 2)) for p in range(5)]}} for r in range(2)]})
    for i in range(30):
        rules.add_rule({"id": f"big{i:02}", "type": "custom", "text": words + names[i % 20], "category": "world"})
    units = read_world(get_connection(), root).units
    check("j) 160 props", sum(u[0] == "placement" and u[2] == "" and u[1].startswith("B") for u in units), 160)
    start = time.perf_counter()
    found = vm.rows(units, set(names))
    took = time.perf_counter() - start
    print(f"  mentions of 20 names in {len(units)} values: {took * 1000:.0f} ms, {len(found)} objects")
    check("j) 16 places and 30 rules", len(found), 46)
    check("j) below 2 seconds", took < 2)
    return FAILURES


ROLES = {f.__name__: f for f in (people, says, variant, large)}


def run(root, role, *args):
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    lines = done.stdout.splitlines()
    print("\n".join(line for line in lines if line.startswith("  ") or line[1:3] == ") "))
    if done.returncode or not lines or not lines[-1].startswith("=> "):
        raise SystemExit(f"{role} failed ({done.returncode})\n{done.stdout[-1500:]}\n{done.stderr[-5000:]}")
    return json.loads(lines[-1][3:])


def main():
    pure()
    with tempfile.TemporaryDirectory(prefix="variant-mentions-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        run(base, "people")
        ident = json.loads((base / "build_export/world.json").read_text())["id"]
        mine = worlds.new_variant(folder, base, "mine", ident)
        worlds.run(mine, "fill")
        FAILURES.extend(run(mine, "variant", base))
        print("j) the time")
        FAILURES.extend(run(worlds.new_variant(folder, base, "big", ident), "large"))
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        gate.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
