#!/usr/bin/env python3
"""Smoke: syncs and undos of 100 small random worlds (app/core/variant_plan.py, variant_sync._work, variant_undo._undo_plan, variant_things.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_random.py [first seed] [seeds]

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. Everything is in memory: a base and a variant of it with three places, props with one to
three variants, a screen as the program builds it, world props, items, pictures and players' things. Three times in a row both sides are changed at random, the variant is synced, and the
sync is undone. The seeds are fixed, 0 to 99, so a failure comes again. The numbers follow from the rules alone: each of these counts 0.

After a sync
  own value lost      a field the variant changed says something else, and not what the base says either. Left out is what is parked
  parked wrongly      something parked is no placement or light, or is the base's as well, or its room or it is still there. None parked at all is a failure, too: then this said nothing
  untouched changed   a field nobody changed says something else
  not as planned      a unit is not what the plan said. Left out is the pick of a new object that shows a prop variant this world does not have: it comes without
  not settled         the next plan with the same export writes something, or has other conflicts
  size not whole      a prop variant that had width, depth and height here and in the base lacks one of them, or the light both had
  pieces              the players' coins are more or fewer than before, wherever they lie now
After its undo
  undo not exact      at once: a unit is not what it was before the sync, or B is not (what was deleted is back in its place of every list, what was laid
                      elsewhere is back, and what shows a prop variant shows the one it showed)
  undo pieces         after players went on: the coins are more or fewer than there were, with those the sync found no room for. Not asked when the undo leaves no room
  undo loses          after an admin went on: a field changed since the sync says something else
"""
import collections
import copy
import hashlib
import json
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import paths  # noqa: E402

TMP = tempfile.TemporaryDirectory(prefix="variant-random-")
FOLDER = Path(TMP.name)
paths.init(FOLDER)
from app.core import variant_apply, variant_sync, variant_undo, variant_units  # noqa: E402
from app.core.build_state import HashCache  # noqa: E402
from app.core.variant_plan import Wanted, World, make_plan  # noqa: E402
from app.core.variant_things import PIECES  # noqa: E402
from app.core.variant_units import ORDER, Joined, same, split  # noqa: E402
from app.models.world import location_columns, room_columns  # noqa: E402

ROUNDS, COIN = 3, "coin"
HASHES = HashCache(FOLDER, FOLDER / "hashes.json")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


# --- a world an admin edits: plain dictionaries ------------------------------------------------------------------------

class Author:
    """Makes and changes one side; ``who`` begins the ids of what it adds."""

    def __init__(self, dice, state, who):
        self.dice, self.state, self.who = dice, state, who

    def new_id(self, kind=""):
        return f"{self.who}{kind}{self.dice.randrange(10 ** 6)}"

    def prop(self, ident):
        entries = [{"uid": f"{ident}-u{i}", "stem": "model" if i == 0 else f"model-v{i + 1}", "active": True, "description": f"number {i}"}
                   for i in range(self.dice.randint(1, 3))]
        self.state["props"][ident] = {"id": ident, "name": ident, "model_variants": entries}
        self.state["files"].update({f"props/{ident}/{e['stem']}.glb": sha(ident + e["uid"]) for e in entries})

    def props(self):
        return [ident for ident in self.state["props"] if ident != "board"]

    def pick(self, chance=1.0):
        """A prop, and with this chance which of its variants."""
        ident = self.dice.choice(self.props())
        number = self.dice.randrange(len(self.state["props"][ident]["model_variants"]))
        return {"prop_id": ident, **({"variant": number} if self.dice.random() < chance else {})}

    def placement(self, ident):
        return {"id": ident, "at": [self.dice.randint(0, 5), self.dice.randint(0, 5)], "yaw": self.dice.choice([0, 90]), **self.pick(0.7)}

    def world_prop(self, ident):
        return {"id": ident, "x": float(self.dice.randint(0, 99)), "z": 1.0, "yaw_deg": 0.0, "offset_y": 0.0, "label": "", "building": None, "motion": None, **self.pick()}

    def room(self, ident):
        out = {"id": ident, "name": ident, "description": "a room", "layout": {
            "x": self.dice.randint(0, 9), "y": 0, "w": 4, "d": 4, "props": [self.placement(f"{ident}p{k}") for k in range(self.dice.randint(0, 3))]}}
        if self.dice.random() < 0.7:
            out["items"] = [{"item_id": self.dice.choice(list(self.state["items"])), "quantity": self.dice.randint(1, 3)}]
        return out

    def place(self, ident, x, rooms):
        self.state["places"][ident] = {"id": ident, "name": ident, "pos_x": x, "pos_z": 0.0, "rooms": [{"id": "__ground__", "name": "", "layout": {}}, *rooms]}

    def change(self, times):
        places, dice = self.state["places"], self.dice
        for _ in range(times):
            what = dice.randrange(18)
            rooms = [(p, r) for p in places.values() for r in p["rooms"] if r["id"] != "__ground__"]
            place = dice.choice(list(places.values())) if places else None
            home, room = dice.choice(rooms) if rooms else (None, None)
            placed = room["layout"].setdefault("props", []) if room else []
            ident = dice.choice(self.props())
            entries = self.state["props"][ident]["model_variants"]
            if what == 0 and place:
                place[dice.choice(["name", "description"])] = self.new_id()
            elif what == 1 and place:
                place["pos_x"] = float(dice.randrange(500))
            elif what == 2 and room:
                room[dice.choice(["name", "description"])] = self.new_id()
            elif what == 3 and place:
                place["rooms"].insert(dice.randint(1, len(place["rooms"])), self.room(self.new_id("R")))
            elif what == 4 and room:
                home["rooms"].remove(room)
            elif what == 5 and len(places) > 1:
                del places[place["id"]]
                self.state["files"] = {p: s for p, s in self.state["files"].items() if not p.startswith(f"world_gallery/{place['id']}/")}
            elif what == 6:
                new = self.new_id("L")
                self.place(new, float(dice.randrange(500)), [self.room(new + "r")])
            elif what == 7 and room:
                placed.append(self.placement(self.new_id("p")))
            elif what == 8 and placed:
                placed.pop(dice.randrange(len(placed)))
            elif what == 9 and placed:
                one = dice.choice(placed)
                if dice.random() < 0.5 or one["prop_id"] not in self.state["props"]:       # the base may place one that is hidden here
                    one["at"] = [dice.randint(0, 9), dice.randint(0, 9)]
                else:
                    one["variant"] = dice.randrange(len(self.state["props"][one["prop_id"]]["model_variants"]))
            elif what == 10:
                uid = self.new_id("u")
                stem = next(s for s in ("model", *(f"model-v{i}" for i in range(2, 40))) if s not in {e["stem"] for e in entries})
                entries.insert(dice.randint(0, len(entries)), {"uid": uid, "stem": stem, "active": True})
                self.state["files"][f"props/{ident}/{stem}.glb"] = sha(uid)
            elif what == 11 and len(entries) > 1:
                gone = entries.pop(dice.randrange(len(entries)))
                self.state["files"].pop(f"props/{ident}/{gone['stem']}.glb", None)
                for one in (*(e for _, r in rooms for e in r["layout"].get("props") or ()), *self.state["world_props"].values()):
                    if one["prop_id"] == ident and one.get("variant", 0) >= len(entries):
                        one["variant"] = 0
            elif what == 12:
                entry = dice.choice(entries)
                if dice.random() < 0.5:
                    self.state["files"][f"props/{ident}/{entry['stem']}.glb"] = sha(self.new_id())
                else:
                    entry["description"] = self.new_id()
            elif what == 13:
                self.prop(self.new_id("P"))
            elif what == 14:
                new = self.new_id("w")
                self.state["world_props"][new] = self.world_prop(new)
            elif what == 15 and self.state["world_props"]:
                one = dice.choice(list(self.state["world_props"]))
                if dice.random() < 0.5:
                    del self.state["world_props"][one]
                else:
                    self.state["world_props"][one]["x"] = float(dice.randrange(999))
            elif what == 16 and place:
                path = f"world_gallery/{place['id']}/{dice.choice(['a', self.who])}.png"
                if path in self.state["files"] and dice.random() < 0.4:
                    del self.state["files"][path]
                else:
                    self.state["files"][path] = sha(self.new_id())
            elif what == 17 and ident != "table":
                del self.state["props"][ident]
                self.state["files"] = {p: s for p, s in self.state["files"].items() if not p.startswith(f"props/{ident}/")}
                for _, one in rooms:
                    one["layout"]["props"] = [e for e in one["layout"].get("props") or () if e["prop_id"] != ident]
                self.state["world_props"] = {i: one for i, one in self.state["world_props"].items() if one["prop_id"] != ident}

    def board(self, dice, times):
        """Work on the screen: build it anew, give it another model, set its size or one side of it by hand, or its light, or have either as it was built."""
        entry = self.state["props"]["board"]["model_variants"][0]
        for _ in range(times):
            what, made = dice.randrange(8), BOARDS[tuple(entry["screen"]["size_m"]), entry["screen"]["frames"][0]["text"]]
            if what < 2:
                made = dice.choice(list(BOARDS.values()))
                entry.pop("model_facts", None)
                entry.update(copy.deepcopy(made))
                self.state["files"]["props/board/model.glb"] = sha(json.dumps(made["screen"]) + self.who)
            elif what == 2:
                entry.update({name: float(dice.randint(1, 9)) for name in SIZE})
            elif what == 3:
                entry[dice.choice(SIZE)] = float(dice.randint(1, 9))
            elif what == 4:
                entry.update({name: made[name] for name in SIZE})
            elif what == 5:
                entry["light"] = {**made["light"], "intensity": dice.choice([0.1, 0.2])}
            elif what == 6:
                entry["light"] = copy.deepcopy(made["light"])
            else:
                self.state["files"]["props/board/model.glb"] = sha(f"{self.who}{dice.random()}")

    def play(self, times):
        """Players lay things down and pick them up."""
        for _ in range(times):
            rooms = [r for p in self.state["places"].values() for r in p["rooms"]]
            if not rooms:
                return
            lying = self.dice.choice(rooms).setdefault("items", [])
            item = self.dice.choice([COIN, COIN, "key", "cup"])
            entry = next((e for e in lying if e["item_id"] == item), None)
            if self.dice.random() < 0.7:
                if entry:
                    entry["quantity"] += 1
                else:
                    lying.append({"item_id": item, "quantity": self.dice.randint(1, 3)})
            elif lying:
                entry = self.dice.choice(lying)
                entry["quantity"] -= 1
                if not entry["quantity"]:
                    lying.remove(entry)


SIZE = ("width_m", "depth_m", "height_m")


def boards():
    """(size, text) -> what the program stores of such a screen."""
    from PIL import Image
    from app.core import motion_mesh, motion_props, sign_props
    out = {}
    for size, text in ((size, text) for size in ((2, 1), (3, 2)) for text in ("OPEN", "SHUT")):
        spec = motion_props.check_screen({"size_m": list(size), "frames": [{"text": text}]})
        made = motion_mesh.build_screen(spec, [Image.new("RGB", (4, 4), "#ff0000")])
        out[tuple(spec["size_m"]), text] = {"screen": spec, "motion": {"kind": "screen", "frames": 1, "colors": made["colors"]}, **made["dims"],
                                            "light": sign_props.final_light(spec, made["light"])}
    return out


BOARDS = boards()


def whole(state):
    """(prop, uid, what) for every variant that has a whole size, or a light."""
    entries = [(path, entry) for path, document in variant_units._identified(state.documents).items() for entry in document.get("model_variants") or ()]
    return {(path, entry["uid"], "size") for path, entry in entries if all(entry.get(name) for name in SIZE)} | {
        (path, entry["uid"], "light") for path, entry in entries if entry.get("light")}


def first_world(dice):
    author = Author(dice, {"places": {}, "props": {}, "world_props": {}, "items": {}, "files": {}}, "")
    for ident in ("table", "lamp", "bench"):
        author.prop(ident)
    author.state["props"]["board"] = {"id": "board", "name": "board", "model_variants": [{"uid": "board-u0", "stem": "model", "active": True, **copy.deepcopy(next(iter(BOARDS.values())))}]}
    author.state["files"]["props/board/model.glb"] = sha("board")
    author.state["items"] = {i: {"id": i, "name": i, "description": "", "pieces": "{}", "slots": "[]", "meta": "{}"} for i in ("key", "cup", "hat")}
    for number, ident in enumerate(("P", "Q", "R")):
        author.place(ident, number * 50.0, [author.room(f"{ident}r{k}") for k in range(dice.randint(1, 3))])
        author.state["files"][f"world_gallery/{ident}/a.png"] = sha(ident)
    author.state["world_props"] = {ident: author.world_prop(ident) for ident in ("w0", "w1")}
    return author.state


# --- the same world as the sync sees it --------------------------------------------------------------------------------

def joined(state):
    state = copy.deepcopy(state)
    rows = {table: [] for table in (*variant_units.RECORDS, "rooms")}
    for place in state["places"].values():
        rows["locations"].append({"id": place["id"], **location_columns(place)})
        rows["rooms"] += [{"id": room["id"], "location_id": place["id"], **room_columns(room)} for room in place["rooms"]]
    rows["items"] = [*state["items"].values(), {"id": COIN, "name": COIN, "description": "", "pieces": "{}", "slots": "[]", "meta": "{}"}]
    rows["world_props"] = list(state["world_props"].values())
    return with_documents(Joined(rows, {}, {}, None, {}, {f"props/{p}/sidecar.json": d for p, d in state["props"].items()},
                                 {p: {"size": 1, "sha256": s} for p, s in state["files"].items()}))


def with_documents(state):
    """The JSON files are files as well."""
    return state._replace(files={**state.files, **{p: {"size": 1, "sha256": sha(json.dumps(d, sort_keys=True))} for p, d in state.documents.items()}})


def units_of(state):
    return split(state.rows, state.config, state.world_setup, state.walk_bounds, state.settings, state.documents, state.files)


def world_of(state):
    return World(units_of(state), state, {p: info["sha256"] for p, info in state.files.items()}, frozenset())


def edited(world, dice, who):
    """A world a sync left, for an admin or for players to go on in."""
    stored = copy.deepcopy(world.stored)
    places = {row["id"]: json.loads(row["meta"]) for row in stored.rows["locations"]}
    for place in places.values():
        for room in place["rooms"]:
            room.setdefault("layout", {})
    return Author(dice, {"places": places, "world_props": {r["id"]: r for r in stored.rows["world_props"]}, "items": {r["id"]: r for r in stored.rows["items"] if r["id"] != COIN},
                         "props": {p.split("/")[1]: d for p, d in stored.documents.items()},
                         "files": {p: i["sha256"] for p, i in stored.files.items() if p not in stored.documents}}, who)


def coins(world):
    return sum(e["quantity"] for row in world.stored.rows["rooms"] for e in json.loads(row["meta"]).get("items") or () if e["item_id"] == COIN)


# --- sync, undo, and what has to hold ----------------------------------------------------------------------------------

def carried_out(work, base):
    """The world and B after this work, and its journal."""
    known = {u: v for u, v in {**base, **work.base}.items() if v is not None}
    journal = variant_apply.Journal(*({entry[0]: entry[i] for entry in work.journal if entry[i] is not None} for i in (1, 2, 3)), [entry[0] for entry in work.journal])
    return world_of(with_documents(copy.deepcopy(work.new))), known, journal


def undone(journal, world, base):
    plan, compared = variant_undo._undo_plan(journal, world)
    target = plan.target(world.units)
    back = {u: journal.base_before.get(u) for u in journal.units if not variant_sync.of_play(u) and same(u, target.get(u), journal.before.get(u))}
    return carried_out(variant_sync._work(FOLDER, world, plan, compared, base, back, HASHES, journal), base)[:2]


def differ(one, two):
    return [(unit, one.get(unit), two.get(unit)) for unit in {**one, **two} if not same(unit, one.get(unit), two.get(unit))]


counted_parked = []


def follow(seed, found):
    """One world, ROUNDS syncs; ``found(rule, detail)`` for everything that does not hold."""
    dice, boards_dice = random.Random(seed), random.Random(f"board {seed}")
    base = Author(dice, first_world(dice), "n")
    known, waiting = units_of(joined(base.state)), set()        # waiting: the props of what is parked
    mine = Author(dice, copy.deepcopy(base.state), "v")
    for _ in range(ROUNDS):
        mine.change(dice.randint(0, 4)), mine.play(dice.randint(0, 4)), base.change(dice.randint(1, 5))
        mine.board(boards_dice, boards_dice.randint(0, 2)), base.board(boards_dice, boards_dice.randint(0, 2))
        before, wanted = world_of(joined(mine.state)), Wanted(units_of(joined(base.state)), frozenset())
        plan = make_plan(known, wanted, before.units, before.in_use, waiting)
        waiting |= {before.units[(*one, "prop_id")] for one in plan.parked if (*one, "prop_id") in before.units}
        work = variant_sync._work(FOLDER, before, plan, known, known, plan.base, HASHES)
        after, now_known, journal = carried_out(work, known)

        for one in plan.parked:
            counted_parked.append(one)
            place, room, _ = one[1].split("/")
            if one[0] not in ("placement", "room_light") or (*one, "") in known or (*one, "") not in before.units or (*one, "") in after.units \
                    or ("room", f"{place}/{room}", "") in after.units:
                found("parked wrongly", one)
        for unit in {**before.units, **known}:
            b, n, v, now = known.get(unit), wanted.units.get(unit), before.units.get(unit), after.units.get(unit)
            if unit[0] == "room_item" or unit[:2] in plan.parked or unit[2].endswith(ORDER) or same(unit, now, v):
                continue
            if not same(unit, v, b) and not same(unit, v, n):
                found("own value lost", (unit, b, n, v, now))
            elif same(unit, v, b) and same(unit, b, n):
                found("untouched changed", (unit, v, now))
        there = {(path, entry["uid"]) for path, document in variant_units._identified(work.new.documents).items() for entry in document.get("model_variants") or ()}
        lacking = {one for one in (whole(before.stored) & whole(joined(base.state))) - whole(work.new) if one[:2] in there}
        if lacking:
            found("size not whole", (lacking, plan.set, plan.drop))
        without_pick = {conflict[:3] for conflict in plan.conflicts if (*conflict[:2], "") in plan.set}
        for entry in differ(plan.target(before.units), after.units):
            if entry[0][0] != "room_item" and entry[0] not in without_pick:
                found("not as planned", entry)
        again = make_plan(now_known, wanted, after.units, after.in_use, waiting)
        if not again.empty or {c[:3] for c in again.conflicts} != {c[:3] for c in plan.conflicts}:
            found("not settled", (again.set, again.drop, again.base, plan.conflicts, again.conflicts))
        if coins(before) != coins(after) and after.stored.rows["rooms"]:
            found("pieces", (coins(before), coins(after)))

        back, back_known = undone(journal, after, now_known)
        for entry in (*differ(before.units, back.units), *differ(known, back_known)):
            found("undo not exact", entry)
        later = edited(after, dice, "p")
        later.play(3)
        played = world_of(joined(later.state))
        back = undone(journal, played, now_known)[0]
        nowhere = sum(journal.before[unit]["quantity"] for unit in journal.units
                      if unit[0] == PIECES and unit[1].split("/")[-1] == COIN and unit not in journal.after)
        if back.stored.rows["rooms"] and coins(back) != coins(played) + nowhere:
            found("undo pieces", (coins(played), nowhere, coins(back)))
        later = edited(after, dice, "x")
        later.change(2)
        changed = world_of(joined(later.state))
        back = undone(journal, changed, now_known)[0]
        for unit, was, own in differ(after.units, changed.units):
            if unit[0] != "room_item" and not unit[2].endswith(ORDER) and not same(unit, back.units.get(unit), own):
                found("undo loses", (unit, was, own, back.units.get(unit)))
        mine, known = edited(after, dice, "v"), now_known


def main():
    first, number = (int(arg) for arg in (*sys.argv[1:3], *("0", "100")[len(sys.argv[1:3]):]))
    begun, counted, examples = time.monotonic(), collections.Counter(), {}
    for seed in range(first, first + number):
        def found(rule, detail):
            counted[rule] += 1
            examples.setdefault(rule, (seed, detail))      # noqa: B023 — called in this round
        follow(seed, found)
    print(f"{number} worlds, {number * ROUNDS} syncs and their undos in {time.monotonic() - begun:.1f} s, {len(counted_parked)} things parked")
    if not counted_parked and number >= 100:
        counted["parked wrongly"], examples["parked wrongly"] = 1, (first, "nothing was parked")
    for rule in ("own value lost", "parked wrongly", "untouched changed", "not as planned", "not settled", "size not whole", "pieces", "undo not exact", "undo pieces", "undo loses"):
        print(f"  {'FAIL' if counted[rule] else 'ok  '} {rule}: {counted[rule]}")
        if counted[rule]:
            print(f"         seed {examples[rule][0]}: {str(examples[rule][1])[:1500]}")
    print(f"\n{len(counted)} failures" if counted else "\nall ok")
    return 1 if counted else 0


if __name__ == "__main__":
    sys.exit(main())
