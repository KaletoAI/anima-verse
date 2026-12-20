#!/usr/bin/env python3
"""Visible events and the named reply under the avatar's floor.

Usage:
    ./.venv/bin/python scripts/smoke_visible_events.py

Runs WITHOUT the server and without a real world: storage and the clip library
are redirected to temp dirs before the first app import; everything the code
reads from the world (presence, avatar flag, sleep, relationships, the
outfit state) is stubbed. No LLM runs: a bump is in-memory bookkeeping of a
fresh AgentLoop.

The rules under test (app/core/visible_events.py, AgentLoop.dispatch_visible_event,
AgentLoop._floor_mention_reply) and the results derived from them BY HAND:

[1] exposure_grew(before, after) — "after" shows more when it wears nothing
    and "before" did not, or has a fragment "before" did not have:
      (F,{})        -> (F,{a})       True   new fragment
      (F,{a})       -> (F,{a})       False  nothing new
      (F,{a,b})     -> (F,{a})       False  covered up
      (F,{a})       -> (T,{a})       True   now wears nothing
      (T,{})        -> (F,{})        False  dressed again

[2] on_outfit_changed(name) keeps the last seen exposure per character and
    calls notice ONLY when it grew. Sequence for Kira (not player-controlled),
    exposure stubbed per call:
      a) (F,{breasts}, "exposed breasts") first sight -> notice once, text
         "Kira is now uncovered in front of you: exposed breasts.", kind "exposure"
      b) the same again                               -> no notice
      c) (F,{}, "") covered up                        -> no notice
      d) (F,{breasts}, ...) again                     -> notice (grew from {})
    Kai is player-controlled: (F,{x}, "x") -> no notice (his wardrobe routes
    announce themselves).

[3] notice() cooldown: one sight per room and kind within 45 s. The dispatch
    is stubbed to answer "Maximilian Brenner":
      a) kind "exposure"                    -> "Maximilian Brenner"
      b) kind "exposure" again at once      -> ""  (cooldown)
      c) kind "intimacy"                    -> "Maximilian Brenner" (other kind)
      d) the exposure stamp moved 46 s back -> "Maximilian Brenner"
      e) a dispatch that finds nobody ("") sets no stamp: kind "x" twice with
         the stub answering "" then "Spoty" -> "", "Spoty"

[4] dispatch_visible_event(actor="Kira", involved=["Kai"]) with
    addressable_for(Kira) = [Kai, Maximilian Brenner, Spoty, Sleeper, Ghost]:
    Kai is involved, Ghost is not respond-eligible, Sleeper is asleep, so the
    bystanders are [Maximilian Brenner, Spoty] in that order. The draw is
    pinned to pick index 0 -> "Maximilian Brenner" is bumped as an
    opportunity (obligatory False) answering Kira, with hint == content ==
    the sight text. With only Kai and Kira around -> "" and nothing bumped.

[5] dispatch_room_reactions while the avatar holds the floor: room
    gasthaus/schankstube with Kai (avatar), Kira, Maximilian Brenner; Kira
    (NPC) speaks to Kai, and the room has already spent its one AI round
    (_room_ai_turns = 1), so the backstop branch is reached:
      a) "Maximilian Brenner bekommt nichts." -> chime ["Maximilian Brenner"]
      b) the same line again on the same loop -> chime [] (used for this beat)
      c) after reset_room_energy (a new beat)  -> chime ["Maximilian Brenner"]
      d) fresh loop, "Brenner bekommt nichts." -> chime [] (a last name alone
         is no mention — repo rule, no name resolution)
      e) fresh loop, the full-name line whispered -> chime []

[6] the inventory's worn-state funnel (_notify_outfit_changed) runs the
    exposure check once per STORED change and not for a write that failed:
    stored=True -> on_outfit_changed("Kira") called once; stored=False -> not.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

STORAGE = Path(tempfile.mkdtemp(prefix="visible-events-storage-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="visible-events-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()  # empty world: profile reads find no row instead of no table

from datetime import timedelta  # noqa: E402

from app.core import agent_loop as al  # noqa: E402
from app.core import chime_select  # noqa: E402
from app.core import conversation_pairs  # noqa: E402
from app.core import perception  # noqa: E402
from app.core import room_entry  # noqa: E402
from app.core import visible_events as ve  # noqa: E402
from app.models import account, character, relationship, world  # noqa: E402

FAILED = []


def check(name, got, expected):
    ok = got == expected
    print(f"  [{'OK  ' if ok else 'FAIL'}] {name}"
          + ("" if ok else f" — got {got!r}, expected {expected!r}"))
    if not ok:
        FAILED.append(name)


class FixedRandom:
    """Pinned draw and pick, so the selection is arithmetic, not luck."""

    def __init__(self, draw=0.0, pick=0):
        self.draw, self.pick = draw, pick

    def random(self):
        return self.draw

    def choices(self, population, weights=None, k=1):
        return [population[self.pick % len(population)]]


_REAL_SELECT = chime_select.select_chimer


def _pinned_select(candidates, **kwargs):
    kwargs.pop("rng", None)
    return _REAL_SELECT(candidates, rng=FixedRandom(0.0, 0), **kwargs)


chime_select.select_chimer = _pinned_select

# ── [1] ────────────────────────────────────────────────────────────────
print("[1] exposure_grew")
F, T = False, True
check("new fragment", ve.exposure_grew((F, frozenset()), (F, frozenset({"a"}))), True)
check("nothing new", ve.exposure_grew((F, frozenset({"a"})), (F, frozenset({"a"}))), False)
check("covered up", ve.exposure_grew((F, frozenset({"a", "b"})), (F, frozenset({"a"}))), False)
check("now wears nothing", ve.exposure_grew((F, frozenset({"a"})), (T, frozenset({"a"}))), True)
check("dressed again", ve.exposure_grew((T, frozenset()), (F, frozenset())), False)

# ── [2] ────────────────────────────────────────────────────────────────
print("[2] on_outfit_changed keeps a baseline and notices growth only")
notices = []
_real_notice = ve.notice
ve.notice = lambda actor, text, **kw: notices.append((actor, text, kw.get("kind"))) or "X"
account.is_player_controlled = lambda name: name == "Kai"
state = {}
ve._exposure = lambda name: state[name]
ve._seen_exposure.clear()

state["Kira"] = (False, frozenset({"breasts"}), "exposed breasts")
ve.on_outfit_changed("Kira")
check("a) first sight noticed", notices,
      [("Kira", "Kira is now uncovered in front of you: exposed breasts.", "exposure")])
ve.on_outfit_changed("Kira")
check("b) same again: nothing", len(notices), 1)
state["Kira"] = (False, frozenset(), "")
ve.on_outfit_changed("Kira")
check("c) covered up: nothing", len(notices), 1)
state["Kira"] = (False, frozenset({"breasts"}), "exposed breasts")
ve.on_outfit_changed("Kira")
check("d) uncovered again: noticed", len(notices), 2)
state["Kai"] = (False, frozenset({"x"}), "x")
ve.on_outfit_changed("Kai")
check("the avatar is not noticed here", len(notices), 2)
ve.notice = _real_notice

# ── [3] ────────────────────────────────────────────────────────────────
print("[3] notice cooldown per room and kind")
ve._place_key = lambda actor: "loc/room"
ve._last_event.clear()


class StubLoop:
    answer = "Maximilian Brenner"

    def dispatch_visible_event(self, **kw):
        return self.answer


stub = StubLoop()
al.get_agent_loop = lambda: stub
check("a) first exposure", ve.notice("Kira", "sight", kind="exposure"), "Maximilian Brenner")
check("b) again at once", ve.notice("Kira", "sight", kind="exposure"), "")
check("c) other kind", ve.notice("Kira", "sight", kind="intimacy"), "Maximilian Brenner")
ve._last_event[("loc/room", "exposure")] -= timedelta(seconds=46)
check("d) 46 s later", ve.notice("Kira", "sight", kind="exposure"), "Maximilian Brenner")
stub.answer = ""
check("e) nobody found", ve.notice("Kira", "sight", kind="x"), "")
stub.answer = "Spoty"
check("e) no stamp was set", ve.notice("Kira", "sight", kind="x"), "Spoty")

# ── [4] ────────────────────────────────────────────────────────────────
print("[4] dispatch_visible_event picks one bystander")
perception.addressable_for = lambda name: ["Kai", "Maximilian Brenner", "Spoty",
                                           "Sleeper", "Ghost"]
al._is_respond_eligible = lambda name: name not in ("Ghost", "Kai")
character.is_character_sleeping = lambda name, profile=None: name == "Sleeper"
relationship.get_relationship = lambda a, b: None
loop = al.AgentLoop()
sight = "Kira is now uncovered in front of you: exposed breasts."
got = loop.dispatch_visible_event(actor="Kira", text=sight, involved=["Kai"])
check("Brenner reacts", got, "Maximilian Brenner")
entry = loop._respond_to.get("Maximilian Brenner") or {}
check("as an opportunity", entry.get("obligatory"), False)
check("answering Kira", entry.get("speaker"), "Kira")
check("hint is the sight", entry.get("hint"), sight)
check("content is the sight", entry.get("content"), sight)
check("nobody else bumped", sorted(loop._respond_to), ["Maximilian Brenner"])
perception.addressable_for = lambda name: ["Kai"]
loop = al.AgentLoop()
check("only the involved there", loop.dispatch_visible_event(
    actor="Kira", text=sight, involved=["Kai"]), "")
check("nothing bumped", loop._respond_to, {})

# ── [5] ────────────────────────────────────────────────────────────────
print("[5] named reply while the avatar holds the floor")
LOC, ROOM = "gasthaus", "schankstube"
KEY = f"{LOC}/{ROOM}"
room_entry.characters_in_room = lambda loc, room: ["Kai", "Kira", "Maximilian Brenner"]
character.get_character_current_location = lambda name: LOC
character.get_movement_target = lambda name: ""
account.is_player_controlled = lambda name: name == "Kai"
perception.nearby_in_the_open = lambda name: []
conversation_pairs.partners_in_room = lambda loc, room: {}
world.get_location_by_id = lambda loc: {"id": LOC, "chattiness": 0.5}
al._is_respond_eligible = lambda name: name != "Kai"
al._halt_addressed_wanderer = lambda name: False


def spoken(loop, content, volume="normal"):
    loop._room_ai_turns[KEY] = 1
    return loop.dispatch_room_reactions(
        speaker="Kira", content=content, volume=volume, location_id=LOC,
        room_id=ROOM, addressees=["Kai"], is_avatar=False)["chime"]


loop = al.AgentLoop()
full = "Maximilian Brenner bekommt nichts."
check("a) named by full name", spoken(loop, full), ["Maximilian Brenner"])
check("b) once per beat", spoken(loop, full), [])
loop.reset_room_energy(LOC, ROOM, "Kira")
check("c) a new beat", spoken(loop, full), ["Maximilian Brenner"])
check("d) last name alone", spoken(al.AgentLoop(), "Brenner bekommt nichts."), [])
check("e) whispered", spoken(al.AgentLoop(), full, volume="whisper"), [])

# ── [6] ────────────────────────────────────────────────────────────────
print("[6] the worn-state funnel triggers the exposure check")
from app.models import inventory  # noqa: E402
seen_calls = []
ve.on_outfit_changed = lambda name: seen_calls.append(name)
inventory._notify_outfit_changed("Kira", "smoke", stored=True)
check("stored change: checked once", seen_calls, ["Kira"])
inventory._notify_outfit_changed("Kira", "smoke", stored=False)
check("failed write: not checked", seen_calls, ["Kira"])

if FAILED:
    print(f"FAILED: {len(FAILED)} check(s): {', '.join(FAILED)}")
    sys.exit(1)
print("all checks passed")
