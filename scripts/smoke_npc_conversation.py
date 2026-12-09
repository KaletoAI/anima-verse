#!/usr/bin/env python3
"""Smoke run for temporary-NPC conversations (spec-npc-conversation.md § 7).

Throwaway storage, throwaway world DB, no server, no LLM: every model turn is
a fake that hands back a canned string. What is measured is the VALIDATION and
the APPLICATION — utterances written, the cascade called, invitations answered.

Stubs: ``embedding.embed`` -> None (pose catalog resolves by alias equality);
``agent_loop.get_agent_loop`` -> a recorder (no loop thread, no real cascade);
``interaction_engine.start_interaction`` -> a recorder in (e) and (i).

Hand-derived expectations, case by case:
  (a) Mode ``turns``, the avatar is at the location, NPC B stands in the same
      room, and A answers with a ``say`` addressed to B. That must write
      exactly ONE utterance, with ``speaker=A``, ``addressees=[B]`` and
      ``source=npc_action``. ``reset_room_energy`` is called once and
      ``dispatch_room_reactions`` once, with ``addressees=[B]`` and
      ``is_avatar=False``. The prompt carries B with its role plus A's goals,
      arrival reason and dialogue style.
  (b) A ``say`` addressed to a name that does not stand in the room. Nothing
      is spoken and nothing is dispatched — an addressee who is not there
      cannot hear. The room and the activity of the same answer are still
      written, because a bad addressee never costs the rest of the turn.
  (c) No avatar at the location. ``talk_allowed`` is False and ``present`` is
      empty, so the room block never offers anybody to talk to. A ``say`` that
      the model produces anyway is ignored — no utterance is written.
  (d) A ``say`` and a room change in the SAME answer. The room change wins:
      the NPC stands in the new room afterwards and no utterance is written,
      because the sentence was meant for the room it just left. A ``pair`` in
      such a turn is dropped for the same reason — the partner would be in
      the room the NPC has just left, so the invitation could never bind.
  (e) Mode ``turns`` with a valid ``pair`` key. ``create_invite`` writes an
      invitation, and the hook ``_on_invited`` makes a temporary NPC accept
      right away, so ``resolve_invite`` is called with ``accept=True`` (the
      engine start is monkeypatched and returns ``started``). The ROW says so
      the moment ``create_invite`` returns (``accepted``) — a caller that
      reports "asked" without reading it back would promise an answer that
      has already been given. A full character as the invitee keeps the
      respond-lane path — that is the regression. Failed pair starts are
      covered by smoke_interaction.py.
  (f) ``mode == "off"`` produces no conversation block at all and a ``say`` is
      ignored. ``mode == "scene"`` behaves the same way inside a house. Out in
      the open with an ``npc_home``, ``talk_allowed`` is True again.
  (f3) The HOME variant of ``npc_action`` WITH a conversation: an NPC with a
      circle home, a second temporary NPC 10 m away (inside the 20 m hearing
      radius) and the avatar 100 m away (inside the 150 m spawn radius).
      ``talk_allowed`` is True, the partner is offered, and both prompt parts
      render — the home branch of the talk block, which no other case reaches.
  (g) Mode ``scene``: a room with A and B, the avatar at the location, and an
      answer of three lines, one of them from a stranger "C". Only the two
      known speakers are written, in answer order with one shared timestamp
      and ascending ids, A's activity is written too, and exactly ONE dispatch
      goes out with ``exclude={A, B}``. A second run inside the cooldown calls
      no LLM.
  (h) Mode ``scene`` with only a single NPC in the room makes no call — a
      scene needs two voices. A room without the avatar at the location makes
      no call either, because nobody is there to watch it.
  (i) Mode ``scene`` with a valid ``pair`` key creates an invitation; the
      interact hook accepts it at once for a temporary NPC, so
      ``start_interaction(A, B, key)`` (monkeypatched) is called and no
      invitation stays open.
  (j) ``build_chat_context`` resolves the chat model through
      ``chat_llm_task``: a temporary NPC answers through ``npc_talk``, a full
      character through ``chat_stream``. An unknown name is treated as an
      ordinary character — the routing fails open, an unreadable sheet must
      never break a chat reply.
  (k) Action history contains only speech the NPC actually perceived in its
      current room. A whisper to somebody else and a shout from another room
      stay out. Eight public lines followed by a movement trace yield the last
      six public lines in order: history-2 through history-7. Outdoors, speech
      heard before a speaker walks away remains available; speech not heard
      before a distant speaker approaches never becomes retrospective knowledge.
  (l) Quest knowledge in ``npc_scenes``: when participant A (``Gudrun``) is
      bound to ``giver_role`` of an ``open`` quest run (ready template
      "Cellar errand", summary "{giver} needs the cellar key.", step 0
      "Bring the key to {place}." bound to ``Mill``) and participant B
      (``Halvard``) has no quest, ``prompt_vars`` sets A's ``quest`` to
      ``"- You want an adventurer to: Gudrun needs the cellar key. — next: Bring the key to Mill."``
      and B's ``quest`` to ``""``. Rendering ``tasks/npc_scene.md`` puts
      ``"  Quest (private knowledge, never recite it; it may steer the talk): - You want an adventurer to: Gudrun needs the cellar key. — next: Bring the key to Mill."``
      once in the user prompt (for A) and no ``"Quest (private"`` line for B;
      once the run is cancelled, no ``"Quest (private"`` line renders. If
      ``quest_prompt.block_for`` raises, ``prompt_vars`` falls back to ``""``
      without breaking the scene.

Usage:  ./.venv/bin/python scripts/smoke_npc_conversation.py
"""
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="npcconv-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="npcconv-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(STORAGE / "instance")
from app.core import config, db  # noqa: E402
config.load(STORAGE / "config.json")
db.init_schema()

from app.core import agent_loop, embedding, interaction_engine, npc_actions  # noqa: E402
from app.core.chat_engine import chat_llm_task  # noqa: E402
from app.core.npc_ops import apply_npc  # noqa: E402
from app.core.timeutils import game_time  # noqa: E402
from app.core.users import create_user, update_user  # noqa: E402
from app.models import perception_store, world  # noqa: E402
from app.models.character import (force_set_status,  # noqa: E402
                                  get_character_current_room,
                                  get_effective_activity,
                                  list_temporary_npcs,
                                  save_character_profile,
                                  save_character_current_location)

embedding.embed = lambda text: None

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


# ── the world ───────────────────────────────────────────────────────────────
LOC = world.add_location(
    "Roadhouse", "A stone house at the fork.",
    rooms=[{"id": "taproom", "name": "Taproom", "description": "Benches.",
            "activity_hint": "serving guests at the long table"},
           {"id": "kitchen", "name": "Kitchen", "description": "Soot.",
            "activity_hint": "cooking and washing up"}])
LOC_ID = LOC["id"]
MILL = world.add_location("Mill", "A watermill downstream.",
                          rooms=[{"id": "floor", "name": "Grinding floor",
                                  "description": "Dust."}])
MILL_ID = MILL["id"]


def set_npc_config(**values) -> None:
    cfg = config.get_all()
    cfg.setdefault("npc", {}).update(values)
    config.save(cfg, STORAGE / "config.json")


set_npc_config(require_assets=False, action_tick_enabled=True,
               action_interval_game_minutes=30, action_batch=5, max_alive=50,
               conversation_mode="turns", scene_interval_game_minutes=45,
               scene_batch=1, scene_max_npcs=3)


def make_npc(name: str, *, location_id: str = LOC_ID, room_id: str = "taproom",
             task: str = "tends the bar", role: str = "", extra=None) -> str:
    data = {"character_name": name,
            "character_appearance": "a weathered innkeeper",
            "outfit_description": "a grey linen apron",
            "standing_task": task, "dialogue_style": "short, dry sentences",
            "arrival_reason": "has run this place for years",
            "npc_goals": "sell the last barrel\nkeep the taproom quiet"}
    data.update(extra or {})
    apply_npc(data, location_id, room_id, template="npc-temporary",
              slot_role=role, created_by="smoke_npc_conversation")
    return name


# NOT "Player": that name is in `_RESERVED_NAMES` and `save_character_profile`
# silently skips it — the avatar would never exist and every place would be empty.
AVATAR = "Runa"
save_character_profile(AVATAR, {"character_name": AVATAR,
                                "template": "human-roleplay"}, create_new=True)
_uid = create_user("demo", "smoke-password", allowed_characters=[AVATAR])
update_user(_uid, settings={"active_character": AVATAR})
save_character_current_location(AVATAR, LOC_ID)
force_set_status(AVATAR, room="kitchen")   # same place, another room

FULL = "Ingrid"     # an ordinary character: never a partner, keeps the bump path
save_character_profile(FULL, {"character_name": FULL,
                              "template": "human-roleplay"}, create_new=True)
save_character_location = save_character_current_location


class FakeResponse:
    def __init__(self, content):
        self.content = content


class FakeLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, task, system_prompt, user_prompt, **kwargs):
        self.calls.append({"task": task, "system": system_prompt,
                           "user": user_prompt, "kwargs": kwargs})
        idx = min(len(self.calls) - 1, len(self.answers) - 1)
        return FakeResponse(self.answers[idx])


class FakeLoop:
    """Records what the tick asks of the agent loop instead of running it."""

    def __init__(self):
        self.resets = []
        self.dispatches = []
        self.bumps = []

    def reset_room_energy(self, location_id, room_id, who=""):
        self.resets.append((location_id, room_id, who))

    def dispatch_room_reactions(self, **kwargs):
        self.dispatches.append(kwargs)
        return {"obligatory": list(kwargs.get("addressees") or []), "chime": []}

    def bump_respond(self, name, **kwargs):
        self.bumps.append((name, kwargs))
        return True


LOOP = FakeLoop()
agent_loop.get_agent_loop = lambda: LOOP


def isolate(*keep: str) -> None:
    now = game_time()
    for name in list_temporary_npcs():
        if name not in keep:
            npc_actions._last_action[name] = now
    for name in keep:
        npc_actions._last_action.pop(name, None)


def utterances(location_id=LOC_ID, room_id="taproom"):
    """The SPOKEN lines of a room. The storyteller's movement traces
    (``source="movement"``, written by every placement and room change) are
    not speech and are left out — the checks count what somebody said."""
    rows = perception_store.get_room_utterances(location_id, room_id, limit=50)
    return [r for r in rows if (r.get("meta") or {}).get("source") != "movement"]


# ── (j) the chat task of a temporary NPC ────────────────────────────────────
print("(j) temporary NPCs answer through npc_talk, everyone else through chat_stream")
A = make_npc("Gudrun")
check("temporary NPC -> npc_talk", chat_llm_task(A), "npc_talk")
check("ordinary character -> chat_stream", chat_llm_task(FULL), "chat_stream")
check("unknown name -> chat_stream", chat_llm_task("nobody"), "chat_stream")

# ── (a) the tick opens a conversation ───────────────────────────────────────
print("(a) a say to a present NPC becomes one utterance and one cascade")
B = make_npc("Halvard", task="chops wood", role="woodcutter")
isolate(A)
LLM = FakeLLM('{"room": "taproom", "activity": "Sie poliert Glaeser.", "pose": "",'
              ' "say": {"to": "Halvard", "line": "Halvard, das letzte Fass muss weg."}}')
res = npc_actions.run_action_for(A, llm=LLM)
check("the turn reports whom it spoke to", res.get("said_to") if res else None, B)
rows = utterances()
check("exactly one utterance in the taproom", len(rows), 1)
check("spoken by A", rows[0]["speaker"], A)
check("addressed to B", list(rows[0].get("addressees") or []), [B])
check("marked as the tick's line", (rows[0].get("meta") or {}).get("source"),
      "npc_action")
check("the room energy was reset once", LOOP.resets, [(LOC_ID, "taproom", A)])
check("and the cascade was called once with B addressed",
      [(d["speaker"], d["addressees"], d["is_avatar"]) for d in LOOP.dispatches],
      [(A, [B], False)])
_user = LLM.calls[0]["user"]
check("the prompt lists B with role", ("Halvard" in _user, "woodcutter" in _user),
      (True, True))
check("and carries A's goals, reason and style",
      ("sell the last barrel" in _user, "has run this place" in _user,
       "short, dry sentences" in _user), (True, True, True))
check("the answer budget grew for the line", LLM.calls[0]["kwargs"].get("max_tokens"), 320)
check("the activity was still written", get_effective_activity(A), "Poliert Glaeser.")

# ── (b) an absent addressee is discarded ────────────────────────────────────
print("(b) a say to someone not in the room writes nothing")
LOOP.resets.clear(); LOOP.dispatches.clear()
isolate(A)
LLM = FakeLLM('{"room": "taproom", "activity": "Sie wischt den Tresen.",'
              ' "say": {"to": "Ingrid", "line": "Ingrid!"}}')
res = npc_actions.run_action_for(A, llm=LLM)
check("no addressee reported", res.get("said_to") if res else None, "")
check("still one utterance (the old one)", len(utterances()), 1)
check("no cascade", LOOP.dispatches, [])
check("but the activity was written", get_effective_activity(A), "Wischt den Tresen.")

# ── (c) no avatar at the place → no talk block ─────────────────────────────
print("(c) without an avatar at the place there is no conversation")
C = make_npc("Sigrun", location_id=MILL_ID, room_id="floor", task="grinds flour")
D = make_npc("Ragnar", location_id=MILL_ID, room_id="floor", task="hauls sacks")
isolate(C)
LLM = FakeLLM('{"room": "floor", "activity": "Sie mahlt.", "say": {"to": "Ragnar", "line": "He!"}}')
npc_actions.run_action_for(C, llm=LLM)
check("the prompt has no partner list", "Ragnar" in LLM.calls[0]["user"], False)
check("no utterance at the mill", len(utterances(MILL_ID, "floor")), 0)
check("no cascade", LOOP.dispatches, [])
check("talk_allowed says no", npc_actions.talk_allowed(C, {}), False)
check("but present_partners alone would list Ragnar",
      [p["name"] for p in npc_actions.present_partners(C)], [D])

# ── (d) no talking while walking out ───────────────────────────────────────
print("(d) a say in the same turn as a room change is dropped")
isolate(A)
LLM = FakeLLM('{"room": "kitchen", "activity": "Sie holt Rueben.",'
              ' "say": {"to": "Halvard", "line": "Bis gleich."}}')
res = npc_actions.run_action_for(A, llm=LLM)
check("the move happened", get_character_current_room(A), "kitchen")
check("nothing was said", (res.get("said_to") if res else None, len(utterances())),
      ("", 1))
force_set_status(A, room="taproom")

# … and a pair proposal in such a turn binds nothing either. No pair clip
# lives in the throwaway ANIMATION_CLIPS_DIR, so the catalog offers no pair
# pose of its own: "shaking hands" is a real catalog key (``participants: 2``)
# and ``handshake`` is the clip it names.
_real_partner_poses = interaction_engine.partner_poses
interaction_engine.partner_poses = lambda: [("shaking hands", "handshake")]
PAIR_KEY = "shaking hands"
isolate(A)
LLM = FakeLLM('{"room": "kitchen", "activity": "Sie holt Rueben.",'
              ' "pair": {"with": "Halvard", "pose": "%s"}}' % PAIR_KEY)
res = npc_actions.run_action_for(A, llm=LLM)
# Back into the taproom BEFORE the count: an open invitation of an inviter
# who stands elsewhere is filtered out at read time, and that filter would
# hide the very row this asks about.
force_set_status(A, room="taproom")
check("nobody was invited while walking out",
      ((res.get("invited") if res else None),
       interaction_engine.pending_invites_for(B)), ("", []))
interaction_engine.partner_poses = _real_partner_poses

# ── (f) the mode switch ────────────────────────────────────────────────────
print("(f) mode off / scene indoors: no talk; scene outdoors with a home: talk")
set_npc_config(conversation_mode="off")
check("off -> not allowed", npc_actions.talk_allowed(A, {}), False)
set_npc_config(conversation_mode="scene")
check("scene indoors -> not allowed", npc_actions.talk_allowed(A, {}), False)
check("scene with a home area -> allowed (avatar within spawn radius)",
      npc_actions.talk_allowed(A, {"npc_home": {"kind": "circle"}}), True)
set_npc_config(conversation_mode="turns")
check("turns -> allowed", npc_actions.talk_allowed(A, {}), True)
isolate(A)
set_npc_config(conversation_mode="off")
LLM = FakeLLM('{"room": "taproom", "activity": "Sie poliert.", "say": {"to": "Halvard", "line": "Na?"}}')
res = npc_actions.run_action_for(A, llm=LLM)
check("off: the say is ignored", (res.get("said_to") if res else None, len(utterances())), ("", 1))
set_npc_config(conversation_mode="turns")

# ── (f2) outdoors the avatar has to be within the spawn radius ─────────────
print("(f2) outdoors: avatar within npc.spawn_radius_m of the NPC's point")
from app.models.character import set_character_pos  # noqa: E402
E = make_npc("Eirik", location_id="", room_id="", task="watches the road")
set_character_pos(E, 1000.0, 1000.0)          # far from every location
set_character_pos(AVATAR, 1100.0, 1000.0)     # 100 m away, radius default 150
check("100 m away -> at the place", npc_actions.avatar_at_place(E), True)
set_character_pos(AVATAR, 1200.0, 1000.0)     # 200 m away
check("200 m away -> not at the place", npc_actions.avatar_at_place(E), False)
save_character_current_location(AVATAR, LOC_ID)
force_set_status(AVATAR, room="kitchen")
check("avatar back at the Roadhouse", npc_actions.avatar_at_place(A), True)

# ── (f3) the HOME variant of the prompt, with a conversation ───────────────
print("(f3) outdoors with a home area: the home prompt carries the talk block")
from app.core.npc_home import circle_home  # noqa: E402
from app.models.character import get_character_profile  # noqa: E402

F = make_npc("Frode", location_id="", room_id="", task="mends the fence")
set_character_pos(E, 1000.0, 1000.0)
set_character_pos(F, 1010.0, 1000.0)      # 10 m — inside the 20 m hearing radius
set_character_pos(AVATAR, 1100.0, 1000.0)  # 100 m — inside the 150 m spawn radius
_prof = get_character_profile(E) or {}
_prof["npc_home"] = circle_home(LOC_ID, 1000.0, 1000.0, 30.0)
save_character_profile(E, _prof)
set_npc_config(conversation_mode="turns")
v = npc_actions.prompt_vars(E)
check("home: talk is allowed with F in earshot", v.get("talk_allowed"), True)
check("home: F is the partner offered",
      [p["name"] for p in v.get("present") or []], [F])
save_character_current_location(AVATAR, LOC_ID)
force_set_status(AVATAR, room="kitchen")


# ── (e) a pair proposal: invitation created, the hook answers yes ──────────
print("(e) pair: the invite is created and a temporary NPC accepts at once")
import plugins.interact.register  # noqa: E402,F401 — registers the hook

interaction_engine.partner_poses = lambda: [("shaking hands", "handshake")]
STARTED = []
_real_start = interaction_engine.start_interaction


def _record_start(a, b, pose, **_kwargs):
    STARTED.append((a, b, pose))
    return {"id": "fake", "kind": "handshake"}



interaction_engine.start_interaction = _record_start
PAIR_KEY = npc_actions._pair_pose_keys()[0] if npc_actions._pair_pose_keys() else ""
check("the catalog offers at least one pair key", bool(PAIR_KEY), True)
isolate(A)
LLM = FakeLLM('{"room": "taproom", "activity": "Sie tritt vor.",'
              ' "pair": {"with": "Halvard", "pose": "%s"}}' % PAIR_KEY)
res = npc_actions.run_action_for(A, llm=LLM)
check("the turn reports the invitation", res.get("invited") if res else None, B)
check("no open invitation is left", interaction_engine.pending_invites_for(B), [])

# The row itself must say so: the hook answers INSIDE create_invite, so a
# caller that reports "asked" without reading the row back tells the player
# to wait for an answer that was already given.
_inv_id = interaction_engine.create_invite(A, B, PAIR_KEY)
check("the row is accepted the moment create_invite returns",
      (interaction_engine.get_invite(_inv_id) or {}).get("status"), "accepted")


# an ordinary character invitee keeps the bump path
LOOP.bumps.clear(); STARTED.clear()
save_character_current_location(FULL, LOC_ID)
force_set_status(FULL, room="taproom")
interaction_engine.create_invite(A, FULL, PAIR_KEY)
check("an ordinary character is bumped, not auto-accepted",
      ([b[0] for b in LOOP.bumps], STARTED), ([FULL], []))
interaction_engine.clear_invites_for(FULL)
interaction_engine.start_interaction = _real_start
interaction_engine.partner_poses = _real_partner_poses

# ── (g) scene mode: one call writes the exchange ───────────────────────────
print("(g) scene: three lines, one from a stranger, activities, one excluded cascade")
from app.core import npc_scenes  # noqa: E402
from app.core.game_time import GameDuration  # noqa: E402
from app.core.timeutils import set_game_time  # noqa: E402
set_npc_config(conversation_mode="scene")
npc_actions._last_action.clear()
LOOP.resets.clear(); LOOP.dispatches.clear()
force_set_status(A, room="taproom"); force_set_status(B, room="taproom")
save_character_current_location(FULL, MILL_ID); force_set_status(FULL, room="floor")
cands = npc_scenes.candidate_rooms()
check("the taproom with A and B is the one candidate",
      [(l, r, sorted(n)) for l, r, n in cands], [(LOC_ID, "taproom", sorted([A, B]))])
before = len(utterances())
SCENE = FakeLLM('{"lines": [{"speaker": "Gudrun", "line": "Halvard, hilf mir mit dem Fass."},'
                ' {"speaker": "Carl", "line": "Ich bin nicht hier."},'
                ' {"speaker": "Halvard", "line": "Gleich, das Holz zuerst."}],'
                ' "pair": null, "activities": {"Gudrun": "Sie rollt das Fass zur Tuer."}}')
res = npc_scenes.run_scene_for(LOC_ID, "taproom", [A, B], llm=SCENE)
check("two lines survived, the stranger's fell", res, {"lines": 2, "activities": 1, "pair": False})
rows = utterances()[before:]
check("two new utterances in answer order", [(r["speaker"], r["content"]) for r in rows],
      [(A, "Halvard, hilf mir mit dem Fass."), (B, "Gleich, das Holz zuerst.")])
check("one stamp, ascending ids", (rows[0]["ts"] == rows[1]["ts"], rows[0]["id"] < rows[1]["id"]),
      (True, True))
check("each addressed to the other", [list(r.get("addressees") or []) for r in rows], [[B], [A]])
check("marked as scene lines", [(r.get("meta") or {}).get("source") for r in rows],
      ["npc_scene", "npc_scene"])
check("A's activity was written, verb first", get_effective_activity(A), "Rollt das Fass zur Tuer.")
check("the room energy was reset once", LOOP.resets, [(LOC_ID, "taproom", B)])
check("one cascade, participants excluded, last line",
      [(d["speaker"], d["content"], sorted(d.get("exclude") or [])) for d in LOOP.dispatches],
      [(B, "Gleich, das Holz zuerst.", sorted([A, B]))])
check("the prompt carried both sheets and the room hint",
      ("tends the bar" in SCENE.calls[0]["user"], "chops wood" in SCENE.calls[0]["user"],
       "serving guests" in SCENE.calls[0]["user"]), (True, True, True))
# The recent block is the last six SPOKEN rows: the storyteller's movement
# traces (six of them since (a) by now) are filtered out, so A's line from
# (a) is still in the window and no trace shows up.
check("and the previous room lines, movement traces excluded",
      ("Spoken here before" in SCENE.calls[0]["user"],
       "das letzte Fass muss weg" in SCENE.calls[0]["user"],
       "- Narrator:" in SCENE.calls[0]["user"],
       "Storyteller" in SCENE.calls[0]["user"]), (True, True, False, False))
check("the budget is capped", SCENE.calls[0]["kwargs"].get("max_tokens"), 600)
check("the call names the room and no participant",
      (SCENE.calls[0]["kwargs"].get("label"),
       SCENE.calls[0]["kwargs"].get("agent_name")),
      (f"NPC scene {LOC_ID}/taproom", ""))
check("the room is on cooldown now", npc_scenes.candidate_rooms(), [])
set_game_time(game_time() + GameDuration.of(minutes=46))
check("46 game minutes later it is due again",
      [(l, r) for l, r, _n in npc_scenes.candidate_rooms()], [(LOC_ID, "taproom")])

# ── (h) who is never a scene ───────────────────────────────────────────────
print("(h) one NPC alone, or no avatar at the place: no scene")
force_set_status(B, room="kitchen")
check("A alone in the taproom -> nothing", npc_scenes.candidate_rooms(), [])
force_set_status(B, room="taproom")
check("the mill (C, D, no avatar) is never a candidate",
      [(l, r) for l, r, _n in npc_scenes.candidate_rooms()], [(LOC_ID, "taproom")])
set_npc_config(conversation_mode="turns")
check("mode turns -> no scene candidates at all", npc_scenes.candidate_rooms(), [])
set_npc_config(conversation_mode="scene")
npc_scenes._last_scene.clear()
SCENE = FakeLLM("no json here", "still none")
check("twice broken JSON -> nothing", npc_scenes.run_scene_for(LOC_ID, "taproom", [A, B], llm=SCENE), None)
check("two calls (one repair)", len(SCENE.calls), 2)
check("and the cooldown was stamped anyway", f"{LOC_ID}/taproom" in npc_scenes._last_scene, True)
npc_scenes._last_scene.clear()
before = len(utterances())
SCENE = FakeLLM('{"lines": {"speaker": "Gudrun"}, "pair": null, "activities": {}}')
check("lines as an object -> nothing", npc_scenes.run_scene_for(LOC_ID, "taproom", [A, B], llm=SCENE), None)
check("and no new utterance", len(utterances()), before)

# ── (i) the scene may bind a pair ──────────────────────────────────────────
print("(i) scene: a pair is proposed as an invitation the NPC accepts at once")
# The throwaway clip dir has no pair clip, so the catalog offers no pair key
# of its own — the same stand-in as in (d)/(e).
interaction_engine.partner_poses = lambda: [("shaking hands", "handshake")]
STARTED.clear()
interaction_engine.start_interaction = _record_start
npc_scenes._last_scene.clear()
SCENE = FakeLLM('{"lines": [{"speaker": "Gudrun", "line": "Komm."}, {"speaker": "Halvard", "line": "Gut."}],'
                ' "pair": {"a": "Gudrun", "b": "Halvard", "pose": "%s"}, "activities": {}}' % PAIR_KEY)
res = npc_scenes.run_scene_for(LOC_ID, "taproom", [A, B], llm=SCENE)
# The scene INVITES; the interact package's hook (imported in (e)) makes the
# temporary invitee accept synchronously inside create_invite, so the
# monkeypatched start records the pair and no invitation stays open.
check("reported", res.get("pair") if res else None, True)
check("no open invitation is left", interaction_engine.pending_invites_for(B), [])
interaction_engine.start_interaction = _real_start
interaction_engine.partner_poses = _real_partner_poses
set_npc_config(conversation_mode="turns")


# ── (k) recent dialogue follows subjective perception boundaries ───────────
print("(k) recent action dialogue: privacy, order and walking conversations")
from app.core.perception import record_utterance  # noqa: E402
force_set_status(A, room="taproom")
force_set_status(B, room="taproom")
save_character_current_location(FULL, LOC_ID)
force_set_status(FULL, room="taproom")
record_utterance(speaker=B, content="history-visible", location_id=LOC_ID,
                 room_id="taproom", addressees=[A], source="npc_action")
record_utterance(speaker=B, content="history-secret", location_id=LOC_ID,
                 room_id="taproom", volume="whisper", addressees=[FULL])
record_utterance(speaker=AVATAR, content="history-other-room", location_id=LOC_ID,
                 room_id="kitchen", volume="shout")
check("room dialogue excludes private and foreign-room content",
      [r["line"] for r in npc_actions.prompt_vars(A)["recent"]
       if r["line"].startswith("history-")], ["history-visible"])
for index in range(8):
    record_utterance(speaker=B, content=f"history-{index}", location_id=LOC_ID,
                     room_id="taproom", source="npc_action")
record_utterance(speaker=B, content="history-movement", location_id=LOC_ID,
                 room_id="taproom", source="movement")
check("last six spoken lines remain chronological and exclude movement",
      [r["line"] for r in npc_actions.prompt_vars(A)["recent"]],
      [f"history-{index}" for index in range(2, 8)])
set_character_pos(E, 1000.0, 1000.0)
set_character_pos(F, 1010.0, 1000.0)
record_utterance(speaker=F, content="walking-heard", location_id="", room_id="")
set_character_pos(F, 1300.0, 1000.0)
for index in range(30):
    record_utterance(speaker=F, content=f"walking-remote-{index}",
                     location_id="", room_id="")
check("heard outdoor speech survives the speaker walking away",
      "walking-heard" in [r["line"] for r in npc_actions._recent_conversation(E)], True)
record_utterance(speaker=F, content="walking-unheard", location_id="", room_id="")
set_character_pos(F, 1010.0, 1000.0)
check("approaching later does not expose previously unheard speech",
      "walking-unheard" in [r["line"] for r in npc_actions._recent_conversation(E)], False)

# ── (l) quest lines reach npc_scenes participants ──────────────────────────
print("(l) npc_scenes: quest giver gets quest line, non-giver gets none")
from app.core import quest_engine, quest_prompt, quest_types  # noqa: E402
from app.core.prompt_templates import render_task  # noqa: E402
from app.models import quests  # noqa: E402

quest_types.register()
qtpl = quests.create_template(
    title="Cellar errand",
    summary="{giver} needs the cellar key.",
    giver_role="giver",
    roles=[
        {"key": "giver", "kind": "character", "description": "Innkeeper"},
        {"key": "place", "kind": "location", "description": "Destination"},
    ],
    steps=[
        {"id": "s1", "text": "Bring the key to {place}.",
         "condition": {"type": "at_place", "params": {"place": "place"}}},
    ],
    state="ready",
)
qrun = quest_engine.start_run(
    qtpl["id"],
    {"giver": {"name": A}, "place": {"location_id": MILL_ID}},
)
want_quest = "- You want an adventurer to: Gudrun needs the cellar key. \u2014 next: Bring the key to Mill."
scene_vars = npc_scenes.prompt_vars(LOC_ID, "taproom", [A, B])
by_name = {p["name"]: p for p in scene_vars["participants"]}
check("giver participant carries block_for line", by_name[A].get("quest"), want_quest)
check("non-giver participant carries empty quest", by_name[B].get("quest"), "")
_, scene_user = render_task(npc_scenes.TASK, **scene_vars)
want_rendered = (
    "  Quest (private knowledge, never recite it; it may steer the talk): "
    + want_quest
)
check("rendered user prompt contains giver quest line", want_rendered in scene_user, True)
check("Quest (private appears once (none for non-giver)",
      scene_user.count("Quest (private"), 1)
quest_engine.cancel_run(qrun["id"])
_, scene_user_empty = render_task(
    npc_scenes.TASK, **npc_scenes.prompt_vars(LOC_ID, "taproom", [A, B])
)
check("without quest, no Quest (private line renders",
      "Quest (private" in scene_user_empty, False)
_orig_block_for = quest_prompt.block_for
quest_prompt.block_for = lambda _n: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    err_vars = npc_scenes.prompt_vars(LOC_ID, "taproom", [A, B])
    check("block_for failure falls back to empty string",
          [p["quest"] for p in err_vars["participants"]], ["", ""])
finally:
    quest_prompt.block_for = _orig_block_for

# ── result ──────────────────────────────────────────────────────────────────
print()
print(f"{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for f in FAILURES:
        print("  FAIL", f)
    sys.exit(1)
print("OK")
