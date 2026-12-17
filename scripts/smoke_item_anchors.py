#!/usr/bin/env python3
"""Smoke: stored anchor write paths for world-placeable room items (Task 6;
one anchor per unit since 2026-12-17).

Usage:
    ./.venv/bin/python scripts/smoke_item_anchors.py

Runs without the server: STORAGE_DIR and INSTANCE_DIR are pointed at a temp
directory and paths.init(tmp) is called before importing any world-DB module.

Fixture (hand-derived):
- Location at world pos_x=100.0, pos_z=50.0, yaw_deg=0.0.
- Room "study" with layout x=0, y=0, w=4, d=3 -> outline [[0,0],[4,0],[4,3],[0,3]].
- Table prop (1.2 x 0.8 x 0.8 m) with flagged storage surface height_m=0.75,
  placed as placement id "T" at local [1.0, 1.0], yaw 0.
- room_geometry(loc, "study") yields 1 prop with id == "T" and surface_y == 0.75.

Storage contract: a room entry stores `anchors`, one anchor per unit
(`anchors[k]` is where piece k lies), never the old single `anchor`.

Hand-derived expectations:
[a] add_item_to_room of a world_placeable item (size 0.1 m) -> stored entry has
    anchors == [one anchor] with on == "T" and y == 0.75. A non-placeable item
    -> no "anchors" key.
[b] Drop by an avatar with snapshot pos world (102.0, 51.5), yaw 45.0 ->
    world_to_local(102.0, 51.5, 100.0, 50.0, 0.0) = (2.0, 1.5), inside [0,4]x[0,3],
    so anchors == [{"at": [2.0, 1.5], "y": 0.0, "yaw": 45.0, "on": ""}].
    Second drop of the same item at world (103.0, 50.5) -> local [3.0, 0.5]:
    quantity becomes 2, the first coin STAYS at [2.0, 1.5] (anchors[0]) and the
    second lies at the second dropper's feet (anchors[1].at == [3.0, 0.5]).
[c] Drop with snapshot pos None -> falls back to automatic compute_anchor for
    that room (matches compute_anchor(...) against every spot already taken,
    and never stores [0, 0]).
[d0] Move T to [3.0, 2.0]: the key (size 0.1, r 0.05) lay inside T's old
    inner top |x-1| <= 0.6-0.1 = 0.5, |z-1| <= 0.4-0.1 = 0.3 (x 0.5..1.5),
    which lies outside the new table (x 2.4..3.6, z 1.6..2.4), so the repair
    re-anchors it: on == "T", |x-3| <= 0.5, |z-2| <= 0.3.
[d] Remove table placement "T" from the room layout and persist with
    upsert_location -> repair_anchors re-anchors the item that lay on T to the
    floor (on == "", y == 0.0); both floor coins keep their anchors.
[e] A non-placeable item lying in the room has no anchors; calling
    update_item(id, {"world_placeable": True}) backfills them; calling
    update_item(id, {"world_placeable": False}) keeps the stored anchors.
[f] pick_up_item(quantity=1, unit=0) of the two coins takes the CLICKED one:
    the coin at [3.0, 0.5] (old anchors[1]) is the one left, anchors has 1 entry.
[g] backfill_anchors() run twice: first run anchors the one unanchored unit
    (returns 1), second run returns 0.
[h] A stack: add_item_to_room(quantity=4) of a placeable mug (size 0.1 m,
    radius 0.05) gives 4 anchors, pairwise >= 0.05 + 0.05 = 0.1 m apart
    (compute_anchor keeps circles clear of every other unit) — four mugs on
    four spots, not one. Adding 1 more appends a 5th and keeps the first 4.
[i] remove_item_from_room(quantity=1) without a unit takes the LAST anchor
    (5 -> 4, the first four unchanged); with unit=1 it takes anchors[1].
[j] repair_anchors trims anchors beyond the quantity: an entry written with
    quantity 2 and 3 anchors keeps anchors[0:2].
[k] migrate_legacy_anchors: an entry stored the old way ({"anchor": A,
    quantity 3}) becomes {"anchors": [A]} without the "anchor" key; the
    following backfill_anchors gives units 1 and 2 their spots (returns 2);
    a second migration returns 0.
"""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES = []


def check(label: str, ok: bool, detail: str = "") -> None:
    status = "OK  " if ok else "FAIL"
    suffix = f": {detail}" if detail else ""
    print(f"  {status} {label}{suffix}")
    if not ok:
        FAILURES.append(label)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="item-anchors-") as tmp:
        os.environ["STORAGE_DIR"] = tmp
        os.environ["INSTANCE_DIR"] = tmp
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")

        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)

        from app.core.db import init_schema, transaction
        init_schema()

        from app.core import props
        from app.core.item_placement import (
            backfill_anchors,
            compute_anchor,
            entry_anchors,
            migrate_legacy_anchors,
            occupied_by_items,
            room_geometry,
        )
        from app.core.keyed_lock import keyed_lock
        from app.models import character as char_model
        from app.models.inventory import (
            add_item,
            add_item_to_room,
            add_to_inventory,
            drop_item,
            get_item,
            get_room_items,
            item_world_size,
            pick_up_item,
            remove_item_from_room,
            update_item,
        )
        from app.models.world import get_location_by_id, upsert_location

        # Create a table prop with storage surface at 0.75 m.
        table_prop = props.create_prop(
            name="Oak Table",
            category="table",
            width_m=1.2,
            depth_m=0.8,
            height_m=0.8,
        )
        table_prop_id = table_prop["id"]
        props.update_prop(table_prop_id, {"surface": {"height_m": 0.75}})

        loc_id = "loc_anchors"
        room_id = "study"
        loc = {
            "id": loc_id,
            "name": "Study House",
            "pos_x": 100.0,
            "pos_z": 50.0,
            "yaw_deg": 0.0,
            "rooms": [
                {
                    "id": room_id,
                    "name": "Study",
                    "items": [],
                    "layout": {
                        "x": 0.0,
                        "y": 0.0,
                        "w": 4.0,
                        "d": 3.0,
                        "props": [
                            {
                                "id": "T",
                                "prop_id": table_prop_id,
                                "at": [1.0, 1.0],
                                "yaw": 0.0,
                            }
                        ],
                    },
                }
            ],
        }
        assert upsert_location(loc, sync_world=False), "initial upsert_location failed"

        # Verify setup: room_geometry returns 1 prop with surface_y == 0.75
        print("[setup] Verify room_geometry sees table T with surface_y 0.75")
        geo = room_geometry(get_location_by_id(loc_id), room_id)
        check("[setup] room_geometry not None", geo is not None, repr(geo))
        if geo is not None:
            check("[setup] 1 prop in room_geometry", len(geo["props"]) == 1, repr(geo["props"]))
            if geo["props"]:
                check("[setup] prop id == 'T'", geo["props"][0]["id"] == "T", repr(geo["props"][0]["id"]))
                check("[setup] surface_y == 0.75", geo["props"][0]["surface_y"] == 0.75,
                      repr(geo["props"][0]["surface_y"]))

        # Create character for drop/pickup checks
        avatar_name = "Alice"
        with transaction() as conn:
            conn.execute(
                "INSERT INTO characters (name, created_at, updated_at) VALUES (?, '', '')",
                (avatar_name,),
            )
        with keyed_lock("character_profile", avatar_name):
            char_model.save_character_profile(avatar_name, {"language": "en", "status_effects": {}})

        def find_entry(iid: str):
            return next((e for e in get_room_items(loc_id, room_id) if e.get("item_id") == iid), None)

        def first(iid: str) -> dict:
            spots = entry_anchors(find_entry(iid) or {})
            return dict(spots[0]) if spots else {}

        # [a] add_item_to_room: placeable vs non-placeable
        print("[a] add_item_to_room: placeable lands on table T, non-placeable has no anchor")
        key_id = add_item(
            name="Brass Key",
            description="A small key",
            world_placeable=True,
            world_size_m=0.1,
        )["id"]
        note_id = add_item(
            name="Invisible Note",
            description="Not placeable",
            world_placeable=False,
        )["id"]

        check("[a] add placeable ok", add_item_to_room(loc_id, room_id, key_id))
        check("[a] add non-placeable ok", add_item_to_room(loc_id, room_id, note_id))

        key_entry = find_entry(key_id)
        note_entry = find_entry(note_id)
        check("[a] placeable has one anchor", len(entry_anchors(key_entry)) == 1, repr(key_entry))
        check("[a] no old 'anchor' key", "anchor" not in key_entry, repr(key_entry))
        if entry_anchors(key_entry):
            check("[a] placeable anchor on == 'T'", first(key_id)["on"] == "T", repr(first(key_id)))
            check("[a] placeable anchor y == 0.75", first(key_id)["y"] == 0.75, repr(first(key_id)))
        check("[a] non-placeable has no 'anchors' key", "anchors" not in note_entry, repr(note_entry))

        # [b] drop_item with avatar snapshot pos, then second drop moves stack
        print("[b] drop_item at world (102.0, 51.5) -> local [2.0, 1.5], second drop -> [3.0, 0.5]")
        coin_id = add_item(
            name="Silver Coin",
            description="A shiny coin",
            stackable=True,
            world_placeable=True,
            world_size_m=0.1,
        )["id"]
        assert add_to_inventory(avatar_name, coin_id, quantity=2)

        snap_1 = {"pos": {"x": 102.0, "z": 51.5}, "yaw": 45.0}
        with patch.object(char_model, "get_avatar_sync_snapshot", return_value=snap_1):
            res1 = drop_item(avatar_name, loc_id, room_id, coin_id, quantity=1)
        check("[b] first drop ok", res1.get("success") is True, repr(res1))
        coin_entry1 = find_entry(coin_id)
        check("[b] first drop anchors == [feet]", entry_anchors(coin_entry1)
              == [{"at": [2.0, 1.5], "y": 0.0, "yaw": 45.0, "on": ""}], repr(coin_entry1))

        snap_2 = {"pos": {"x": 103.0, "z": 50.5}, "yaw": 90.0}
        with patch.object(char_model, "get_avatar_sync_snapshot", return_value=snap_2):
            res2 = drop_item(avatar_name, loc_id, room_id, coin_id, quantity=1)
        check("[b] second drop ok", res2.get("success") is True, repr(res2))
        coin_entry2 = find_entry(coin_id)
        check("[b] second drop quantity == 2", coin_entry2.get("quantity") == 2, repr(coin_entry2))
        spots2 = entry_anchors(coin_entry2)
        check("[b] second drop: two anchors", len(spots2) == 2, repr(spots2))
        check("[b] first coin stays at [2.0, 1.5]", spots2[:1] and spots2[0]["at"] == [2.0, 1.5], repr(spots2))
        check("[b] second coin at [3.0, 0.5]", len(spots2) == 2 and spots2[1]["at"] == [3.0, 0.5]
              and spots2[1]["yaw"] == 90.0, repr(spots2))

        # [c] drop_item with pos None -> compute_anchor fallback, never [0, 0]
        print("[c] drop_item with pos None uses compute_anchor (never [0, 0])")
        cup_id = add_item(
            name="Tin Cup",
            description="A tin cup",
            world_placeable=True,
            world_size_m=0.12,
        )["id"]
        assert add_to_inventory(avatar_name, cup_id, quantity=1)

        loc_before_c = get_location_by_id(loc_id)
        room_before_c = next(r for r in loc_before_c["rooms"] if r["id"] == room_id)
        geo_c = room_geometry(loc_before_c, room_id)
        expected_cup_anchor = compute_anchor(
            cup_id, item_world_size(get_item(cup_id)), geo_c, occupied_by_items(room_before_c)
        )

        snap_none = {"pos": None, "yaw": None}
        with patch.object(char_model, "get_avatar_sync_snapshot", return_value=snap_none):
            res_c = drop_item(avatar_name, loc_id, room_id, cup_id, quantity=1)
        check("[c] drop with pos None ok", res_c.get("success") is True, repr(res_c))
        cup_entry = find_entry(cup_id)
        check("[c] anchor matches compute_anchor", entry_anchors(cup_entry) == [expected_cup_anchor],
              f"got={entry_anchors(cup_entry)!r} expected={expected_cup_anchor!r}")
        check("[c] anchor is not [0, 0]", first(cup_id).get("at") != [0.0, 0.0], repr(first(cup_id)))

        # [d0] Move table T to [3.0, 2.0] -> the key on T follows it (Opus, review)
        print("[d0] Moving table T re-anchors the key onto T's new top")
        loc_m = get_location_by_id(loc_id)
        room_m = next(r for r in loc_m["rooms"] if r["id"] == room_id)
        room_m["layout"]["props"][0]["at"] = [3.0, 2.0]
        assert upsert_location(loc_m, sync_world=False)
        key_m = first(key_id)
        km_at = key_m.get("at") or [0.0, 0.0]
        check("[d0] key still on T", key_m.get("on") == "T", repr(key_m))
        check("[d0] key inside T's new inner top", abs(km_at[0] - 3.0) <= 0.5 + 1e-9
              and abs(km_at[1] - 2.0) <= 0.3 + 1e-9, repr(key_m))

        # [d] Remove table T from layout and upsert_location -> repair_anchors
        print("[d] Removing table T repairs item on T to floor; floor item keeps its anchor")
        coin_anchors_before_d = [dict(a) for a in entry_anchors(find_entry(coin_id))]
        loc_d = get_location_by_id(loc_id)
        room_d = next(r for r in loc_d["rooms"] if r["id"] == room_id)
        room_d["layout"]["props"] = []
        assert upsert_location(loc_d, sync_world=False)

        key_after_d = find_entry(key_id)
        coin_after_d = find_entry(coin_id)
        check("[d] key on T repaired to on == ''", first(key_id).get("on") == "", repr(key_after_d))
        check("[d] key on T repaired to y == 0.0", first(key_id).get("y") == 0.0, repr(key_after_d))
        check("[d] both floor coins kept their anchors", entry_anchors(coin_after_d) == coin_anchors_before_d,
              f"got={entry_anchors(coin_after_d)!r} expected={coin_anchors_before_d!r}")

        # [e] update_item world_placeable False -> True -> False
        print("[e] update_item world_placeable False -> True adds anchor; True -> False keeps it")
        check("[e] note still has no anchors before toggle", "anchors" not in find_entry(note_id),
              repr(find_entry(note_id)))
        update_item(note_id, {"world_placeable": True})
        note_on = find_entry(note_id)
        check("[e] note gained an anchor", len(entry_anchors(note_on)) == 1, repr(note_on))
        saved_note_anchors = entry_anchors(note_on)

        update_item(note_id, {"world_placeable": False})
        note_off = find_entry(note_id)
        check("[e] note kept stored anchors after turning off",
              entry_anchors(note_off) == saved_note_anchors, repr(note_off))

        # [f] Partial pickup (2 -> 1) leaves anchor unchanged
        print("[f] pick_up_item(unit=0) takes the clicked coin, the other stays")
        coin_spots_before_f = [dict(a) for a in entry_anchors(find_entry(coin_id))]
        pu = pick_up_item(avatar_name, loc_id, room_id, coin_id, quantity=1, unit=0)
        check("[f] partial pickup ok", pu.get("success") is True, repr(pu))
        coin_after_f = find_entry(coin_id)
        check("[f] quantity is now 1", coin_after_f.get("quantity") == 1, repr(coin_after_f))
        check("[f] the other coin is left", entry_anchors(coin_after_f) == coin_spots_before_f[1:],
              f"got={entry_anchors(coin_after_f)!r} expected={coin_spots_before_f[1:]!r}")

        # [g] backfill_anchors() run twice -> second run returns 0
        print("[g] backfill_anchors() idempotent: second run returns 0")
        # Create an unanchored placeable room entry directly in storage to verify backfill works too.
        gem_id = add_item(
            name="Ruby",
            description="A red gem",
            world_placeable=True,
            world_size_m=0.08,
        )["id"]
        loc_g = get_location_by_id(loc_id)
        room_g = next(r for r in loc_g["rooms"] if r["id"] == room_id)
        room_g["items"].append({
            "item_id": gem_id,
            "quantity": 1,
            "hidden": False,
            "discovery_difficulty": 0,
            "note": "",
        })
        assert upsert_location(loc_g, sync_world=False)
        check("[g] gem initially has no anchors", "anchors" not in find_entry(gem_id), repr(find_entry(gem_id)))

        n1 = backfill_anchors()
        n2 = backfill_anchors()
        check("[g] first backfill anchored 1 entry", n1 == 1, repr(n1))
        check("[g] gem now has anchor", len(entry_anchors(find_entry(gem_id))) == 1,
              repr(find_entry(gem_id)))
        check("[g] second backfill returns 0", n2 == 0, repr(n2))

        # [h] a stack of four lies on four spots
        print("[h] add_item_to_room(quantity=4) -> 4 anchors, pairwise >= 0.1 m apart")
        mug_id = add_item(name="Mug", description="A mug", stackable=True,
                          world_placeable=True, world_size_m=0.1)["id"]
        check("[h] add 4 mugs ok", add_item_to_room(loc_id, room_id, mug_id, quantity=4))
        mugs = entry_anchors(find_entry(mug_id))
        check("[h] four anchors", len(mugs) == 4, repr(mugs))
        gaps = [((a["at"][0] - b["at"][0]) ** 2 + (a["at"][1] - b["at"][1]) ** 2) ** 0.5
                for i, a in enumerate(mugs) for b in mugs[i + 1:]]
        check("[h] every pair >= 0.1 m apart", bool(gaps) and min(gaps) >= 0.1 - 1e-9, repr(gaps))
        check("[h] add 1 more ok", add_item_to_room(loc_id, room_id, mug_id, quantity=1))
        mugs5 = entry_anchors(find_entry(mug_id))
        check("[h] fifth appended, first four kept", len(mugs5) == 5 and mugs5[:4] == mugs, repr(mugs5))

        # [i] removal without / with a unit
        print("[i] remove_item_from_room: without unit takes the last, unit=1 takes anchors[1]")
        check("[i] remove 1 ok", remove_item_from_room(loc_id, room_id, mug_id, quantity=1))
        check("[i] last one went", entry_anchors(find_entry(mug_id)) == mugs, repr(find_entry(mug_id)))
        check("[i] remove unit 1 ok", remove_item_from_room(loc_id, room_id, mug_id, quantity=1, unit=1))
        check("[i] anchors[1] went", entry_anchors(find_entry(mug_id)) == [mugs[0], mugs[2], mugs[3]],
              repr(find_entry(mug_id)))

        # [j] repair trims anchors beyond the quantity
        print("[j] repair_anchors trims anchors beyond the quantity")
        loc_j = get_location_by_id(loc_id)
        mug_j = next(e for e in next(r for r in loc_j["rooms"] if r["id"] == room_id)["items"]
                     if e["item_id"] == mug_id)
        mug_j["quantity"] = 2
        assert upsert_location(loc_j, sync_world=False)
        check("[j] trimmed to the first two", entry_anchors(find_entry(mug_id)) == [mugs[0], mugs[2]],
              repr(find_entry(mug_id)))

        # [k] the one-time migration of the old single anchor
        print("[k] migrate_legacy_anchors moves 'anchor' into 'anchors'; backfill spots the rest")
        pen_id = add_item(name="Pen", description="A pen", stackable=True,
                          world_placeable=True, world_size_m=0.1)["id"]
        old_spot = {"at": [0.5, 2.5], "y": 0.0, "yaw": 0.0, "on": ""}
        loc_k = get_location_by_id(loc_id)
        next(r for r in loc_k["rooms"] if r["id"] == room_id)["items"].append({
            "item_id": pen_id, "quantity": 3, "hidden": False,
            "discovery_difficulty": 0, "note": "", "anchor": dict(old_spot),
        })
        assert upsert_location(loc_k, sync_world=False)
        m1 = migrate_legacy_anchors()
        pen_entry = find_entry(pen_id)
        check("[k] one entry migrated", m1 == 1, repr(m1))
        check("[k] old key gone", "anchor" not in pen_entry, repr(pen_entry))
        check("[k] old spot is unit 0", entry_anchors(pen_entry) == [old_spot], repr(pen_entry))
        b1 = backfill_anchors()
        check("[k] backfill spots units 1 and 2", b1 == 2 and len(entry_anchors(find_entry(pen_id))) == 3,
              f"{b1!r} {find_entry(pen_id)!r}")
        check("[k] second migration returns 0", migrate_legacy_anchors() == 0)

    if FAILURES:
        print(f"\nFAILED ({len(FAILURES)}): {', '.join(FAILURES)}")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
