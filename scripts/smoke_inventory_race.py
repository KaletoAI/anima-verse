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
      (``only_if_empty``). A config save that stored nothing is an error 500.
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

pool.shutdown()
print(f"\n{'FAIL: ' + ', '.join(FAILURES) if FAILURES else 'ALL GREEN'}")
sys.exit(1 if FAILURES else 0)
