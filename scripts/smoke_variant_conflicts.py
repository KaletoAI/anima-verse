#!/usr/bin/env python3
"""Smoke: every case of a conflict between a base and its variant, brought about by a real sync and resolved both ways over the routes of the page.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_conflicts.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 5, and point 5 of the requirement: a table of five cases, each caused once and resolved once.
Base and variant as in smoke_variant_sync.py: every step in a process of its own, the routes behind the real auth gate, no server.

THE BASE. Rule r1 "be kind". Table and lamp are 1 x 1 x 1 m. Place P: hall 6 x 4 m with table t1 at (1, 1); den 4 x 4; shed, attic 3 x 3; barn 4 x 4. No two
rooms touch. THE VARIANT, then THE BASE, and one sync that brings all of it:

  case                                  the variant                     the base                       what the page says
  1 both changed the same field         r1 "be bold"                    r1 "be calm"                   conflict, "both changed", with all three texts
  2 deleted there, own version here     the shed is "Our shed"          deletes the shed               conflict on the shed, "deleted in base"
  3 an addition is in a wall now        lamp d9 in the den at (3, 2)    den 3 m wide, not 4: the lamp  position, "outside room", about nothing else
                                                                        is at x 2.5..3.5, 0.5 m2 out
  4 the room of an addition is deleted  lamp a9 in the attic            deletes the attic              parked, from "Attic"; the attic is gone, no conflict
  5 something new in an addition        lamp h9 in the hall at (3, 2)   table n1 at (3.5, 2): x 3..4   position, "overlaps", about n1
                                                                        and 2.5..3.5 share 0.5 m2

Until somebody decides, nothing of the variant has changed: "be bold", "Our shed", d9 and h9 where they were.

KEEP THE VARIANT. A decision for 1 and 2, the hint dismissed for 3 and 5, a9 set down in the barn: its middle is (2, 2). The next sync writes, because the
  decisions are part of it. Then: "be bold"; "Our shed" is there; d9 and h9 where they were; a9 in the barn. An own version (r1), only here: shed, a9, d9, h9.
TAKE THE BASE. A decision for 1 and 2, the list "only here" for 3 and 5, a9 deleted. Then: "be calm", no shed, no lamp of its own anywhere; no own version, nothing only here.
BOTH: no conflict, no hint, nothing parked; the numbers of GET /admin/variant say so too. A second sync writes nothing and changes nothing.

AGAIN, in the world that kept: the base changes something that has nothing to do with it (the barn's name): nothing comes back. It says "be quiet" and moves n1 by
0.1 m: the conflict about r1 is back with "be calm" as what the base said before, and so is the hint about h9; not that about d9, nor the shed.
NOTHING HAPPENS TO THE BASE: its tables and files are the same after the variant's steps.
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

check, placed = worlds.check, worlds.placed
URL = "/admin/variant"


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def room(ident, x, w, d, *props):
    return {"id": ident, "name": ident.title(), "layout": {"x": x, "y": 0, "w": w, "d": d, "props": list(props)}}


def make_town(root, more=""):
    from app.core import props
    from app.models import rules
    for name in ("table", "lamp"):
        props.create_prop(name=name.title(), prop_id=name, width_m=1.0, depth_m=1.0, height_m=1.0)
        worlds.give_model(root, name, name)
    if more:
        worlds.lamp_variants(root, "1", "2")
    assert worlds.save({"id": "P", "name": "Place", "pos_x": 0.0, "pos_z": 0.0, "rooms": [
        {"id": "__ground__", "name": ""}, room("hall", 0, 6, 4, placed("t1", "table")), room("den", 10, 4, 4), room("shed", 20, 3, 3), room("attic", 30, 3, 3), room("barn", 40, 4, 4)]})
    rules.add_rule({"id": "r1", "type": "custom", "text": "be kind", "category": "world"})
    edit(lambda rooms: rooms)
    return worlds.write_export(root)


def edit(change):
    """As the editor saves it. ``change`` gets the rooms of P by id and gives back those that stay."""
    from app.core import world_ops
    from app.models import world
    world_ops.update_location_with_extras("P", {"rooms": list(change({r["id"]: r for r in world.get_location_by_id("P")["rooms"]}).values())})


def set_rule(text, **more):
    from app.models import rules
    rules.update_rule("r1", {"text": text, "message": "", **more})      # else the old text comes along as the message


def own(root, more=""):
    """``more``, for smoke_variant_browser.mjs: the category of the rule too, and a second lamp in the attic and the table t1 shows the lamp's second variant."""
    set_rule("be bold", **({"category": "house"} if more else {}))

    def change(rooms):
        rooms["shed"]["name"] = "Our shed"
        for name, lamp in (("den", placed("d9", "lamp", (3, 2))), ("attic", placed("a9", "lamp")), ("hall", placed("h9", "lamp", (3, 2)))):
            rooms[name]["layout"].setdefault("props", []).append(lamp)
        if more:
            rooms["attic"]["layout"]["props"].append(placed("a8", "lamp", (2, 2)))
            rooms["hall"]["layout"]["props"][0].update(prop_id="lamp", variant=1)
        return rooms
    edit(change)


def rebuild(root, more=""):
    """``more``: the category too, and the lamp's second variant is switched off."""
    set_rule("be calm", **({"category": "yard"} if more else {}))
    if more:
        path = root / "props/lamp/sidecar.json"
        path.write_text(path.read_text().replace('"stem": "model-v2", "active": true', '"stem": "model-v2", "active": false'))

    def change(rooms):
        rooms["den"]["layout"]["w"] = 3
        rooms["hall"]["layout"]["props"].append(placed("n1", "table", (3.5, 2)))
        return {ident: r for ident, r in rooms.items() if ident not in ("shed", "attic")}
    edit(change)
    return worlds.write_export(root)


def rename_barn(root):
    def change(rooms):
        rooms["barn"]["name"] = "Old barn"
        return rooms
    edit(change)
    return worlds.write_export(root)


def rebuild_again(root):
    set_rule("be quiet")

    def change(rooms):
        next(p for p in rooms["hall"]["layout"]["props"] if p["id"] == "n1")["at"] = [3.6, 2]
        return rooms
    edit(change)
    return worlds.write_export(root)


def as_it_stands():
    """What this is about: the rule, the rooms with their names, the variant's lamps with their room and spot."""
    from app.models import rules, world
    rooms = [r for r in world.get_location_by_id("P")["rooms"] if r["id"] != "__ground__"]
    return {"rule": next(r["text"] for r in rules.load_rules() if r["id"] == "r1"), "rooms": {r["id"]: r["name"] for r in rooms},
            "lamps": {p["id"]: [r["id"], p["at"]] for r in rooms for p in (r.get("layout") or {}).get("props") or () if p["prop_id"] == "lamp"}}


class Page:
    """What an admin does on the page, as the page does it."""

    def __init__(self):
        from smoke_variant_routes import clients
        self.admin = clients()[2]

    async def ask(self, method, path, body=None, **params):
        answer = await self.admin.request(method, URL + path, json=body, params=params)
        assert answer.status_code == 200, (path, answer.status_code, answer.text)
        return answer.json()

    async def lists(self):
        """List -> its rows."""
        look = await self.ask("POST", "/preview", {})
        return {change: (await self.ask("GET", "/rows", token=look["token"], change=change))["rows"] for change in ("conflict", "position", "own", "only_here", "parked")}

    async def stands(self):
        """Everything, short enough to compare."""
        lists, state, parked = await self.lists(), await self.ask("GET", ""), await self.ask("GET", "/parked")
        return {
            "conflict": sorted([r["id"], [[v["field"], v["base"], v["new"], v["variant"], v["reason"]] for v in r["values"] if v["reason"]]] for r in lists["conflict"]),
            "position": sorted([r["id"], r["what"], r["other"] and r["other"]["id"]] for r in lists["position"]),
            "own": sorted([r["id"], *(v["field"] for v in r["values"])] for r in lists["own"]), "only_here": sorted(r["id"] for r in lists["only_here"]),
            "parked": [[p["name"], *p["inside"]] for p in parked["parked"]], "parked_number": state["parked"], **as_it_stands()}


def in_page(work):
    called = worlds.no_jobs()
    out = asyncio.run(work(Page()))
    assert not called, called
    return out


def first_sync(root):
    async def go(page):
        await page.ask("POST", "/sync", {"decisions": []})
        return await page.stands()
    return in_page(go)


def resolve(root, take):
    """All five cases, ``take`` "variant" or "base"; then the sync that carries it out, and one more."""
    async def go(page):
        lists = await page.lists()
        decisions = [{"change": "conflict", "kind": r["kind"], "id": r["id"], "take": take, "mark": r["mark"]} for r in lists["conflict"]]
        waiting = await page.ask("GET", "/parked")
        for row in lists["position"]:
            if take == "base":
                decisions.append({"change": "only_here", "kind": row["kind"], "id": row["id"], "take": "base", "mark": row["only_here_mark"]})
            else:
                await page.ask("POST", "/hints/dismiss", {**{k: row[k] for k in ("kind", "id", "what", "mark")}, "other": row["other"] and {k: row["other"][k] for k in ("kind", "id")}})
        for one in waiting["parked"]:
            if take == "base":
                await page.ask("DELETE", f"/parked/{one['id']}")
            else:
                spot = next(s for s in waiting["rooms"] if s["room_name"] == "Barn")
                await page.ask("POST", f"/parked/{one['id']}/place", {"place": spot["place"], "room": spot["room"]})
        said = [await page.ask("POST", "/sync", {"decisions": decisions}), await page.ask("POST", "/sync", {"decisions": []})]
        return {"written": [s["written"] for s in said], "open": said[0]["open"], "decisions": len(decisions), "stands": await page.stands()}
    return in_page(go)


ROLES = {**worlds.ROLES, **{f.__name__: f for f in (make_town, own, rebuild, rename_barn, rebuild_again, first_sync, resolve)}}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args):
    return worlds.run(root, role, *map(str, args), script=__file__)


def the_world(folder):
    base = folder / "base"
    base.mkdir()
    run(base, "make_town")
    mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
    run(mine, "fill"), run(mine, "own"), run(base, "rebuild")
    before = worlds.files(base), worlds.tables(base)

    print("the sync")
    lamps = {"d9": ["den", [3, 2]], "h9": ["hall", [3, 2]]}
    now = run(mine, "first_sync")
    check("1 both changed the same field", [c for c in now["conflict"] if c[0] == "r1"], [["r1", [["text", "be kind", "be calm", "be bold", "both changed"]]]])
    check("2 deleted in the base, an own version here", [[c[0], [[v[0], v[4]] for v in c[1]]] for c in now["conflict"] if c[0] != "r1"], [["P/shed", [["", "deleted in base"]]]])
    check("3 in a wall, and 5 in something new", now["position"], [["P/den/d9", "outside room", None], ["P/hall/h9", "overlaps", "P/hall/n1"]])
    check("4 its room is gone", (now["parked"], now["parked_number"]), ([["Lamp", "Place", "Attic"]], 1))
    check("nothing of the variant has changed", (now["rule"], now["rooms"], now["lamps"]),
          ("be bold", {"hall": "Hall", "den": "Den", "shed": "Our shed", "barn": "Barn"}, lamps))

    kept, taken = worlds.copy_world(mine, "kept"), worlds.copy_world(mine, "taken")
    nothing = {"conflict": [], "position": [], "parked": [], "parked_number": 0}
    print("keep the variant")
    out = run(kept, "resolve", "variant")
    check("decided twice, and carried out; a second sync writes nothing", (out["decisions"], out["open"], out["written"]), (2, [], [True, False]))
    mine_now = {"rule": "be bold", "rooms": now["rooms"], "lamps": {**lamps, "a9": ["barn", [2.0, 2.0]]}, "own": [["r1", "text"]],
                "only_here": ["P/barn/a9", "P/den/d9", "P/hall/h9", "P/shed"]}
    check("all five are settled", out["stands"], {**nothing, **mine_now})

    print("take the base")
    out = run(taken, "resolve", "base")
    check("decided four times, and carried out; a second sync writes nothing", (out["decisions"], out["open"], out["written"]), (4, [], [True, False]))
    check("all five are settled", out["stands"], {**nothing, "rule": "be calm", "rooms": {"hall": "Hall", "den": "Den", "barn": "Barn"}, "lamps": {}, "own": [], "only_here": []})
    check("the base is as it was", (worlds.files(base), worlds.tables(base)) == before)

    print("the base changes again")
    run(base, "rename_barn")
    check("something else: nothing comes back", run(kept, "first_sync"), {**nothing, **mine_now, "rooms": {**now["rooms"], "barn": "Old barn"}})
    run(base, "rebuild_again")
    again = run(kept, "first_sync")
    check("the same things: both come back", (again["conflict"], again["position"]),
          ([["r1", [["text", "be calm", "be quiet", "be bold", "both changed"]]]], [["P/hall/h9", "overlaps", "P/hall/n1"]]))
    check("and nothing has moved", (again["rule"], again["lamps"], again["parked"]), ("be bold", mine_now["lamps"], []))


def main():
    with tempfile.TemporaryDirectory(prefix="variant-conflicts-") as folder:
        the_world(Path(folder))
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root, name = Path(sys.argv[2]), sys.argv[3]
        from app.core import paths
        paths.init(world_root)
        worlds.open_world(world_root)
        answer = ROLES[name](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
