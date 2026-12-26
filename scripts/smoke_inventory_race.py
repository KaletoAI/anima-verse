#!/usr/bin/env python3
"""Smoke: two writers of one inventory or one character config never lose each other's change.

Usage:  ./.venv/bin/python scripts/smoke_inventory_race.py

Throwaway storage only: STORAGE_DIR / INSTANCE_DIR point at a temp directory and
``paths.init(<tmpdir>)`` runs before any world-DB module is imported. No server, no
LLM, no real world.

THE INTERLEAVING. A read-modify-write loses a change when a second writer reads
between the first one's read and its write. That window is well under a
millisecond, so every transaction of the module under test is delayed by 1 ms: two
writers without a common lock have then BOTH read before either writes. With the
lock the delay lies inside it and changes nothing but the run time.

THE WORLD, by hand: location "inn" with the room "hall"; the characters Wren, Mira
and Osric. "Coin" and "Token" are stackable (max_stack 1000), "Pebble" fills slots.

Hand-derived expectations:

  [a] Wren holds 1 coin, two threads remove 1 coin each; 300 rounds. One unit can
      leave once per round -> 300 x True, 300 x False, 0 coins left. Each True is
      one inventory.changed with delta -1 -> the deltas sum to -300.
  [b] 300 different outfit pieces (they take no slot) added by 8 threads -> 300 x
      True and 300 rows. 300 adds of 1 token by 8 threads -> one row of 300.
  [c] Wren holds 1 coin and hands it to Mira and to Osric at once; 100 rounds ->
      100 x True, 100 x False; Mira + Osric hold 100, Wren 0.
      Then 50 x Wren -> Mira against 50 x Mira -> Wren (20 coins each at the
      start): both threads end (no deadlock), and the sum stays 40.
  [d] A refused hand-over leaves both sides as they were: Osric's 20 slots are
      full (20 pebbles), so Wren keeps 3 coins with their stamp, source and
      notes. A LOCKED coin of Wren is not handed over: False, Mira still has 0.
      It is not laid down either: refused, the room stays empty.
  [e] Wren holds 1 coin and puts it down twice at once; 50 rounds -> 50 successes,
      50 refusals, 50 coins in the room, 0 with Wren. A room that does not exist:
      refused, Wren keeps the coin.
  [f] The inventory cannot be read (the SELECT raises): add, remove and update
      answer False, and every one of the 2 stored rows is still there.
  [g] A config write (field "note") and a home write of one character at once; 300
      rounds, round i writes the value i to both -> 300 times both are stored.
      The same with a config write and a write of the known places.
  [h] A config that already exists is not replaced by the defaults of a first read
      (``only_if_empty``). A config save that stored nothing is an error 500, on
      the config route, the known-places route and a template switch (there also
      when the profile was not stored).
  [i] Wren holds one single-use spell and casts it twice at once; 100 rounds ->
      100 effects, 100 casts succeed, 100 fail, 0 spells left. A cast whose
      effect raises -> fails, the spell is still there.
  [j] The receiver's side raises: the exception comes through, Wren keeps 3 coins.
  [k] A swap moves Wren's one coin to Mira while Wren uses one up; 100 rounds ->
      each coin went exactly one way: moved + used = 100.
  [l] A quest takes 2 of Wren's 3 coins for Osric, whose 20 slots are full -> the
      effect fails and Wren keeps 3. For Mira -> Wren 1, Mira 2.
  [m] What does not fit is never destroyed. "Ore" stacks to 10, "Ring" does not
      stack.
      Wren 5 ore, Mira 9, move 5 -> 10 - 9 = 1 fits: "partial", Wren 4, Mira 10.
      Move again: 0 fit -> "not_received", still 4 and 10. A gift then is refused
      and names Mira. A locked entry of 2 onto a stack of 3 -> 5, locked.
      Both hold a ring -> "not_received", both still do. 0 units -> "not_taken".
      Quest, 4 ore for Mira who holds 8 -> 2 go, Wren keeps 2, both notices say 2.
      A swap of 4 ore onto 9 -> the id counts as moved and as kept, 3 stay; a ring
      Mira holds already is kept, and still in use (equipped) at Wren.
      Pick-up: 5 ore lie in the hall, Wren holds 8, takes 5 -> 2 picked up, 3 left
      lying, Wren 10. Again -> refused, 3 still lie there. A second ring -> refused.
  [n] Wren casts a spell that brings Mira an item. As a gift: onto a full stack of
      10 ore, or beside a ring she holds -> the cast fails, the hint names her, the
      spell is back, her 10 and her ring (with its notes) are untouched; onto 9 ore
      -> 10, the spell is used. By force: the effect runs once with Wren as its
      giver, nothing is stored or taken: 10 ore stay 10, her ring stays, and with
      nothing held she holds nothing afterwards.
"""
import logging
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="inventory-race-")
os.environ["STORAGE_DIR"] = os.environ["INSTANCE_DIR"] = TMP
os.environ["ANIMATION_CLIPS_DIR"] = str(Path(TMP) / "clips")

from app.core import paths  # noqa: E402
from app.core import memory_situational  # noqa: E402
# A gift writes a memory, whose embedding loads the ONNX model in a daemon thread: the process ended meanwhile and
# aborted (exit 134) after its last line. Nothing here reads an embedding.
memory_situational.schedule_embedding = lambda *a, **k: None

logging.disable(logging.INFO)      # one line per move, thousands of moves

paths.init(TMP)
import app  # noqa: E402

assert Path(app.__file__).resolve().is_relative_to(ROOT), app.__file__

from app.core import db, hooks  # noqa: E402

db.init_schema()
from fastapi import HTTPException  # noqa: E402
from app.models import character, inventory, world  # noqa: E402
from app.routes import characters as routes  # noqa: E402

FAILURES = []


def check(label, actual, expected):
    ok = actual == expected
    print(f"  {'PASS' if ok else 'FAIL'} {label}: {actual!r}" + ("" if ok else f" -- expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


real_transaction = db.transaction


@contextmanager
def slow_transaction():
    time.sleep(0.001)
    with real_transaction() as conn:
        yield conn


def together(pool, *calls):
    """Run the calls at the same moment, each on its own thread; their results."""
    gate = Barrier(len(calls))

    def run(call):
        gate.wait(10)
        return call()
    return [f.result(60) for f in [pool.submit(run, c) for c in calls]]


def rows(name):
    return {r[0]: r[1] for r in db.get_connection().execute(
        "SELECT item_id, quantity FROM inventory_items WHERE character_name=?", (name,))}


def put(name, item_id, quantity, meta="{}", stamp="2026-01-01T00:00:00+00:00"):
    """Lay a stock down past every guard."""
    with real_transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO inventory_items (character_name, item_id, quantity, acquired_at, meta) "
                     "VALUES (?, ?, ?, ?, ?)", (name, item_id, quantity, stamp, meta))


def empty(*names):
    with real_transaction() as conn:
        for name in names:
            conn.execute("DELETE FROM inventory_items WHERE character_name=?", (name,))


def in_hall(item_id):
    return sum(int(e.get("quantity", 1)) for e in inventory.get_room_items("inn", "hall") if e["item_id"] == item_id)


world.upsert_location({"id": "inn", "name": "Inn", "entry_room": "hall",
                       "rooms": [{"id": "hall", "name": "Hall"}]}, sync_world=False)
for who in ("Wren", "Mira", "Osric"):
    assert character.save_character_profile(who, {"current_location": "inn", "current_room": "hall"}, create_new=True)
    character.get_character_config(who)
COIN = inventory.add_item("Coin", stackable=True, max_stack=1000)["id"]
TOKEN = inventory.add_item("Token", stackable=True, max_stack=1000)["id"]
deltas = []
hooks.register("inventory.changed", lambda **kw: deltas.append(kw["delta"]), tag="smoke_inventory_race")

pool = ThreadPoolExecutor(8)
slow_inventory = patch.object(inventory, "transaction", slow_transaction)
slow_config = patch.object(character, "transaction", slow_transaction)

print("[a] two removals of one unit")
got = []
with slow_inventory:
    for _ in range(300):
        put("Wren", COIN, 1)
        got += together(pool, *[lambda: inventory.remove_from_inventory("Wren", COIN)] * 2)
check("[a] successes", got.count(True), 300)
check("[a] refusals", got.count(False), 300)
check("[a] nothing left", rows("Wren"), {})
check("[a] signalled units", sum(deltas), -300)

print("[b] parallel adds")
pieces = [inventory.add_item(f"Piece {i}", category="outfit_piece", outfit_piece={"slots": ["top"]})["id"]
          for i in range(300)]
with slow_inventory:
    got = list(pool.map(lambda iid: inventory.add_to_inventory("Mira", iid), pieces))
    check("[b] adds of 300 items", got.count(True), 300)
    check("[b] rows", len(rows("Mira")), 300)
    got = list(pool.map(lambda _: inventory.add_to_inventory("Mira", TOKEN), range(300)))
check("[b] adds to one stack", got.count(True), 300)
check("[b] the stack", rows("Mira").get(TOKEN), 300)

print("[c] hand-overs")
empty("Wren", "Mira", "Osric")
got = []
with slow_inventory:
    for _ in range(100):
        put("Wren", COIN, 1)
        got += together(pool, lambda: inventory.transfer_item("Wren", "Mira", COIN),
                        lambda: inventory.transfer_item("Wren", "Osric", COIN))
    check("[c] successes", (got.count(True), got.count(False)), (100, 100))
    check("[c] handed over", rows("Mira").get(COIN, 0) + rows("Osric").get(COIN, 0), 100)
    check("[c] nothing left", rows("Wren"), {})
    put("Wren", COIN, 20)
    put("Mira", COIN, 20)
    together(pool, lambda: [inventory.transfer_item("Wren", "Mira", COIN) for _ in range(50)],
             lambda: [inventory.transfer_item("Mira", "Wren", COIN) for _ in range(50)])
check("[c] opposite directions keep the sum", rows("Wren").get(COIN, 0) + rows("Mira").get(COIN, 0), 40)

print("[d] refused hand-overs")
empty("Wren", "Mira", "Osric")
for i in range(20):
    put("Osric", inventory.add_item(f"Pebble {i}")["id"], 1)
put("Wren", COIN, 3, '{"obtained_from": "Mira", "notes": "lucky"}')
before = inventory._load_inventory("Wren")["inventory"]
check("[d] the receiver is full", inventory.transfer_item("Wren", "Osric", COIN), False)
check("[d] the sender's entry", inventory._load_inventory("Wren")["inventory"], before)
check("[d] the receiver got none", rows("Osric").get(COIN, 0), 0)
put("Wren", COIN, 1, '{"locked": true}')
check("[d] a locked item", inventory.transfer_item("Wren", "Mira", COIN), False)
check("[d] was not copied", (rows("Wren"), rows("Mira")), ({COIN: 1}, {}))
check("[d] nor is it laid down", inventory.drop_item("Wren", "inn", "hall", COIN)["success"], False)
check("[d] and does not lie there", (rows("Wren"), in_hall(COIN)), ({COIN: 1}, 0))

print("[e] putting down")
got = []
with slow_inventory:
    for _ in range(50):
        put("Wren", COIN, 1)
        got += [r["success"] for r in together(
            pool, *[lambda: inventory.drop_item("Wren", "inn", "hall", COIN)] * 2)]
check("[e] successes", (got.count(True), got.count(False)), (50, 50))
check("[e] lying there", (in_hall(COIN), rows("Wren")), (50, {}))
put("Wren", COIN, 1)
check("[e] no such room", inventory.drop_item("Wren", "inn", "attic", COIN)["success"], False)
check("[e] still held", rows("Wren"), {COIN: 1})

print("[f] an unreadable inventory")
put("Wren", TOKEN, 2)


class Unreadable:
    def execute(self, sql, *args):
        if "FROM inventory_items" in sql:
            raise RuntimeError("disk gone")
        return db.get_connection().execute(sql, *args)


with patch.object(inventory, "get_connection", Unreadable):
    check("[f] add", inventory.add_to_inventory("Wren", pieces[0]), False)
    check("[f] remove", inventory.remove_from_inventory("Wren", COIN), False)
    check("[f] update", inventory.update_inventory_entry("Wren", COIN, {"quantity": 9}), False)
check("[f] both rows", rows("Wren"), {COIN: 1, TOKEN: 2})

print("[g] config writes")


def stored(key):
    return character.get_character_config("Wren").get(key)


def set_note(value):
    return routes._update_config_route_sync("Wren", {"fields": {"note": value}})


both = known = 0
with slow_config:
    for i in range(300):
        together(pool, lambda: set_note(f"n{i}"),
                 lambda: routes._save_home_location_route_sync("Wren", {"home_location": f"h{i}", "home_room": "r"}))
        both += (stored("note"), stored("home_location")) == (f"n{i}", f"h{i}")
        together(pool, lambda: set_note(f"m{i}"), lambda: character.set_known_locations("Wren", [f"k{i}"]))
        known += (stored("note"), stored("known_locations")) == (f"m{i}", [f"k{i}"])
check("[g] config and home", both, 300)
check("[g] config and known places", known, 300)

print("[h] first read and failed save")
character.save_character_config("Wren", {"home_location": "defaults"}, only_if_empty=True)
check("[h] the stored config stays", stored("home_location"), "h299")
with patch.object(character, "save_character_config", lambda *a, **k: False):
    try:
        status = set_note("lost")
    except HTTPException as e:
        status = e.status_code
check("[h] a failed save is reported", status, 500)

with patch.object(character, "save_character_config", lambda *a, **k: False):
    try:
        status = routes._set_known_locations_route_sync("Wren", {"known_locations": ["lost"]})
    except HTTPException as e:
        status = e.status_code
    check("[h] known places too", status, 500)
from app.core import character_ops  # noqa: E402
for store in ("save_character_profile", "save_character_config"):
    with patch.object(character, store, lambda *a, **k: False), \
            patch("app.models.character_template.get_template", lambda name: {"sections": []}), \
            patch.object(character_ops, "_require_accepted_age", lambda *a: None):
        try:
            status = character_ops.apply_template_switch("Wren", {"new_template": "other", "mode": "apply"})
        except HTTPException as e:
            status = e.status_code
        check(f"[h] template switch, {store}", status, 500)

print("[i] single-use spells")
from app.core import spell_engine  # noqa: E402
empty("Wren", "Mira")
SPARK = inventory.add_item("Spark")["id"]
spell = {"id": SPARK, "name": "Spark", "success_chance": 100}
effects = []
got = []
with slow_inventory, patch.object(character, "set_pose_intent"), \
        patch.object(spell_engine, "end_cast_pose_after_clip"), \
        patch.object(inventory, "apply_item_effects", lambda *a, **k: effects.append(1)):
    for _ in range(100):
        put("Wren", SPARK, 1)
        got += [r["success"] for r in together(pool, *[lambda: spell_engine.execute_cast("Wren", "Mira", spell)] * 2)]
check("[i] casts", (got.count(True), got.count(False), len(effects)), (100, 100, 100))
check("[i] used up", rows("Wren"), {})


def broken(*_a, **_k):
    raise RuntimeError("disk gone")


put("Wren", SPARK, 1)
with patch.object(inventory, "apply_item_effects", broken):
    check("[i] a failed effect", spell_engine.execute_cast("Wren", "Mira", spell)["success"], False)
check("[i] gives the spell back", rows("Wren"), {SPARK: 1})

print("[j] the receiver's side raises")
empty("Wren")
put("Wren", COIN, 3)
with patch.object(inventory, "_add_units", broken):
    try:
        raised = inventory.move_item("Wren", "Mira", COIN, 2)
    except RuntimeError as e:
        raised = str(e)
check("[j] comes through", raised, "disk gone")
check("[j] the coins stay", (rows("Wren"), rows("Mira")), ({COIN: 3}, {}))

print("[k] a swap against a use")
from app.core import linked_characters  # noqa: E402
empty("Wren", "Mira")
used = 0
with slow_inventory:
    for _ in range(100):
        put("Wren", COIN, 1)
        used += together(pool, lambda: inventory.remove_from_inventory("Wren", COIN),
                         lambda: linked_characters._move_items("Wren", "Mira", [COIN]))[0]
check("[k] moved + used", rows("Mira").get(COIN, 0) + used, 100)
check("[k] nothing left", rows("Wren"), {})

print("[l] a quest takes an item for somebody")
from types import SimpleNamespace  # noqa: E402
from app.core import quest_effects  # noqa: E402
empty("Mira")
put("Wren", COIN, 3)
ctx = SimpleNamespace(run={"id": "qr_test"}, avatar="Wren", effect_key="tk", position="step:0")


def take_for(receiver):
    with patch.object(quest_effects, "_target_ref", lambda *a: {"item_id": COIN}), \
            patch.object(quest_effects, "_role_value", lambda *a: receiver), \
            patch.object(quest_effects, "_notify"):
        try:
            return quest_effects._apply_take_item({"item": "coin", "to": "guard", "quantity": 2}, ctx)
        except quest_effects.EffectFailed as e:
            return ("failed", e.retryable)


check("[l] a full receiver", take_for("Osric"), ("failed", False))
check("[l] the giver keeps them", (rows("Wren"), rows("Osric").get(COIN, 0)), ({COIN: 3}, 0))
check("[l] a receiver with room", take_for("Mira"), [])
check("[l] both sides", (rows("Wren"), rows("Mira")), ({COIN: 1}, {COIN: 2}))

print("[m] what does not fit stays")
ORE = inventory.add_item("Ore", stackable=True, max_stack=10)["id"]
RING = inventory.add_item("Ring")["id"]


def ore():
    return rows("Wren").get(ORE, 0), rows("Mira").get(ORE, 0)


empty("Wren", "Mira")
put("Wren", ORE, 5)
put("Mira", ORE, 9)
check("[m] a part fits", (inventory.move_item("Wren", "Mira", ORE, 5), ore()), ("partial", (4, 10)))
check("[m] nothing fits", (inventory.move_item("Wren", "Mira", ORE, 5), ore()), ("not_received", (4, 10)))
gift = inventory.gift_item("Wren", "Mira", ORE)
check("[m] the refused gift names the receiver", (gift["success"], "Mira" in gift.get("error", ""), ore()),
      (False, True, (4, 10)))
put("Wren", ORE, 2, '{"locked": true}')
put("Mira", ORE, 3)
check("[m] a locked entry joins the stack",
      (inventory.move_item("Wren", "Mira", ORE, 2, force=True, locked=True), ore(),
       inventory._load_inventory("Mira")["inventory"][0].get("locked")), ("", (0, 5), True))
put("Wren", RING, 1)
put("Mira", RING, 1)
check("[m] a second ring", (inventory.move_item("Wren", "Mira", RING), rows("Wren").get(RING), rows("Mira").get(RING)),
      ("not_received", 1, 1))
empty("Mira")
check("[m] zero units", (inventory.move_item("Wren", "Mira", RING, 0), rows("Mira")), ("not_taken", {}))
put("Wren", ORE, 4)
put("Mira", ORE, 8)
notices = []
with patch.object(quest_effects, "_target_ref", lambda *a: {"item_id": ORE}), \
        patch.object(quest_effects, "_role_value", lambda *a: "Mira"), \
        patch.object(quest_effects, "_notify", lambda who, *a, **kw: notices.append((who, kw.get("quantity")))):
    quest_effects._apply_take_item({"item": "ore", "to": "guard", "quantity": 4}, ctx)
check("[m] a quest takes what fits", (ore(), notices), ((2, 10), [("Wren", 2), ("Mira", 2)]))
put("Wren", ORE, 4)
put("Mira", ORE, 9)
put("Mira", RING, 1)
character.save_character_profile("Wren", {**character.get_character_profile("Wren"), "equipped_items": [ORE, RING]})
check("[m] a swap", (linked_characters._move_items("Wren", "Mira", [ORE, RING]), ore(), rows("Wren").get(RING)),
      (([ORE], [ORE, RING]), (3, 10), 1))
check("[m] what stays whole stays in use", inventory.get_equipped_items("Wren"), [RING])
character.save_character_profile("Wren", {**character.get_character_profile("Wren"), "equipped_items": []})
put("Wren", ORE, 8)
inventory.add_item_to_room("inn", "hall", ORE, quantity=5)
inventory.add_item_to_room("inn", "hall", RING)
got = inventory.pick_up_item("Wren", "inn", "hall", ORE, quantity=5)
check("[m] pick up what fits", (got["success"], got.get("quantity"), got.get("left"), rows("Wren")[ORE], in_hall(ORE)),
      (True, 2, 3, 10, 3))
check("[m] pick up at the cap", (inventory.pick_up_item("Wren", "inn", "hall", ORE)["success"], in_hall(ORE)), (False, 3))
check("[m] pick up a second ring", (inventory.pick_up_item("Wren", "inn", "hall", RING)["success"], in_hall(RING)),
      (False, 1))

print("[n] a spell that brings an item")


def cast(mode, item_id, held):
    empty("Wren", "Mira")
    put("Wren", SPARK, 1)
    if held:
        put("Mira", item_id, held, '{"notes": "hers"}')
    given, name = [], inventory.get_item(item_id)["name"]
    with patch.object(character, "set_pose_intent"), patch.object(spell_engine, "end_cast_pose_after_clip"), \
            patch.object(inventory, "apply_item_effects",
                         lambda who, what, giver="": given.append((who, what, giver)) or {"success": True}):
        got = spell_engine.execute_cast("Wren", "Mira", {**spell, "clone_item_id": item_id, "mode": mode})
    notes = [e.get("notes") for e in inventory._load_inventory("Mira")["inventory"]]
    return got["success"], rows("Wren"), rows("Mira"), notes, given, "Mira" in got["hint"] and name in got["hint"]


check("[n] gift, full stack", cast("gift", ORE, 10), (False, {SPARK: 1}, {ORE: 10}, ["hers"], [], True))
check("[n] gift, held already", cast("gift", RING, 1), (False, {SPARK: 1}, {RING: 1}, ["hers"], [], True))
check("[n] gift, room for one", cast("gift", ORE, 9), (True, {}, {ORE: 10}, ["hers"], [], False))
check("[n] force, full stack", cast("force", ORE, 10), (True, {}, {ORE: 10}, ["hers"], [("Mira", ORE, "Wren")], False))
check("[n] force, held already", cast("force", RING, 1), (True, {}, {RING: 1}, ["hers"], [("Mira", RING, "Wren")], False))
check("[n] force, nothing held", cast("force", RING, 0), (True, {}, {}, [], [("Mira", RING, "Wren")], False))

# A forced item with a secret set teaches it although nothing is stored; a cast that has no effect teaches nothing.
for works in (True, False):
    learned = []
    with patch.object(inventory, "apply_item_effects", lambda *a, **kw: {"success": works}), \
            patch.object(inventory, "_trigger_secret_reveal", lambda item, who: learned.append((item["id"], who))):
        inventory.give_item("Wren", "Mira", RING, mode="force")
    check(f"[n] force teaches the secret: {works}", learned, [(RING, "Mira")] if works else [])

pool.shutdown()
print(f"\n{'FAIL: ' + ', '.join(FAILURES) if FAILURES else 'ALL GREEN'}")
sys.exit(1 if FAILURES else 0)
