#!/usr/bin/env python3
"""Smoke: whom an admin keeps as one of this world never is active with an age nobody vouches for (app/core/variant_release.py), against a model.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_release_random.py [first seed] [seeds]

A base and a variant in temp folders, 50 families of four: a leader, a body that stays linked, a body that is unlinked and linked here at random, a single
character: 200 characters. All are released and come with age 20. Then 25 steps; in each every family gets up to two changes in the base (another age, deleted, another person under the
name, a body unlinked, deleted or made again) and up to three decisions here (exclude, include, withdraw, release, own, unlink, link, an age by the admin), before or after the sync. Every step
exports and most steps sync; some undo the last sync. The seeds are fixed, 0 to 3, so a failure comes again.

The model keeps who is who: every person made in the base has a number, and says the age that the newest export a sync of this world read gives it (a body that of its leader, none
without one). A character here is the person it came as, until it follows again, after a release, whoever has its name then. It follows in a sync when it is
released, the export names and accepts it, and its leader is released too. Expected after every step, 0 failures each:

  stale age    one that is of this world, not linked and not retired has an age that is neither what the base said last of this very person nor what
               the admin entered here; a body that was unlinked may have what its leader could have
  not retired  one of the base that does not follow, by the model, is active
And the test says something: each kind of decision went through, and of those kept as own some were active at once and some were not.
"""
import collections
import json
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

FAMILIES, STEPS, SEEDS = 50, 25, 4
KINDS = ("lead", "body", "loose", "alone")
RELEASED, EXCLUDED, BACK, ENDED, OWN = "released", "excluded", "taken back", "ended", "own"


def names(number):
    return [f"demo-{number:02d}-{kind}" for kind in KINDS]


# --- the base ----------------------------------------------------------------------------------------------------------

def moves(root, listed):
    """What happens in the base, and its export: [["make", name, age, leader] | ["age", name, age] | ["unlink", name, age] | ["delete", name]].
    Deleted is the row alone, also that of a leader whose body stays: no route does that, but an export can say it."""
    from app.core import linked_characters
    from app.core.db import transaction
    for what, name, *more in json.loads(listed):
        if what == "delete":
            with transaction() as conn:
                conn.execute("DELETE FROM characters WHERE name=?", (name,))
            linked_characters.invalidate()
        elif what == "unlink":
            gate.underneath(name, {"linked_to": "", "age": more[0]})
        elif what == "age":
            gate.underneath(name, {"age": more[0]})
        else:
            age, leader = more
            assert gate.make(name, age, "human-default", **({"linked_to": leader} if leader else {}))
    return worlds.write_export(root)


class Base:
    """The people of the base as the test knows them: name -> [number, age, leader]."""

    def __init__(self, dice):
        self.dice, self.people, self.moves, self.count = dice, {}, [], 0

    def make(self, name, age, leader=""):
        self.count += 1
        self.people[name] = [self.count, age, leader]
        self.moves.append(["make", name, age, leader])

    def change(self, number):
        lead, body, loose, alone = names(number)
        name = self.dice.choice((lead, lead, alone, body, loose))
        there = self.people.get(name)
        if there is None:
            if name in (lead, alone):
                self.make(name, self.dice.choice((45, 20)))
            elif lead in self.people:
                self.make(name, None, lead)
        elif there[2] and lead in self.people and self.dice.random() < 0.3:
            there[1:] = self.says(name), ""
            self.moves.append(["unlink", name, there[1]])
        elif not there[2] and self.dice.random() < 0.6:
            there[1] = self.dice.choice((16, 16, 20, 22))
            self.moves.append(["age", name, there[1]])
        else:
            del self.people[name]
            self.moves.append(["delete", name])

    def says(self, name):
        """The age of this one, None when there is none."""
        _, age, leader = self.people[name]
        return self.people.get(leader, (0, None))[1] if leader else age


# --- the variant -------------------------------------------------------------------------------------------------------

def world(root, base_root, seed):
    from app.core import linked_characters as linked
    from app.core import variant_sync, variant_undo
    from app.core import variant_release as release
    from app.core.build_names import Refusal
    from app.core.db import get_connection
    from app.models import character
    worlds.no_jobs()
    dice = random.Random(int(seed))
    base, failures, done = Base(dice), [], collections.Counter()
    everybody = [name for number in range(FAMILIES) for name in names(number)]
    leader_of = {name: names(int(name[5:7]))[0] for name in everybody if name.endswith(("body", "loose"))}
    decided, person, spoken = {}, {}, {}                    # name -> what an admin decided; name -> number; number -> the age the base said last
    may, story = collections.defaultdict(set), collections.defaultdict(list)

    def linked_here(name):
        return linked.leader_of(name) or ""

    def export():
        listed, base.moves = base.moves, []
        worlds.run(Path(base_root), "moves", json.dumps(listed), script=__file__)
        for what, name, *more in listed:
            story[name].append(f"base: {what} {more}")

    def follows(name):
        if decided.get(name) != RELEASED or name not in base.people or (base.says(name) or 0) < 18:
            return False
        leader = base.people[name][2]
        return not leader or decided.get(leader) == RELEASED

    following = set()

    def sync():
        nonlocal following
        export()
        variant_sync.sync()
        for name, (number, *_) in base.people.items():
            spoken[number] = base.says(name)
        for name in everybody:
            if decided.get(name) == RELEASED and name not in base.people:
                decided[name] = ENDED
        following = {name for name in everybody if follows(name)}
        for name in following:
            person[name] = base.people[name][0]
        for name in everybody:
            story[name].append(f"sync: {decided.get(name)}{', follows' if name in following else ''}")

    def allowed(name):
        return may[name] | {spoken.get(person.get(name))} - {None}

    def act(name):
        what = dice.choice(("exclude", "include", "withdraw", "release", "release", "own", "own", "own", "unlink", "unlink", "link", "link", "link", "age"))
        leader = leader_of.get(name)
        try:
            if what in ("exclude", "include", "withdraw", "release"):
                if what == "release" and decided.get(name) == RELEASED:
                    return
                getattr(release, what)(name)
                decided[name] = {"exclude": EXCLUDED, "include": BACK, "withdraw": BACK, "release": RELEASED}[what]
            elif what == "own":
                release.continue_as_own(name)
                decided[name] = OWN
                may[name].clear()
                done["own, active" if gate.status(name) != "retired" else "own, retired"] += 1
            elif what == "age":
                if decided.get(name) != OWN or linked_here(name):
                    return
                age = dice.choice((17, 30, 31))
                if not character.save_character_profile(name, {**character.get_character_profile(name), "age": age}):
                    return
                may[name].add(age)
            elif not name.endswith("loose"):
                return
            elif what == "unlink":
                if not linked_here(name) or not linked.unlink(name)["ok"]:
                    return
                if decided.get(name) == OWN:
                    may[name] |= allowed(leader)
            else:
                if linked_here(name) or not linked.link(name, leader)["ok"]:
                    return
        except Refusal:
            return
        done[what] += 1
        story[name].append(what)

    def look(step):
        for name, raw, status in get_connection().execute("SELECT name, profile_json, COALESCE(status,'') FROM characters").fetchall():
            if status == "retired" or name not in decided:
                continue
            age, kind = json.loads(raw).get("age"), ""
            if decided[name] != OWN:
                kind = "" if decided[name] == RELEASED else "not retired"
            elif not linked_here(name) and age not in allowed(name):
                kind = "stale age"
            if kind:
                failures.append([kind, name, step, age, sorted(map(str, allowed(name))), story[name][-14:], story[leader_of.get(name, name)][-14:]])

    for number in range(FAMILIES):
        lead, body, loose, alone = names(number)
        for name in (lead, alone):
            base.make(name, 20)
        for name in (body, loose):
            base.make(name, None, lead)
    export()
    for name in everybody:
        release.release(name)
        decided[name] = RELEASED
    sync()
    assert following == set(everybody)
    for step in range(STEPS):
        for number in range(FAMILIES):
            for _ in range(dice.randrange(3)):
                base.change(number)
        first = dice.random() < 0.5
        for turn in range(2):
            if turn == first:
                for number in range(FAMILIES):
                    for _ in range(dice.randrange(4)):
                        act(dice.choice(names(number)))
                look(step)
            elif dice.random() < 0.85:
                sync()
                look(step)
                if dice.random() < 0.4:
                    before = set(release.released())
                    try:
                        variant_undo.undo()
                    except Refusal:
                        continue
                    done["undo"] += 1
                    for name in before - set(release.released()):       # it came with that sync
                        decided[name] = BACK
                    for name in everybody:
                        story[name].append("undo")
                    look(step)
    return {"failures": failures, "done": done}


ROLES = {f.__name__: f for f in (moves, world)}


def main():
    first, seeds = int((sys.argv[1:2] or ["0"])[0]), int((sys.argv[2:3] or [SEEDS])[0])
    bad, through = 0, collections.Counter()
    for seed in range(first, first + seeds):
        with tempfile.TemporaryDirectory(prefix="variant-release-random-") as folder:
            folder, begun = Path(folder), time.monotonic()
            base = folder / "base"
            base.mkdir()
            worlds.run(base, "moves", "[]", script=__file__)
            mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
            worlds.run(mine, "fill")
            got = worlds.run(mine, "world", str(base), str(seed), script=__file__, noisy=True)
        kinds = collections.Counter(one[0] for one in got["failures"])
        seen = {kind: got["done"].get(kind, 0) for kind in ("exclude", "include", "withdraw", "release", "own, active", "own, retired", "unlink", "link", "age", "undo")}
        ok = not kinds
        bad += not ok
        through.update(seen)
        print(f"  {'ok  ' if ok else 'FAIL'} seed {seed}: {FAMILIES * len(KINDS)} characters, {STEPS} steps, {time.monotonic() - begun:.0f} s; went through: {seen}; failures: {dict(kinds)}", flush=True)
        for kind in kinds:
            _, name, step, age, allowed, story, above = next(one for one in got["failures"] if one[0] == kind)
            print(f"         {kind}: {name} at step {step} has {age}, allowed {allowed}\n         its story: {story}\n         of its leader: {above}")
    never = [kind for kind, count in through.items() if not count]
    if never:
        print(f"  FAIL never went through: {never}")
        return 1
    print(f"\n{bad} seeds failed" if bad else "\nall ok")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        import os
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        gate.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
