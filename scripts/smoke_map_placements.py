#!/usr/bin/env python3
"""The map saves where places stand and how far they reach in one request, and touches nothing else of a place.

Everything runs against a throwaway storage, through the real routes; no LLM, no GPU.

Expected, derived by hand from the rules "one transaction for the whole map draft", "of map3d only the boundary (and the
width derived from it) is written", "a missing coordinate never unplaces" and "a boundary changed in both places is noticed":

  Seed: P at (10, 20), yaw 0, square of 20 m (corners at +-10), storeys of 3 m, a gate on edge 3; Q at (100, 0); R unplaced.
        Kai stands in P at (12, 20), so at (2, 0) in the frame of the place.
  [1] One body: P to (30, 40) turned by 90, Q's boundary, R placed with a boundary, at 1.005678 -> 1.01 (2 decimals).
      Three saved, none refused, ONE write of the world (generation + 1). Kai keeps (2, 0) in P: a compass yaw of 90 turns local
      +x to world -z (local_to_world), so (30, 38). Q's position is not in its entry and stays.
      Q's ring is sent counter-clockwise and is stored clockwise: the same four corners reversed.
  [2] The map is open. Then the floor plan of P is saved: storeys 4 m and an outline. The boundary drawn on the map before
      (+-12 in x, +-10 in z) is saved with the revision loaded BEFORE the floor plan: accepted, stored map3d = the floor plan's
      with only boundary and plan_width_m (the wider side: 24) changed. The gate is sent along and stays.
  [3] A place editor that was open before the map's save: its save (storeys 5 m, map3d whole, with its OLD boundary) is accepted,
      and the map's boundary stays. A save of the rooms alone is accepted too. An editor that changed the boundary itself is
      stale (409), and so is one that moved a gate: ring and gates are one thing. Nothing is written.
  [4] The other way round: the place editor stored a boundary, the map still holds the old revision: its boundary entry is
      refused as "changed on the server", nothing written; the same place moved without a boundary is saved.
  [5] Refused, each by itself, while the healthy entry beside them is saved: only an id; only x; only a yaw; x null; a text as x;
      NaN; unplace that is not true; unplace together with a position; a boundary of 2 points, of 65, on one spot, with a
      text in it, without a revision, or of a fenced place without its gates; an unknown place; the same place twice (the first one counts); an entry that is no
      object. P still stands where it stood. A body without a list is a 400.
  [6] unplace: true takes the place off the map: no x and z, yaw 0; its boundary and Kai's point stay.
  [7] The route of one position is gone (404 or 405), and the map sends neither it nor a whole map3d.
  [8] A boundary and its gates are checked as in a place save and stored together. P is the square again, its gate on edge 3.
      Triangle (the first three corners): there is no edge 3, so no gate is stored, the place is not fenced, the answer counts 1;
      the place editor storing the same gets the same. The square sent counter-clockwise from (-10, 10), its gate on edge 0
      ((-10, 10) to (10, 10)) at 0.25, so at x = -5: stored clockwise that side is edge 2, from (10, 10) to (-10, 10), and
      x = -5 lies at 0.75 of it. Corner 3 moved to (-10, -9): edge 3 is 1 m long and the gate of 2 m becomes 1 m, none removed.
      A gate changed in the place editor meanwhile: the map's boundary is refused, and the gate is the editor's.

Usage: ./.venv/bin/python scripts/smoke_map_placements.py
"""
import asyncio
import copy
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILED = 0


def check(label, got, want):
    global FAILED
    ok = got == want
    FAILED += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n     got  {got!r}\n     want {want!r}"))


SQUARE = [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0]]
WIDE = [[-12.0, -10.0], [12.0, -10.0], [12.0, 10.0], [-12.0, 10.0]]
SMALL = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
OUTLINE = [[-4.0, -4.0], [4.0, -4.0], [4.0, 4.0], [-4.0, 4.0]]
GATE = {"edge": 3, "at": 0.5, "width_m": 2.0, "type": "passage"}
P, Q, R = "pppp0001", "qqqq0001", "rrrr0001"
URL = "/world/locations/placements"


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from app.core import db
        db.init_schema()
        from app.core.auth_dependency import get_current_user, require_admin
        from app.models import character, world
        from app.routes import world as world_routes
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient

        app = FastAPI()
        app.include_router(world_routes.router)
        app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
        app.dependency_overrides[require_admin] = lambda: {"id": 1, "role": "admin"}
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://smoke")

        def seed(lid, name, **extra):
            world.upsert_location({"id": lid, "name": name, "description": "", "rooms": [
                {"id": "hall", "name": "Hall", "description": "Bare", "layout": {"x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 0}}],
                **extra}, sync_world=True)

        async def loaded(lid):
            rows = (await client.get("/world/locations")).json()["locations"]
            return next(row for row in rows if row["id"] == lid)

        def at(lid):
            place = world.get_location_by_id(lid)
            return place.get("pos_x"), place.get("pos_z"), place.get("yaw_deg")

        def shape(lid):
            return copy.deepcopy(world.get_location_by_id(lid).get("map3d"))

        async def save(*entries):
            answer = await client.post(URL, json={"placements": list(entries)})
            body = answer.json() if answer.status_code == 200 else {}
            return (answer.status_code, [row["id"] for row in body.get("saved", [])],
                    [(row["id"], row["reason"]) for row in body.get("rejected", [])]), body

        async def edit(lid, base, **fields):
            answer = await client.put(f"/world/locations/{lid}", json={"base_revision": base, **fields})
            detail = answer.json().get("detail")
            return answer.status_code, detail.get("code") if isinstance(detail, dict) else None

        seed(P, "Plaza", pos_x=10.0, pos_z=20.0, yaw_deg=0.0,
             map3d={"boundary": SQUARE, "plan_width_m": 20.0, "storey_height_m": 3.0, "boundary_openings": [GATE]})
        seed(Q, "Quay", pos_x=100.0, pos_z=0.0, yaw_deg=0.0, map3d={"boundary": SQUARE, "plan_width_m": 20.0})
        seed(R, "Ruin")
        character.save_character_profile("Kai", {"name": "Kai"}, create_new=True)
        character.save_character_current_location("Kai", P)
        character.set_character_pos("Kai", 12.0, 20.0)

        print("[1] one body, one write")
        p, q, r = await loaded(P), await loaded(Q), await loaded(R)
        before = world.world_generation()
        got, body = await save(
            {"id": P, "pos_x": 30, "pos_z": 40, "yaw_deg": 90},
            {"id": Q, "boundary": SMALL[::-1], "base_revision": q["revision"]},
            {"id": R, "pos_x": 1.005678, "pos_z": -3, "yaw_deg": -90, "boundary": SMALL, "base_revision": r["revision"]})
        check("three saved", got, (200, [P, Q, R], []))
        check("one write of the world", world.world_generation() - before, 1)
        check("P stands there", at(P), (30.0, 40.0, 90.0))
        check("P keeps its shape", shape(P), p["map3d"])
        check("Kai comes along", character.get_character_pos("Kai"), {"x": 30.0, "z": 38.0})
        check("Q stays, its ring is clockwise", (at(Q), sorted(shape(Q)["boundary"]), shape(Q)["boundary"] == SMALL[::-1], shape(Q)["plan_width_m"]),
              ((100.0, 0.0, 0.0), sorted(SMALL), False, 10.0))
        check("R is placed", (at(R), shape(R)), ((1.01, -3.0, 270.0), {"boundary": SMALL, "plan_width_m": 10.0}))
        check("the answer is what is stored", [{k: row.get(k) for k in ("pos_x", "pos_z", "yaw_deg", "map3d", "revision")} for row in body.get("saved", [])],
              [{k: row.get(k) for k in ("pos_x", "pos_z", "yaw_deg", "map3d", "revision")} for row in [await loaded(P), await loaded(Q), await loaded(R)]])

        print("[2] a floor plan changed meanwhile")
        opened = await loaded(P)
        check("the floor plan is saved", await edit(P, opened["revision"], map3d={**opened["map3d"], "storey_height_m": 4.0, "outline": OUTLINE}), (200, None))
        plan = shape(P)
        check("the boundary too", (await save({"id": P, "boundary": WIDE, "boundary_openings": [GATE], "base_revision": opened["revision"]}))[0], (200, [P], []))
        check("only the boundary changed", shape(P), {**plan, "boundary": WIDE, "plan_width_m": 24.0})
        check("the plan is there", (shape(P)["storey_height_m"], shape(P)["outline"], shape(P)["boundary_openings"][0]["edge"]), (4.0, OUTLINE, 3))
        check("the place did not move", at(P), (30.0, 40.0, 90.0))

        print("[3] a place editor open before the map's save")
        editor = await loaded(P)
        await save({"id": P, "boundary": SMALL, "boundary_openings": [GATE], "base_revision": editor["revision"]})
        stored = world.get_location_by_id(P)
        check("changed its boundary as well", await edit(P, editor["revision"], map3d={**editor["map3d"], "boundary": SQUARE}), (409, "stale"))
        check("moved a gate", await edit(P, editor["revision"], map3d={**editor["map3d"], "boundary_openings": [{**GATE, "edge": 1}]}), (409, "stale"))
        check("nothing is written", world.get_location_by_id(P) == stored, True)
        check("its rooms", await edit(P, editor["revision"], description="Wide", rooms=editor["rooms"]), (200, None))
        editor = await loaded(P)
        await save({"id": P, "boundary": WIDE, "boundary_openings": [GATE], "base_revision": editor["revision"]})
        check("its floor plan", await edit(P, editor["revision"], map3d={**editor["map3d"], "storey_height_m": 5.0}), (200, None))
        check("both are stored", (shape(P)["storey_height_m"], shape(P)["boundary"], shape(P)["plan_width_m"]), (5.0, WIDE, 24.0))

        print("[4] a boundary changed in the place editor")
        opened = await loaded(P)
        check("the editor stores it", await edit(P, opened["revision"], map3d={**opened["map3d"], "boundary": SQUARE}), (200, None))
        stored = world.get_location_by_id(P)
        check("the map's is refused", (await save({"id": P, "pos_x": 0, "pos_z": 0, "boundary": SMALL, "boundary_openings": [GATE], "base_revision": opened["revision"]}))[0],
              (200, [], [(P, "changed on the server")]))
        check("nothing is written", world.get_location_by_id(P) == stored, True)
        check("a move alone is saved", (await save({"id": P, "pos_x": 10, "pos_z": 20}))[0], (200, [P], []))
        check("and turns nothing", at(P), (10.0, 20.0, 90.0))

        print("[5] refused")
        revision = (await loaded(P))["revision"]
        stored = world.get_location_by_id(P)
        based = {"id": P, "boundary_openings": [GATE], "base_revision": revision}
        bad = {
            "only an id": {"id": P}, "only x": {"id": P, "pos_x": 1}, "only a yaw": {"id": P, "yaw_deg": 5},
            "x null": {"id": P, "pos_x": None, "pos_z": 1}, "both null": {"id": P, "pos_x": None, "pos_z": None},
            "a text": {"id": P, "pos_x": "far", "pos_z": 1}, "unplace false": {"id": P, "unplace": False},
            "unplace and a position": {"id": P, "unplace": True, "pos_x": 1, "pos_z": 1},
            "2 points": {**based, "boundary": SQUARE[:2]}, "65 points": {**based, "boundary": [[float(i), float(i * i)] for i in range(65)]},
            "one spot": {**based, "boundary": [[1, 1]] * 4}, "a text in the ring": {**based, "boundary": [*SQUARE, ["a", 1]]},
            "a boundary without a revision": {"id": P, "boundary": SMALL, "boundary_openings": [GATE]},
            "the boundary of a fenced place without its gates": {"id": P, "boundary": SMALL, "base_revision": revision},
            "gates that are no list": {**based, "boundary": SMALL, "boundary_openings": 3}, "an unknown place": {"id": "nowhere", "pos_x": 1, "pos_z": 1},
            "no object": 7,
        }
        for label, entry in bad.items():
            (code, saved, rejected), _ = await save(entry, {"id": Q, "pos_x": 100, "pos_z": 0})
            check(label, (code, saved, len(rejected), bool(rejected and rejected[0][1])), (200, [Q], 1, True))
        nan = await client.post(URL, content='{"placements": [{"id": "%s", "pos_x": NaN, "pos_z": 1}]}' % P, headers={"Content-Type": "application/json"})
        check("NaN", (nan.status_code, len((nan.json() or {}).get("rejected", []))), (200, 1))
        check("nothing is written", world.get_location_by_id(P) == stored, True)
        (code, saved, rejected), _ = await save({"id": Q, "pos_x": 101, "pos_z": 0}, {"id": Q, "pos_x": 102, "pos_z": 0})
        check("twice in one body", (code, saved, [row[0] for row in rejected], at(Q)[0]), (200, [Q], [Q], 101.0))
        check("no list", [(await client.post(URL, json=body)).status_code for body in ({}, {"placements": {}}, [])], [400, 400, 400])

        print("[6] unplace")
        point = character.get_character_pos("Kai")
        check("off the map", (await save({"id": P, "unplace": True}))[0], (200, [P], []))
        check("no position", at(P), (None, None, 0.0))
        check("the boundary and Kai's point stay", (shape(P)["boundary"], character.get_character_pos("Kai") == point), (SQUARE, True))

        print("[7] the old way")
        gone = await client.patch(f"/world/locations/{Q}/position", json={"pos_x": 5, "pos_z": 5})
        check("the route of one position", (gone.status_code in (404, 405), at(Q)[0]), (True, 101.0))

        print("[8] the gates of a boundary")
        from app.core.boundary_entry import fenced

        async def draw(ring, gates):
            result, body = await save({"id": P, "boundary": ring, "boundary_openings": gates, "base_revision": (await loaded(P))["revision"]})
            return result, body.get("gates_removed")

        def gates():
            return [(gate["edge"], gate["at"], gate["width_m"]) for gate in shape(P).get("boundary_openings") or []]

        stored_ok = (200, [P], [])
        check("the square", (await draw(SQUARE, [GATE]), gates()), ((stored_ok, 0), [(3, 0.5, 2.0)]))
        check("a triangle", (await draw(SQUARE[:3], [GATE]), "boundary_openings" in shape(P)), ((stored_ok, 1), False))
        check("is not fenced", bool(fenced(world.get_location_by_id(P))), False)
        await draw(SQUARE, [GATE])
        editor = await loaded(P)
        check("the place editor", (await edit(P, editor["revision"], map3d={**editor["map3d"], "boundary": SQUARE[:3]}), gates()), ((200, None), []))
        check("counter-clockwise", (await draw(SQUARE[::-1], [{**GATE, "edge": 0, "at": 0.25}]), shape(P)["boundary"], gates()),
              ((stored_ok, 0), SQUARE, [(2, 0.75, 2.0)]))
        check("wider than its side", (await draw([*SQUARE[:3], [-10.0, -9.0]], [GATE]), gates()), ((stored_ok, 0), [(3, 0.5, 1.0)]))
        await draw(SQUARE, [GATE])
        opened = await loaded(P)
        await edit(P, opened["revision"], map3d={**opened["map3d"], "boundary_openings": [{**GATE, "edge": 1}]})
        check("a gate changed meanwhile", (await save({"id": P, "boundary": WIDE, "boundary_openings": [GATE], "base_revision": opened["revision"]}))[0],
              (200, [], [(P, "changed on the server")]))
        check("is kept", (gates(), shape(P)["boundary"]), ([(1, 0.5, 2.0)], SQUARE))
        await client.aclose()
    tabs = ROOT / "frontend/src/tabs"
    text = "".join((tabs / name).read_text(encoding="utf-8") for name in ("map/MapTab.tsx", "map/placeDraft.ts", "world/boundaryApi.ts") if (tabs / name).exists())
    check("the map sends", ("/position`" in text, "apiPut(`/world/locations" in text, "/world/locations/placements" in text), (False, False, True))


asyncio.run(main())
print(f"\n{FAILED} FAILED" if FAILED else "\nall checks passed")
sys.exit(1 if FAILED else 0)
