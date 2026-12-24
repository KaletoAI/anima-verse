#!/usr/bin/env python3
"""Smoke: who came from the base is active exactly when somebody vouches for it, after any order of steps (app/core/variant_release.py), against a model.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_release_random.py [first seed] [seeds]

A base and a variant in temp folders, 50 families of four: a leader, a body that stays linked, a body that is unlinked and linked here at random, a single
character: 200 characters. All are released and come with age 20. Then 25 steps; in each every family gets up to two changes in the base (another age, deleted, another person under the
name, a body unlinked, linked again, deleted or made again) and up to three decisions here (exclude, include, withdraw, release, own, unlink, link, an age by the admin, a swap of who stands in the world for the family, a user who plays somebody), before or after the export. Most
exports are read by a sync, some are not, and some syncs are undone at once. The seeds are fixed, 0 to 3, so a failure comes again.

The model knows the base, what was decided here, and these rules:
  accepted   the export names it with an age of 18 or more, a body with that of its leader, which is there and leads nobody else's body
  follows    it is released, was accepted by the last sync (or by the export at its release), and the leader it has in the base follows as well
  own        an admin entered an age for it here; a body that is linked goes on while its leader does. Unlinked while that is so, it keeps the age it showed, else it has none
Of the variant itself it asks only what is no decision: whose body one is here, and what is stored. Expected after every step, 0 failures each:

  active       one is active and neither follows nor is own with such an age
  retired      the opposite error: one is retired although it does or is
  another age  an own one that is no body has another age than the one entered or kept
  family       of those of a family who are not retired not exactly one stands in the world; somebody without a leader and without bodies is a family of one, so never dormant
  played       in the first 20 families a user plays somebody at times: a sync or an undo made that one step back, or moved the user, although it is not retired
  no reason    one is retired, and the page does not say why
  said         a release or an "own" is refused although the rules allow it, or the other way round; also an "own" without an accepted age
And the test says something: in every seed at least 20 links, and each kind of decision went through.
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

FAMILIES, STEPS, SEEDS, LINKS, PLAYED = 50, 25, 4, 20, 20
KINDS = ("lead", "body", "loose", "alone")
RELEASED, EXCLUDED, BACK, ENDED, OWN = "released", "excluded", "taken back", "ended", "own"


def names(number):
    return [f"demo-{number:02d}-{kind}" for kind in KINDS]


# --- the base ----------------------------------------------------------------------------------------------------------

def moves(root, listed):
    """What happens in the base, and its export: [["make", name, age, leader] | ["age", name, age] | ["unlink", name, age] | ["link", name, leader] | ["delete", name]].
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
        elif what == "link":
            gate.underneath(name, {"linked_to": more[0], "age": None})
        else:
            age, leader = more
            assert gate.make(name, age, "human-default", **({"linked_to": leader} if leader else {}))
    return worlds.write_export(root)


class Base:
    """The people of the base as the test knows them: name -> (age, leader); ``shown`` as the last export has them."""

    def __init__(self, dice):
        self.dice, self.people, self.shown, self.moves = dice, {}, {}, []

    def make(self, name, age, leader=""):
        self.people[name] = (age, leader)
        self.moves.append(["make", name, age, leader])

    def change(self, number):
        lead, body, loose, alone = names(number)
        name = self.dice.choice((lead, lead, alone, body, loose))
        if name not in self.people:
            if name in (lead, alone):
                self.make(name, self.dice.choice((45, 20)))
            elif lead in self.people:
                self.make(name, None, lead)
            return
        leader = self.people[name][1]
        if leader and lead in self.people and self.dice.random() < 0.3:
            self.people[name] = (self.people[lead][0], "")
            self.moves.append(["unlink", name, self.people[name][0]])
        elif name in (body, loose) and not leader and lead in self.people and self.dice.random() < 0.6:
            self.people[name] = (None, lead)
            self.moves.append(["link", name, lead])
        elif not leader and self.dice.random() < 0.6:
            self.people[name] = (self.dice.choice((16, 16, 20, 22)), "")
            self.moves.append(["age", name, self.people[name][0]])
        else:
            del self.people[name]
            self.moves.append(["delete", name])

    def leader(self, name):
        return self.shown[name][1]

    def accepts(self, name):
        """Whether the last export names this one with an accepted age."""
        if name not in self.shown:
            return False
        age, leader = self.shown[name]
        if leader:
            age, above = self.shown.get(leader, (None, ""))
            if above:
                return False
        return (age or 0) >= 18


# --- the variant -------------------------------------------------------------------------------------------------------

def world(root, base_root, seed):
    from app.core import linked_characters as linked
    from app.core import variant_page, variant_sync, variant_undo
    from app.core import variant_release as release
    from app.core.build_names import Refusal
    from app.core.db import get_connection
    from app.core.users import create_user, get_user_by_username, update_user
    from app.models import character
    worlds.no_jobs()
    dice = random.Random(int(seed))
    base, failures, done = Base(dice), [], collections.Counter()
    everybody = [name for number in range(FAMILIES) for name in names(number)]
    leader_of = {name: names(int(name[5:7]))[0] for name in everybody if name.endswith(("body", "loose"))}
    decided = {}                                            # name -> what an admin decided, or that the base ended it
    accepted, waits = set(), set()                          # by the last sync; of the others, who only waits for the leader
    above = {}                                              # name -> its leader in the base, as far as this world knows it
    relinked = set()                                        # linked by an admin of this world: when the base says something else, that is a conflict, and nobody decides it
    has_age = {}                                            # own ones that are no body -> the age they have to have, None for none
    story = collections.defaultdict(list)

    def linked_here(name):
        return linked.leader_of(name) or ""

    def status(name):
        row = get_connection().execute("SELECT COALESCE(status,'') FROM characters WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def family_of(head):
        return [head, *(name for name in everybody if linked_here(name) == head)]

    def avatars():
        """family -> whom its user plays, when that one stands in the world."""
        found = {number: (get_user_by_username(f"demo-user-{number}")["settings"] or {}).get("active_character") for number in range(PLAYED)}
        return {number: name for number, name in found.items() if name and status(name) == ""}

    def keeps_playing(before, step):
        now = avatars()
        for number, name in before.items():
            if status(name) != "retired" and now.get(number) != name:
                fail("played", name, step, status(name), now.get(number))

    def fail(kind, name, step, *what):
        failures.append([kind, name, step, what, story[name][-14:], story[leader_of.get(name, name)][-14:]])

    def vouched(name):
        """Without the leaders."""
        return decided[name] == RELEASED and name in accepted

    def active(name):
        here = linked_here(name)
        if decided[name] == OWN:
            return (decided[here] == OWN or vouched(here)) if here else has_age[name] is not None
        return vouched(name) and (not above[name] or vouched(above[name])) and (not here or decided[here] == OWN or vouched(here))

    def export():
        listed, base.moves = base.moves, []
        worlds.run(Path(base_root), "moves", json.dumps(listed), script=__file__)
        base.shown = dict(base.people)
        for what, name, *more in listed:
            story[name].append(f"base: {what} {more}")

    def sync():
        """The id of the sync when it can be undone, and what it changed in ``above``."""
        said = variant_sync.sync()
        for name in everybody:
            if decided[name] == RELEASED and name not in base.shown:
                decided[name] = ENDED
        accepted.clear(), waits.clear()
        before = {}
        for name in everybody:
            if decided[name] == RELEASED and base.accepts(name):
                leader = base.leader(name)
                (accepted if not leader or decided[leader] == RELEASED else waits).add(name)
            if name in accepted and above[name] != base.leader(name) and not (name in relinked and linked_here(name)):
                before[name], above[name] = above[name], base.leader(name)
            story[name].append(f"sync: {decided[name]}{', accepted' if name in accepted else ''}")
        row = get_connection().execute("SELECT action FROM variant_syncs WHERE id=?", (said.get("id"),)).fetchone()
        return row is not None and row[0] == "sync", before

    def goes(action, *args):
        try:
            action(*args)
        except Refusal:
            return False
        return True

    def act(name, step, what):
        leader = leader_of.get(name)
        if what in ("exclude", "include", "withdraw"):
            if not goes(getattr(release, what), name):
                return
            decided[name] = EXCLUDED if what == "exclude" else BACK
        elif what == "release":
            if decided[name] == RELEASED:
                return
            may = decided[name] in (BACK, ENDED) and base.accepts(name) and (not base.leader(name) or decided[base.leader(name)] == RELEASED)
            if goes(release.release, name) != may:
                fail("said", name, step, "release", decided[name], may)
            if not may:
                return
            decided[name] = RELEASED
            freed = {other for other in waits if other in base.shown and base.leader(other) == name and base.accepts(other)}
            accepted.update({name}, freed)
            waits.difference_update(freed)
        elif what == "own":
            here = linked_here(name)
            age = None if here else dice.choice((30, 31, 32, "33", 17, None, "16-17"))
            may = decided[name] != OWN and name not in base.shown and (bool(here) or age in (30, 31, 32, "33"))
            if goes(release.continue_as_own, name, age) != may:
                fail("said", name, step, "own", decided[name], age, may)
            if not may:
                return
            decided[name], above[name], has_age[name] = OWN, "", int(age) if age else None
        elif what == "age":
            if decided[name] != OWN or linked_here(name):
                return
            age = dice.choice((17, 40, 41))
            if not character.save_character_profile(name, {**character.get_character_profile(name), "age": age}):
                return
            has_age[name] = age
        elif what == "swap":
            standing = [one for one in family_of(names(int(name[5:7]))[0]) if status(one) == ""]
            other = [one for one in family_of(names(int(name[5:7]))[0]) if status(one) == "dormant"]
            if not standing or not other or not linked.swap_presence(standing[0], dice.choice(other))["ok"]:
                return
        elif what == "play":
            number = int(name[5:7])
            if number >= PLAYED or status(name) != "":
                return
            update_user(get_user_by_username(f"demo-user-{number}")["id"], settings={"active_character": name, "current_character": name})
        elif not name.endswith("loose"):
            return
        elif what == "unlink":
            if not linked_here(name) or status(name) == "":       # one that stands for its family is not unlinked
                return
            was, shown = active(name), character.get_character_profile(name).get("age")
            if not linked.unlink(name)["ok"]:
                fail("said", name, step, "unlink")
                return
            if decided[name] == OWN:
                has_age[name] = shown if was else None
        elif linked_here(name) or not linked.link(name, leader)["ok"]:
            return
        if what == "link":
            relinked.add(name)
        elif what == "unlink":
            relinked.discard(name)
        done[what] += 1
        story[name].append(what)

    def look(step):
        reasons = {one["name"]: one["blocked"] for one in variant_page.characters()}
        for name, raw, now in get_connection().execute("SELECT name, profile_json, COALESCE(status,'') FROM characters").fetchall():
            should, age = active(name), json.loads(raw).get("age")
            if (now != "retired") != should:
                fail("retired" if should else "active", name, step, decided[name], reasons.get(name))
            if decided[name] == OWN and not linked_here(name) and age != has_age[name]:
                fail("another age", name, step, age, has_age[name])
            if now == "retired" and not reasons.get(name):
                fail("no reason", name, step, decided[name])
        for head in everybody:
            if not linked_here(head):
                stands = {name: status(name) for name in family_of(head)}
                if set(stands.values()) != {"retired"} and list(stands.values()).count("") != 1:
                    fail("family", head, step, stands)

    for number in range(FAMILIES):
        lead, body, loose, alone = names(number)
        for name in (lead, alone):
            base.make(name, 20)
        for name in (body, loose):
            base.make(name, None, lead)
    for number in range(PLAYED):
        create_user(f"demo-user-{number}", "demo-password")
    export()
    for name in everybody:
        release.release(name)
        decided[name], above[name] = RELEASED, ""
    sync()
    assert accepted == set(everybody)
    look(-1)
    for step in range(STEPS):
        for number in range(FAMILIES):
            for _ in range(dice.randrange(3)):
                base.change(number)
        first = dice.random() < 0.5
        for turn in range(2):
            if turn == first:
                for number in range(FAMILIES):
                    for _ in range(dice.randrange(4)):
                        act(dice.choice(names(number)), step, dice.choice(("exclude", "include", "withdraw", "release", "release", "own", "own", "own", "age", "swap", "swap")))
                    loose = names(number)[2]
                    if dice.random() < 0.7:
                        act(dice.choice([one for one in names(number)[:2 if dice.random() < 0.8 else 3] if status(one) == ""] or [loose]), step, "play")
                    if dice.random() < 0.8:
                        act(loose, step, "unlink" if linked_here(loose) else "link")
                look(step)
                continue
            export()
            if dice.random() < 0.8:
                playing = avatars()
                undoable, before = sync()
                look(step), keeps_playing(playing, step)
                playing = avatars()
                if undoable and dice.random() < 0.4:
                    variant_undo.undo()
                    above.update(before)
                    done["undo"] += 1
                    for name in everybody:
                        story[name].append("undo")
                    look(step), keeps_playing(playing, step)
    return {"failures": failures, "done": done}


ROLES = {f.__name__: f for f in (moves, world)}


def main():
    first, seeds = int((sys.argv[1:2] or ["0"])[0]), int((sys.argv[2:3] or [SEEDS])[0])
    bad = 0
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
        seen = {kind: got["done"].get(kind, 0) for kind in ("exclude", "include", "withdraw", "release", "own", "unlink", "link", "age", "swap", "play", "undo")}
        never = [kind for kind, count in seen.items() if count < (LINKS if kind == "link" else 1)]
        ok = not kinds and not never
        bad += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} seed {seed}: {FAMILIES * len(KINDS)} characters, {STEPS} steps, {time.monotonic() - begun:.0f} s; went through: {seen}; failures: {dict(kinds)}"
              + (f"; too rare: {never}" if never else ""), flush=True)
        for kind in kinds:
            _, name, step, what, story, above = next(one for one in got["failures"] if one[0] == kind)
            print(f"         {kind}: {name} at step {step}: {what}\n         its story: {story}\n         of its leader: {above}")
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
