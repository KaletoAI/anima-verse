#!/usr/bin/env python3
"""Smoke run for ITEM ACTION FEEDBACK — pickup toast, gift addressee, and
narrator/effect feedback on item consumption.

Runs against a THROWAWAY storage directory — never touches a real world, never
needs the server.

Hand-derived expectations — statements about the contract, not recordings of
current output:

  [1] consumption_line (app.core.consume_feedback.consumption_line):
      The storyteller line names the acting character and the localized item
      name, and NEVER leaks internal stat numbers. An applied condition is
      appended with underscores replaced by spaces; when condition_id is None
      or empty, nothing is appended.
        - item={"name": "Moon potion", "name_de": "Mondtrank"}, actor="Alpha":
          * condition=None, lang="en" -> "Alpha consumes Moon potion."
          * condition=None, lang="de" -> "Alpha nimmt Mondtrank zu sich."
          * condition="night_vision", lang="en"
              -> "Alpha consumes Moon potion. Effect: night vision."
          * condition="night_vision", lang="de"
              -> "Alpha nimmt Mondtrank zu sich. Wirkung: night vision."

  [2] effect_summary (app.core.consume_feedback.effect_summary):
      The player toast starts with "{item} used." (de: "{item} benutzt."),
      followed by non-zero stat deltas (delta = new - old, "+N" for positive,
      "-N" for negative, 0 skipped), followed by "Effect: {condition}."
      (de: "Wirkung: {condition}.") when condition_applied is set.
        - changes={"stamina": {"old": 40, "new": 50},
                   "stress":  {"old": 25, "new": 20},
                   "calm":    {"old": 10, "new": 10}},
          condition_applied="well_fed":
          * lang="en", item="Moon potion"
              -> "Moon potion used. stamina +10, stress -5. Effect: well fed."
          * lang="de", item="Mondtrank"
              -> "Mondtrank benutzt. stamina +10, stress -5. Wirkung: well fed."
        - changes={}, condition_applied=None:
          * lang="en", item="Moon potion" -> "Moon potion used."
          * lang="de", item="Mondtrank"   -> "Mondtrank benutzt."

  [3] perception.announce_action FORWARDS addressees:
      record_utterance writes the storyteller line; when react=True,
      dispatch_room_reactions receives addressees=list(addressees or []):
        - default (addressees omitted) -> addressees == []
        - addressees=["Beta"] -> addressees == ["Beta"] (a fresh copy)
        - react=False, addressees=["Beta"] -> record_utterance runs once,
          dispatch_room_reactions is NOT called (0 calls).

  [4] ConsumeItemSkill (plugins/consume_item/skill.py):
      After a successful consume_item, the skill calls
      announce_action(character_name, consumption_line(...),
                      source="inventory", react=False)
      in the character's language while returning its tool string unchanged.
      A failure inside announce_action is caught and never fails the skill.

  [5] Play route handlers (/play/give, /play/pickup, /play/use-item):
      - _play_give_sync passes addressees=[target] to announce_action so the
        recipient gets an obligatory reaction.
      - _play_pickup_sync includes localized "message": "{item} picked up."
        (de: "{item} aufgenommen.").
      - _play_use_item_sync raises HTTPException(400) with localized
        "Could not use this item." when consume_item returns success=False,
        and on success calls announce_action(..., source="inventory",
        react=False) and returns {"ok": True, "result": res, "message": ...}.

Usage:  ./.venv/bin/python -m scripts.smoke_item_feedback
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="item-feedback-smoke-"))
CLIPS = Path(tempfile.mkdtemp(prefix="item-feedback-smoke-clips-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["ANIMATION_CLIPS_DIR"] = str(CLIPS)


def _cleanup() -> None:
    shutil.rmtree(STORAGE, ignore_errors=True)
    shutil.rmtree(CLIPS, ignore_errors=True)


atexit.register(_cleanup)

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from fastapi import HTTPException  # noqa: E402

import app.core.agent_loop as agent_loop_mod  # noqa: E402
import app.core.perception as perception_mod  # noqa: E402
import app.models.account as account_mod  # noqa: E402
import app.models.character as character_mod  # noqa: E402
import app.models.inventory as inventory_mod  # noqa: E402
from app.core.consume_feedback import (  # noqa: E402
    consumption_line,
    effect_summary,
)
from app.models.inventory import (  # noqa: E402
    add_item,
    add_item_to_room,
    add_to_inventory,
)
from app.models.world import add_location, add_room  # noqa: E402
from app.plugins.context import PluginContext  # noqa: E402
from app.routes import play as play_routes  # noqa: E402
from plugins.consume_item.skill import ConsumeItemSkill  # noqa: E402

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class _Patch:
    """Restore monkeypatched attributes on exit."""

    def __init__(self, *triples):
        self._triples = triples
        self._saved = []

    def __enter__(self):
        self._saved = [(obj, attr, getattr(obj, attr))
                       for obj, attr, _ in self._triples]
        for obj, attr, val in self._triples:
            setattr(obj, attr, val)
        return self

    def __exit__(self, *exc):
        for obj, attr, old in reversed(self._saved):
            setattr(obj, attr, old)
        return False


POTION = {"id": "item_moon_potion", "name": "Moon potion", "name_de": "Mondtrank"}


print("\n[1] consumption_line — without/with condition, en and de")
check("en without condition",
      consumption_line("Alpha", POTION, None, "en"),
      "Alpha consumes Moon potion.")
check("de without condition",
      consumption_line("Alpha", POTION, None, "de"),
      "Alpha nimmt Mondtrank zu sich.")
check("empty condition_id treated like None",
      consumption_line("Alpha", POTION, "", "de"),
      "Alpha nimmt Mondtrank zu sich.")
check("en with condition",
      consumption_line("Alpha", POTION, "night_vision", "en"),
      "Alpha consumes Moon potion. Effect: night vision.")
check("de with condition",
      consumption_line("Alpha", POTION, "night_vision", "de"),
      "Alpha nimmt Mondtrank zu sich. Wirkung: night vision.")


print("\n[2] effect_summary — stat deltas (+10, -5, 0 skipped) and condition")
SAMPLE_RESULT = {
    "success": True,
    "changes": {
        "stamina": {"old": 40, "new": 50},
        "stress": {"old": 25, "new": 20},
        "calm": {"old": 10, "new": 10},
    },
    "condition_applied": "well_fed",
}
check("en with stats and condition",
      effect_summary(SAMPLE_RESULT, "Moon potion", "en"),
      "Moon potion used. stamina +10, stress -5. Effect: well fed.")
check("de with stats and condition",
      effect_summary(SAMPLE_RESULT, "Mondtrank", "de"),
      "Mondtrank benutzt. stamina +10, stress -5. Wirkung: well fed.")
check("en without stats or condition",
      effect_summary({"success": True, "changes": {}, "condition_applied": None},
                     "Moon potion", "en"),
      "Moon potion used.")
check("de without stats or condition",
      effect_summary({"success": True, "changes": {}, "condition_applied": None},
                     "Mondtrank", "de"),
      "Mondtrank benutzt.")
check("de stats only, no condition",
      effect_summary({"success": True,
                      "changes": {"stamina": {"old": 5, "new": 15}},
                      "condition_applied": None},
                     "Mondtrank", "de"),
      "Mondtrank benutzt. stamina +10.")


print("\n[3] announce_action forwards addressees to dispatch_room_reactions")
recorded_utterances = []
dispatched_reactions = []


class _FakeLoop:
    def dispatch_room_reactions(self, **kwargs):
        dispatched_reactions.append(kwargs)
        return {"obligatory": list(kwargs.get("addressees") or []), "chime": []}


fake_loop = _FakeLoop()

with _Patch(
    (perception_mod, "record_utterance",
     lambda **kw: recorded_utterances.append(kw) or 1),
    (agent_loop_mod, "get_agent_loop", lambda: fake_loop),
    (character_mod, "get_character_current_location", lambda name: "loc_inn"),
    (character_mod, "get_character_current_room", lambda name: "taproom"),
    (account_mod, "is_player_controlled", lambda name: name == "Alpha"),
):
    perception_mod.announce_action("Alpha", "Alpha waves.", source="test")
    check("default addressees is []",
          dispatched_reactions[-1]["addressees"], [])
    check("speaker is acting character",
          dispatched_reactions[-1]["speaker"], "Alpha")
    check("is_avatar reflects player control",
          dispatched_reactions[-1]["is_avatar"], True)
    check("utterance speaker is STORYTELLER_SPEAKER",
          recorded_utterances[-1]["speaker"],
          perception_mod.STORYTELLER_SPEAKER)

    caller_list = ["Beta"]
    perception_mod.announce_action(
        "Alpha", "Alpha hands Moon potion to Beta.",
        source="inventory", addressees=caller_list)
    caller_list.append("MutatedLater")
    check("explicit addressees forwarded as copied list",
          dispatched_reactions[-1]["addressees"], ["Beta"])

    before_count = len(dispatched_reactions)
    perception_mod.announce_action(
        "Alpha", "Alpha consumes Moon potion.",
        source="inventory", react=False, addressees=["Beta"])
    check("react=False skips dispatch_room_reactions",
          len(dispatched_reactions), before_count)
    check("react=False still writes storyteller utterance",
          len(recorded_utterances), 3)


print("\n[4] ConsumeItemSkill calls announce_action with react=False")
announced_calls = []
skill = ConsumeItemSkill({"enabled": True}, PluginContext("consume_item"))

with _Patch(
    (inventory_mod, "resolve_item_id", lambda token: "item_moon_potion"),
    (inventory_mod, "get_item", lambda iid: dict(POTION)),
    (inventory_mod, "has_item", lambda who, iid: True),
    (inventory_mod, "consume_item",
     lambda who, iid: {
         "success": True,
         "changes": {"stamina": {"old": 20, "new": 30}},
         "condition_applied": "night_vision",
     }),
    (character_mod, "get_character_language", lambda who: "de"),
    (perception_mod, "announce_action",
     lambda character_name, text, **kw: announced_calls.append(
         (character_name, text, kw))),
):
    tool_out = skill.execute(json.dumps({
        "agent_name": "Alpha",
        "input": json.dumps({"item_id": "item_moon_potion"}),
    }))

check("skill return text stays unchanged",
      tool_out,
      "'Moon potion' consumed. Effect: stamina +10. Condition active: night_vision.")
check("announce_action called once", len(announced_calls), 1)
check("announce_action actor", announced_calls[0][0], "Alpha")
check("announce_action text is localized consumption_line without stat numbers",
      announced_calls[0][1],
      "Alpha nimmt Mondtrank zu sich. Wirkung: night vision.")
check("announce_action source='inventory'",
      announced_calls[0][2].get("source"), "inventory")
check("announce_action react=False",
      announced_calls[0][2].get("react"), False)

with _Patch(
    (inventory_mod, "resolve_item_id", lambda token: "item_moon_potion"),
    (inventory_mod, "get_item", lambda iid: dict(POTION)),
    (inventory_mod, "has_item", lambda who, iid: True),
    (inventory_mod, "consume_item",
     lambda who, iid: {"success": True, "changes": {}, "condition_applied": None}),
    (character_mod, "get_character_language", lambda who: "en"),
    (perception_mod, "announce_action",
     lambda *a, **k: (_ for _ in ()).throw(RuntimeError("narration boom"))),
):
    resilient_out = skill.execute(json.dumps({
        "agent_name": "Alpha",
        "input": "Moon potion",
    }))
check("announce_action error never fails the skill",
      resilient_out, "'Moon potion' consumed.")


print("\n[5] play routes — /play/give, /play/pickup, /play/use-item")


def ensure_character(*names):
    from app.core.db import transaction
    from app.core.timeutils import utc_now_iso
    now = utc_now_iso()
    with transaction() as conn:
        for name in names:
            conn.execute(
                "INSERT OR IGNORE INTO characters (name, created_at, updated_at) "
                "VALUES (?, ?, ?)", (name, now, now))


ensure_character("Alpha", "Beta")
LOC = add_location(name="Tavern", description="a quiet hall")["id"]
ROOM = (add_room(LOC, "Main", "main room", sync_world=True) or {}).get("id") or "main"

BREAD_ID = add_item(
    name="Herb bread",
    extra_fields={"name_de": "Kräuterbrot"},
    description="warm bread",
    consumable=True,
    stackable=True,
    max_stack=10,
    effects={"stamina": 10, "stress": -5},
)["id"]
GIFT_ID = add_item(
    name="Silver ring",
    extra_fields={"name_de": "Silberring"},
    description="a simple ring",
    transferable=True,
)["id"]

add_item_to_room(LOC, ROOM, BREAD_ID, quantity=1)
add_to_inventory("Alpha", GIFT_ID, quantity=1)

route_announcements = []
current_lang = "de"

with _Patch(
    (play_routes, "_require_avatar", lambda: "Alpha"),
    (play_routes, "_require_present_target", lambda avatar, raw: str(raw)),
    (character_mod, "get_character_current_location", lambda name: LOC),
    (character_mod, "get_character_current_room", lambda name: ROOM),
    (character_mod, "get_character_language", lambda name, **kw: current_lang),
    (perception_mod, "announce_action",
     lambda character_name, text, **kw: route_announcements.append(
         (character_name, text, kw))),
):
    # 5a: /play/pickup returns localized message
    pickup_res = play_routes._play_pickup_sync(
        {"username": "demo"}, {"item_id": BREAD_ID, "quantity": 1})
    check("pickup ok", pickup_res.get("ok"), True)
    check("pickup message localized (de)",
          pickup_res.get("message"), "Kräuterbrot aufgenommen.")

    # 5b: /play/give forwards target as addressee
    route_announcements.clear()
    give_res = play_routes._play_give_sync(
        {"username": "demo"}, {"item_id": GIFT_ID, "target": "Beta"})
    check("give ok", give_res.get("ok"), True)
    check("give called announce_action once", len(route_announcements), 1)
    check("give forwards addressees=['Beta']",
          route_announcements[0][2].get("addressees"), ["Beta"])

    # 5c: /play/use-item succeeds, narrates with react=False, returns effect toast
    route_announcements.clear()
    with _Patch(
        (inventory_mod, "consume_item",
         lambda who, iid: {
             "success": True,
             "changes": {
                 "stamina": {"old": 40, "new": 50},
                 "stress": {"old": 25, "new": 20},
             },
             "condition_applied": "well_fed",
         }),
    ):
        use_res = play_routes._play_use_item_sync(
            {"username": "demo"}, {"item_id": BREAD_ID})
    check("use-item ok", use_res.get("ok"), True)
    check("use-item message carries localized effects",
          use_res.get("message"),
          "Kräuterbrot benutzt. stamina +10, stress -5. Wirkung: well fed.")
    check("use-item called announce_action with react=False",
          (len(route_announcements),
           route_announcements[0][1],
           route_announcements[0][2].get("source"),
           route_announcements[0][2].get("react")),
          (1, "Alpha nimmt Kräuterbrot zu sich. Wirkung: well fed.",
           "inventory", False))

    # 5d: /play/use-item failure -> HTTPException 400 with localized detail
    route_announcements.clear()
    err_status = None
    err_detail = None
    with _Patch(
        (inventory_mod, "consume_item",
         lambda who, iid: {"success": False, "changes": {}, "condition_applied": None}),
    ):
        try:
            play_routes._play_use_item_sync(
                {"username": "demo"}, {"item_id": BREAD_ID})
        except HTTPException as exc:
            err_status = exc.status_code
            err_detail = exc.detail
    check("failed use-item raises 400", err_status, 400)
    check("failed use-item detail localized (de)",
          err_detail, "Dieses Item ließ sich nicht benutzen.")
    check("failed use-item does not narrate", len(route_announcements), 0)


print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
if FAILURES:
    for f in FAILURES:
        print(f"  FAILED: {f}")
    sys.exit(1)
print("OK")
