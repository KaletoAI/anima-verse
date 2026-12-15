#!/usr/bin/env python3
"""Smoke: an NPC's answer to a pair invitation (``InteractWith`` called back).

Usage:  ./.venv/bin/python scripts/smoke_interact_answer.py

Background — the bug this pins down: when an NPC accepted by calling the verb
back and ``interaction_engine.resolve_invite`` returned
``{"status": "started", "interaction": {...}}``, the reply read
``interaction["duration_s"]``. The dict ``start_interaction`` stores carries
``clip_duration_s`` and ``loop`` — no ``duration_s`` — so a KeyError fell into
the generic handler and the NPC was told "Error in InteractWith: 'duration_s'"
although the pair had already started.

Everything the verb reaches is stubbed at module level (character list, pose
catalog, the interaction engine's invite functions), so no LLM, no world data.
Storage is a throwaway dir initialised before any app import.

EXPECTATIONS, DERIVED BY HAND
(Kira answers Halvard's open "shaking hands" invitation i1.)
1  started, loop False, clip_duration_s 2.533 -> "%.0f" of 2.533 is "3":
   reply contains "for about 3 seconds", not "Error".
2  started, loop True -> the clip repeats until someone stops it:
   reply contains "until one of them stops", not "Error".
3  answer "no" -> resolve_invite called with ("i1", False); reply is the
   refusal sentence "Kira turns Halvard down — no shaking hands. ...",
   so it contains "turns" and "down".
4  the open invitation asks for "hugging", Kira answers with "shaking hands"
   -> no resolve, no new invitation; the refusal names the question:
   'Halvard asked Kira for "hugging" and is waiting for the answer.'
5  the same with answer "no" -> resolve_invite("i1", False) — a no answers
   the open question — reply "Kira turns Halvard down — no hugging. ...".
6  provider tool_decision.open_questions(Kira, [InteractWith]) with the open
   "hugging" invitation — one CONTRIBUTOR among several since b4e377104 (the
   party package adds its trip questions; ``get_providers`` lists it, the
   single-provider slot ``get_provider`` stays empty) -> exactly one line:
   'Halvard invited Kira to "hugging". Yes: InteractWith {"partner":
   "Halvard", "action": "hugging"} — exactly this action, even if the reply
   describes it in other words. No: InteractWith {"partner": "Halvard",
   "action": "hugging", "answer": "no"}.' — and [] without the verb.
7  streaming.tool_state_note(Kira, {InteractWith}) carries "OPEN QUESTIONS
   to Kira" and that line as "- " bullet (no flag states in this world).
8  the invitee's respond hint is prose: "Halvard suggests Hug to you. Decide
   in character whether you want to, and make your answer clear." — no verb
   name, no "action=".
FURNITURE (Halvard's open run r1 "Cuddle" on the Bed, addressed to Kira):
9  InteractWith {"partner": "halvard", "answer": "yes"} (no action, no id)
   -> prop_action_engine.respond("Kira", "r1", True); reply
   "Cuddle: approaching (answer recorded)." — no "r1" in it. Without a
   furniture run from that partner the call takes the pair path unchanged,
   which needs an action: no resolve, the refusal 'Error: pass {"partner": ...'.
10 open_questions lists it first, by partner name, no id:
   'Halvard invited Kira to "Cuddle" on Bed. Yes: InteractWith {"partner":
   "Halvard", "answer": "yes"}. No: InteractWith {"partner": "Halvard",
   "answer": "no"}.'
11 the invitee's respond hint for a furniture invitation is prose:
   "Halvard invites you to Cuddle on Bed. Decide in character whether you
   want to, and make your answer clear." — no id, no verb.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="smoke_interact_answer_"))
from app.core import paths  # noqa: E402
paths.init(str(_TMP))

import app.models.character as C  # noqa: E402
import app.core.pose_catalog as PC  # noqa: E402
from app.core import interaction_engine as IE  # noqa: E402
from app.plugins.context import PluginContext  # noqa: E402
from plugins.interact.skill import InteractSkill  # noqa: E402

ACTOR, PARTNER, KEY = "Kira", "Halvard", "shaking hands"

C.list_available_characters = lambda *a, **k: [ACTOR, PARTNER]
PC.resolve_to_catalog = lambda *a, **k: (KEY, "exact")
IE.partner_poses = lambda *a, **k: [(KEY, "handshake")]
INVITE = {"invite_id": "i1", "inviter": PARTNER, "invitee": ACTOR, "pose_key": KEY}
CREATED = []


def _find(inviter, invitee, pose_key=""):
    return dict(INVITE) if not pose_key or pose_key == INVITE["pose_key"] else None


IE.find_pending_invite = _find
IE.create_invite = lambda *a, **k: CREATED.append(a) or "i2"
IE.check_can_pair = lambda *a, **k: ""
IE.pending_invites_for = lambda name: [dict(INVITE)] if name == ACTOR else []

RESOLVE_CALLS = []
RESOLVE_RESULT = {}


def _resolve(invite_id, accept, *a, **k):
    RESOLVE_CALLS.append((invite_id, accept))
    return RESOLVE_RESULT


IE.resolve_invite = _resolve

SKILL = InteractSkill({}, PluginContext("interact"))

FAILS = []


def check(name, got, want):
    ok = got == want
    print(f"  [{'OK  ' if ok else 'FAIL'}] {name}" + ("" if ok else f" — got {got!r}, want {want!r}"))
    if not ok:
        FAILS.append(name)


def answer(**extra):
    RESOLVE_CALLS.clear()
    return SKILL.execute(json.dumps({
        "agent_name": ACTOR, "partner": PARTNER, "action": KEY, **extra}))


print("1 started, one-shot clip")
RESOLVE_RESULT = {"status": "started",
                  "interaction": {"clip_duration_s": 2.533, "loop": False}}
r = answer()
print(f"     reply: {r}")
check("resolve_invite(i1, True)", RESOLVE_CALLS, [("i1", True)])
check("contains 'for about 3 seconds'", "for about 3 seconds" in r, True)
check("no 'Error'", "Error" in r, False)

print("2 started, looping clip")
RESOLVE_RESULT = {"status": "started",
                  "interaction": {"clip_duration_s": 2.533, "loop": True}}
r = answer()
print(f"     reply: {r}")
check("contains 'until one of them stops'", "until one of them stops" in r, True)
check("no 'Error'", "Error" in r, False)

print("3 refusal")
RESOLVE_RESULT = {}
r = answer(answer="no")
print(f"     reply: {r}")
check("resolve_invite(i1, False)", RESOLVE_CALLS, [("i1", False)])
check("contains 'turns' and 'down'", ("turns" in r, "down" in r), (True, True))

print("4 answered with a different action")
INVITE["pose_key"] = "hugging"
r = answer()
print(f"     reply: {r}")
check("no resolve", RESOLVE_CALLS, [])
check("no new invitation", CREATED, [])
check("names the open question",
      'Halvard asked Kira for "hugging" and is waiting for the answer.' in r, True)

print("5 a no with a different action answers the open question")
r = answer(answer="no")
print(f"     reply: {r}")
check("resolve_invite(i1, False)", RESOLVE_CALLS, [("i1", False)])
check("refuses hugging", "Kira turns Halvard down — no hugging." in r, True)

print("6 open questions provider")
import plugins.interact.register as REG  # noqa: E402
from app.core.hooks import get_providers  # noqa: E402
LINE = ('Halvard invited Kira to "hugging". Yes: InteractWith {"partner": "Halvard", '
        '"action": "hugging"} — exactly this action, even if the reply describes it in '
        'other words. No: InteractWith {"partner": "Halvard", "action": "hugging", "answer": "no"}.')
check("provider registered (a contributor)", REG.open_questions in get_providers("tool_decision.open_questions"), True)
check("one exact line", REG.open_questions(ACTOR, ["InteractWith", "TalkTo"]), [LINE])
check("nothing without the verb", REG.open_questions(ACTOR, ["TalkTo"]), [])

print("7 the tool decision carries it")
from app.core.streaming import tool_state_note  # noqa: E402
note = tool_state_note(ACTOR, {"InteractWith": None}, indent="  ")
check("header", "  OPEN QUESTIONS to Kira — someone is waiting for the answer." in note, True)
check("bullet", f"  - {LINE}\n" in note, True)

print("8 the roleplay hint is prose")
import app.models.account as ACC  # noqa: E402
import app.core.agent_loop as AL  # noqa: E402
BUMPS = []
ACC.is_player_controlled = lambda name: False
C.is_temporary_npc = lambda name: False
PC.pose_label = lambda key, lang="en": "Hug"
REG._decide_invite = lambda *a, **k: False
AL.get_agent_loop = lambda: type("Loop", (), {"bump_respond": lambda self, *a, **k: BUMPS.append(k)})()
REG._on_invited(invite_id="i1", inviter=PARTNER, invitee=ACTOR, pose_key="hugging")
hint = BUMPS[0]["hint"] if BUMPS else ""
check("prose hint", hint, "Halvard suggests Hug to you. Decide in character "
      "whether you want to, and make your answer clear.")

print("9 a furniture invitation is answered by naming who asked")
import app.core.prop_action_engine as PAE  # noqa: E402
import app.core.prop_action_store as PAS  # noqa: E402
import app.core.prop_actions as PA  # noqa: E402
import plugins.interact.skill as SK  # noqa: E402
TARGET = {"location_id": "l", "room_id": "r", "placement_id": "b", "variant_uid": "v"}
RUN = {"execution_id": "r1", "actor": PARTNER, "members": [ACTOR], "label": "Cuddle", "target": TARGET,
       "status": "awaiting_consent", "can_respond": True, "definition": {"name": "Cuddle"}}
RESPONDS = []
PAE.state_for = lambda name: dict(incoming=[dict(RUN)] if name == ACTOR else [], outgoing=[],
                                  current=[], recent_results=[])
PAS.get = lambda ref, **k: dict(RUN) if ref == "r1" else None
PAE.respond = lambda actor, ref, accept: RESPONDS.append((actor, ref, accept)) or {"status": "approaching",
                                                                                   "reason": ""}
SK._record_answer = lambda *a, **k: None
PA.piece_label = lambda target, lang="en": "Bed" if target == TARGET else ""
r = SKILL.execute(json.dumps({"agent_name": ACTOR, "partner": "halvard", "answer": "yes"}))
print(f"     reply: {r}")
check("respond(Kira, r1, True)", RESPONDS, [(ACTOR, "r1", True)])
check("reply in names", r, "Cuddle: approaching (answer recorded).")
RESPONDS.clear()
r = SKILL.execute(json.dumps({"agent_name": ACTOR, "partner": PARTNER, "action": KEY}))
check("known free pair key stays on pair path", (RESPONDS, 'asked Kira for "hugging"' in r), ([], True))
saved_state = PAE.state_for
PAE.state_for = lambda name: dict(incoming=[], outgoing=[], current=[], recent_results=[])
RESOLVE_CALLS.clear()
r = SKILL.execute(json.dumps({"agent_name": ACTOR, "partner": PARTNER, "answer": "no"}))
check("no furniture run: the pair path", (RESOLVE_CALLS, str(r).startswith('Error: pass {"partner"')), ([], True))
PAE.state_for = saved_state

print("10 open questions name the furniture invitation")
FLINE = ('Halvard invited Kira to "Cuddle" on Bed. Yes: InteractWith {"partner": "Halvard", '
         '"answer": "yes"}. No: InteractWith {"partner": "Halvard", "answer": "no"}.')
check("furniture line first", REG.open_questions(ACTOR, ["InteractWith"])[:1], [FLINE])

print("11 the furniture roleplay hint is prose")
BUMPS.clear()
REG.decision.is_active = lambda point: False
REG._on_prop_invited(execution_id="r1", inviter=PARTNER, invitee=ACTOR)
hint = BUMPS[0]["hint"] if BUMPS else ""
check("prose hint", hint, "Halvard invites you to Cuddle on Bed. Decide in character "
      "whether you want to, and make your answer clear.")

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} — {', '.join(FAILS)}")
    sys.exit(1)
print("OK")
