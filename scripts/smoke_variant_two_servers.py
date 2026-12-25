#!/usr/bin/env python3
"""Smoke: a base and its variant, two real servers at the same time. Both are written to while the variant follows; its server is killed in a sync.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_two_servers.py [seconds of writing, default 60]

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3 and 4, acceptance points 2, 6, 8, 9, 10 and 12. Takes about three minutes: the automatics
are waited for, not called. Everything goes through HTTP with a login, the variant is created by the route of the base and started with the commands that
answers. Free ports, one temp folder, an instance without providers, and a proxy that does not exist. A database is only opened while its server is stopped.

THE WORLDS: the base of smoke_variant_sync.py (places P with ground, hall and shed, Q, R; props table, lamp). In each world one admin builds and one character,
  played by a player, stands in the hall of P with 5 coins.
a) FOR 60 SECONDS in both: the admin puts a lamp on the map (its id is noted) and moves a place (the base R, the variant Q); the player speaks a numbered line; in the
  variant the player also lays a coin down and picks it up. Meanwhile the base exports every 6 s and the variant syncs every 5 s by hand and every 30 s by itself.
  A write that was answered with 200 has to be there at the end, all others were answered with 409. The two admins move different places, so
  the variant has the base's last R, its own last Q, all lamps of the base and all of its own; the base has none of the variant's. 5 coins, wherever they are.
  Ten times a second the smoke looks which files the variant's server has open: below the base's folder only some of its export, never its database.
b) THE AUTOMATICS, with nobody writing in the base: its admin calls P "New place", puts a table into the hall and one lamp on the map. The base looks every 60 s
  and writes what it finds unchanged the second time, the variant looks every 30 s: at most 60 + 60 + 30 s, and what the steps take. The player of the variant
  goes on playing. Then that client is told "world" and "scene", the map has another locations_rev, the name and the lamp, and the scene of P, for which the old
  ETag was good until then, has a new one and one table more.
c) KILLED WHILE IT STAGES (SIGKILL, players writing): 300 new pictures are on their way. Afterwards the sync is "staging" in the database. The next start calls it "failed":
  none of the 300 is there, the world runs and is not frozen, everything acknowledged is there. The next sync brings all 300.
d) KILLED WHILE IT RENAMES: 300 others are. The database says "committed". The next start finishes it, before it answers the first request.
e) AT THE END, both servers stopped: no table of the base knows a lamp, a line or a character of the variant, nor the other way round for lines and characters. No task for a picture or a mesh was ever
  queued in either world, and no log has an error. (Without a provider the storyteller cannot answer a line; that one is expected.)
"""
import hashlib
import json
import os
import re
import signal
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_create as made  # noqa: E402

worlds, check = made.worlds, made.check
PASSWORD = "a long password 1"
PICTURES = 300


class Client:
    """Somebody who is logged in. Every request says how it was answered; no answer is 0."""

    def __init__(self, port, name, password):
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=120)
        answer = self.http.post("/auth/login", json={"username": name, "password": password})
        assert answer.status_code == 200, answer.text

    def ask(self, method, path, body=None, **more):
        try:
            return self.http.request(method, path, json=body, **more)
        except httpx.HTTPError as e:
            return httpx.Response(0, text=f"{type(e).__name__}: {e}")

    def do(self, method, path, body=None, **more):
        answer = self.ask(method, path, body, **more)
        assert answer.status_code == 200, f"{method} {path}: {answer.status_code} {answer.text[:500]}"
        return answer.json()


class Server:
    def __init__(self, root, typed, port):
        self.root, self.typed, self.port, self.starts, self.said = root, typed, port, 0, ""
        self.start()

    def start(self):
        self.starts += 1
        self.log = self.root.with_name(f"{self.root.name}-{self.starts}.log")
        begun = time.monotonic()
        self.process = made.launch(self.root, self.typed, self.log)
        with httpx.Client(trust_env=False, timeout=5) as http:
            while time.monotonic() - begun < 180 and self.process.poll() is None:
                try:
                    if http.get(f"http://127.0.0.1:{self.port}/health").status_code == 200:
                        self.seconds = time.monotonic() - begun
                        return
                except httpx.HTTPError:
                    time.sleep(0.1)
        raise SystemExit(f"{self.root.name} does not start\n{self.log.read_text()[-4000:]}")

    def stop(self, sign=signal.SIGTERM):
        if self.process.poll() is None:
            os.killpg(self.process.pid, sign)
            self.process.wait(90)
        self.said += self.log.read_text()

    def server_pid(self):
        """The process that listens; its leader may be a shell."""
        return next(pid for pid in made.group(self.process.pid) if "app.server:app" in Path(f"/proc/{pid}/cmdline").read_text() and "bash" not in Path(f"/proc/{pid}/comm").read_text())

    def password(self):
        return re.search(r"BOOTSTRAP ADMIN CREATED === username='admin' password='([^']+)'", self.log.read_text()).group(1)


class Writer(threading.Thread):
    """Does one thing again and again until it is told to stop. What was acknowledged is what counts."""

    def __init__(self, work, pause=0.25):
        super().__init__(daemon=True)
        self.work, self.pause, self.over, self.done, self.refused, self.error = work, pause, threading.Event(), [], [], ""
        self.start()

    def run(self):
        number = 0
        while not self.over.wait(self.pause):
            number += 1
            try:
                status, what = self.work(number)
            except Exception as e:  # noqa: BLE001 — the check at the end names it
                self.error = f"{type(e).__name__}: {e}"
                return
            (self.done if status == 200 else self.refused).append(what if status == 200 else status)

    def end(self):
        self.over.set()
        self.join(130)


class Listener(threading.Thread):
    """GET /events/sync, as the client keeps it open."""

    def __init__(self, client):
        super().__init__(daemon=True)
        self.client, self.heard = client, []
        self.start()

    def run(self):
        try:
            with self.client.http.stream("GET", "/events/sync", timeout=None) as stream:
                for line in stream.iter_lines():
                    if line.startswith("data: "):
                        self.heard.append((time.monotonic(), json.loads(line[6:])["topics"]))
        except httpx.HTTPError:
            pass

    def since(self, moment):
        return {topic for when, topics in self.heard if when >= moment for topic in topics}


def settle(client, name, who):
    """The admin makes a character of 30 years with a player, who takes it over in the hall with 5 coins -> the coin."""
    client.do("POST", "/characters/create", {"character_name": who, "template": "human-roleplay"})
    client.do("POST", f"/characters/{who}/profile", {"fields": {"age": "30"}})
    client.do("POST", f"/characters/{who}/place-on-map", {"location_id": "P", "current_room": worlds.HALL})
    coin = client.do("POST", "/inventory/items", {"name": f"Coin of {who}", "stackable": True, "max_stack": 99})["item"]["id"]
    client.do("POST", f"/inventory/characters/{who}", {"item_id": coin, "quantity": 5})
    client.do("POST", "/auth/users", {"username": name, "password": PASSWORD, "allowed_characters": [who]})
    return coin


def player(port, name, who):
    client = Client(port, name, PASSWORD)
    client.do("POST", "/account/switch-character", {"character_name": who})
    return client


def lamps(client, z):
    def put(number):
        answer = client.ask("POST", "/world/world-props", {"prop_id": "lamp", "x": 20.0 + number, "z": z, "yaw_deg": 0.0})
        return answer.status_code, answer.json()["world_prop"]["id"] if answer.status_code == 200 else None
    return put


def moves(client, place, z):
    def move(number):
        answer = client.ask("POST", "/world/locations/placements", {"placements": [{"id": place, "pos_x": 600.0 + number, "pos_z": z}]})
        return (200 if answer.status_code == 200 and answer.json()["saved"] else answer.status_code or -1), 600.0 + number
    return move


def speaks(client, who, tag=""):
    def say(number):
        line = f"{who} says{tag} number {number}."
        answer = client.ask("POST", "/play/say", {"content": line})
        return (200 if answer.status_code == 200 and answer.json()["ok"] else answer.status_code or -1), line
    return say


def coins(client, coin):
    def turn(number):
        return client.ask("POST", "/play/drop" if number % 2 else "/play/pickup", {"item_id": coin}).status_code, number
    return turn


def again(client, path, what):
    """An admin who presses a button again and again."""
    def press(number):
        answer = client.ask("POST", path, {})
        return answer.status_code, answer.json()[what] if answer.status_code == 200 else None
    return press


def wait(condition, seconds, step=0.25):
    """Seconds until it is true, None when it never was."""
    begun = time.monotonic()
    while time.monotonic() - begun < seconds:
        if condition():
            return time.monotonic() - begun
        time.sleep(step)
    return None


def pictures(base, generation):
    """300 new files of 400 kB -> name: hash. Each has its prompt: a start clears away pictures nothing in the world names."""
    out = {}
    for number in range(PICTURES):
        name = f"g{generation}-{number:03}.png"
        out[name] = hashlib.sha256(worlds.put(base, f"world_gallery/P/{name}", os.urandom(1000) * 400).read_bytes()).hexdigest()
    prompts = base / "world_gallery/P/prompts.json"
    prompts.write_text(json.dumps({**json.loads(prompts.read_text()), **{name: "a house" for name in out}}))
    return out


def there(root, names):
    return sum((root / "world_gallery/P" / name).is_file() for name in names)


def asleep(root):
    """The last sync, of a world whose server is dead. The copy leaves the database as the next start finds it."""
    with tempfile.TemporaryDirectory(dir=root.parent) as folder:
        for path in root.glob("world.db*"):
            worlds.shutil.copy(path, folder)
        return made.rows(Path(folder), "SELECT id, status FROM variant_syncs ORDER BY id DESC LIMIT 1")[0]


def everything(root):
    """All text of a stopped world's database."""
    conn = sqlite3.connect(root / "world.db")
    try:
        return "\n".join(line for line in conn.iterdump())
    finally:
        conn.close()


def main():
    seconds = float(sys.argv[1]) if sys.argv[1:] else 60.0
    with tempfile.TemporaryDirectory(prefix="variant-two-") as folder:
        folder = Path(folder)
        (folder / "clips").mkdir()
        instance = folder / "instance"
        instance.mkdir(mode=0o700)
        (instance / "config.json").write_text(json.dumps({**made.INSTANCE, "image_generation": {**made.INSTANCE["image_generation"], "u2net_home": str(folder / "u2net")},
                                                          "server": {"world_admin_tick_interval_seconds": 10}}))
        os.environ["INSTANCE_DIR"] = str(instance)
        home, winter, servers, writers = folder / "base", folder / "winter", [], []
        home.mkdir()
        made.run(home, "make_base")
        try:
            whole(folder, home, winter, seconds, servers, writers)
        finally:
            for writer in writers:
                writer.over.set()
            for server in servers:
                if server.process.poll() is None:
                    server.stop(signal.SIGKILL)
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


def open_files(server):
    """What the server's process has open now, by real path."""
    found = set()
    for fd in Path(f"/proc/{server.server_pid()}/fd").iterdir():
        try:
            found.add(os.path.realpath(os.readlink(fd)))
        except OSError:     # closed meanwhile
            pass
    return found


def whole(folder, home, winter, seconds, servers, writers):
    def write(work, pause=0.25):
        writers.append(Writer(work, pause))
        return writers[-1]

    print("two servers")
    port, other = made.free_port(), made.free_port()
    base = Server(home, made.run(home, "commands", port, os.environ["INSTANCE_DIR"]), port)
    servers.append(base)
    admin = Client(port, "admin", base.password())
    answer = admin.do("POST", "/admin/variant/create", {"name": "Winter", "target": str(winter), "port": other})
    variant = Server(winter, answer["commands"], other)
    servers.append(variant)
    mine = Client(other, "admin", variant.password())
    settle(admin, "demo-anna", "Anna")
    coin = settle(mine, "demo-berta", "Berta")
    anna, berta = player(port, "demo-anna", "Anna"), player(other, "demo-berta", "Berta")
    check("two logins, two characters", (anna.do("GET", "/play/self")["avatar"], berta.do("GET", "/play/self")["avatar"]), ("Anna", "Berta"))

    print(f"a) {seconds:.0f} seconds of writing")
    base_lamps, base_moves, base_lines = write(lamps(admin, 20.0)), write(moves(admin, "R", 50.0)), write(speaks(anna, "Anna"))
    own_lamps, own_moves, own_lines, own_coins = write(lamps(mine, -20.0)), write(moves(mine, "Q", -50.0)), write(speaks(berta, "Berta")), write(coins(berta, coin), 0.1)
    exports, syncs = write(again(admin, "/admin/build-export", "number"), 6.0), write(again(mine, "/admin/variant/sync", "written"), 5.0)
    seen, looks, until = set(), 0, time.monotonic() + seconds
    while time.monotonic() < until:
        seen |= open_files(variant)
        looks += 1
        time.sleep(0.1)
    check("a) while both are written to the variant's server opens its own database, and of the base nothing but the export",
          (looks > 5 * seconds, str(winter / "world.db") in seen, [p for p in seen if p.startswith(f"{home}/") and not p.startswith(f"{home}/build_export/")]), (True, True, []))
    for writer in writers:
        writer.end()
    number = admin.do("POST", "/admin/build-export", {})["number"]
    mine.do("POST", "/admin/variant/sync", {})
    told = {name: (len(w.done), sorted(set(w.refused)), w.error) for name, w in (("lamps of the base", base_lamps), ("moves there", base_moves), ("lines there", base_lines),
            ("lamps of the variant", own_lamps), ("moves here", own_moves), ("lines here", own_lines), ("coins", own_coins), ("exports", exports), ("syncs", syncs))}
    for name, said in told.items():
        print(f"      {name}: {said[0]} acknowledged{', refused with ' + str(said[1]) if said[1] else ''}")
        check(f"a) {name}: some were written, and nothing but 'not now' was refused", (said[0] > 0, set(said[1]) <= {409}, said[2]), (True, True, ""))
    check("a) more than one export and more than one sync that wrote", (len(set(exports.done)) > 1, sum(syncs.done) > 1), (True, True))
    state = mine.do("GET", "/admin/variant")
    check("a) the variant stands at the newest export", (state["number"], state["error"]), (number, ""))

    def on_map(client):
        payload = client.do("GET", "/play/worldmap", params={"all": 1})
        return payload, {p["id"] for p in payload["world_props"]}, {p["id"]: p for p in client.do("GET", "/world/locations")["locations"]}
    _, base_props, base_places = on_map(admin)
    _, props, places = on_map(mine)
    check("a) the lamps of the base are in the base", set(base_lamps.done) - base_props, set())
    check("a) and in the variant", set(base_lamps.done) - props, set())
    check("a) the variant's own as well, and none of them in the base", (set(own_lamps.done) - props, set(own_lamps.done) & base_props), (set(), set()))
    check("a) the places", (base_places["R"]["pos_x"], places["R"]["pos_x"], places["Q"]["pos_x"], base_places["Q"]["pos_x"]), (base_moves.done[-1], base_moves.done[-1], own_moves.done[-1], 100.0))

    print("b) the automatics")
    listener = Listener(berta)
    map_before = berta.do("GET", "/play/worldmap")
    scene = berta.ask("GET", "/play/locations/P/scene")
    tag = {"If-None-Match": scene.headers["etag"]}
    check("b) the old tag is good", (scene.status_code, berta.ask("GET", "/play/locations/P/scene", headers=tag).status_code), (200, 304))
    lines, turns = write(speaks(berta, "Berta", " once more")), write(coins(berta, coin), 0.1)
    if len(own_coins.done) % 2:     # one still lies there: the turns begin with laying down
        turns.work = coins(berta, coin)
    place = admin.do("GET", "/world/locations")["locations"]
    place = next(p for p in place if p["id"] == "P")
    place["name"] = "New place"
    next(r for r in place["rooms"] if r["id"] == worlds.HALL)["layout"]["props"].append(worlds.placed("t9", "table", (2, 3)))
    admin.do("PUT", "/world/locations/P", {**place, "base_revision": place["revision"]})
    late = admin.do("POST", "/world/world-props", {"prop_id": "lamp", "x": 10.0, "z": 10.0, "yaw_deg": 0.0})["world_prop"]["id"]
    changed = time.monotonic()
    exported = wait(lambda: admin.do("GET", "/admin/build-export")["number"] != number, 200)
    followed = wait(lambda: mine.do("GET", "/admin/variant")["number"] != number, 100)
    check("b) both by themselves", (exported is not None, followed is not None), (True, True))
    print(f"      exported after {exported or 0:.0f} s, followed {followed or 0:.0f} s later")
    wait(lambda: listener.since(changed) >= {"world", "scene"}, 10)
    lines.end(), turns.end()
    check("b) the client is told", listener.since(changed) >= {"world", "scene"} or listener.since(changed))
    map_after = berta.do("GET", "/play/worldmap")
    check("b) its map", (map_after["locations_rev"] != map_before["locations_rev"], [p["name"] for p in map_after["locations"] if p["id"] == "P"], late in {p["id"] for p in map_after["world_props"]}),
          (True, ["New place"], True))
    after = berta.ask("GET", "/play/locations/P/scene", headers=tag)

    def tables(answer):
        return sum(model.get("role") == "prop" and model.get("id") == "table" for model in answer.json()["models"])
    check("b) its scene", (after.status_code, after.headers.get("etag") != scene.headers["etag"], tables(after) - tables(scene)), (200, True, 1))
    check("b) who played meanwhile was never refused with anything but 'not now'", (len(lines.done) > 0, len(turns.done) > 0, set(lines.refused + turns.refused) <= {409}, lines.error + turns.error), (True, True, True, ""))
    said = {"base": list(base_lines.done), "variant": own_lines.done + lines.done}
    built = set(own_lamps.done)

    def killed(generation, seen, label):
        """New pictures, a sync of them, and SIGKILL as soon as ``seen`` is true, with a player speaking and an admin building."""
        new = pictures(home, generation)
        admin.do("POST", "/admin/build-export", {})
        speaking, building = write(speaks(berta, "Berta", f" in {label}"), 0.02), write(lamps(mine, -30.0 - generation), 0.05)
        syncing = threading.Thread(target=lambda: Client(other, "admin", variant.password()).ask("POST", "/admin/variant/sync", {}), daemon=True)
        syncing.start()
        reached = wait(lambda: seen(new), 60, 0.0005)
        variant.stop(signal.SIGKILL)
        for writer in (speaking, building):
            writer.over.set()
        for thread in (speaking, building, syncing):
            thread.join(130)
        said["variant"] += speaking.done
        built.update(building.done)
        check(f"{label}) it was killed at work", reached is not None)
        return new, asleep(winter)

    password = variant.password()
    variant.password = lambda: password      # the next logs do not have it

    print("c) killed while it stages")
    staging = winter / ".variant/staging"
    new, (sync_id, status) = killed(1, lambda new: staging.is_dir() and sum(1 for _ in staging.rglob("g1-*.png")) > 5, "c")
    check("c) the database", (status, there(winter, new)), ("staging", 0))
    variant.start()
    mine = Client(other, "admin", password)
    state = mine.do("GET", "/admin/variant")
    check("c) the next start: the old world", (state["last_sync"]["status"], there(winter, new), mine.do("GET", "/world/freeze-status")["frozen"]), ("failed", 0, False))
    berta = Client(other, "demo-berta", PASSWORD)
    check("c) what was acknowledged before", built - on_map(mine)[1], set())
    check("c) somebody plays on", berta.do("POST", "/play/say", {"content": "Berta is still here."})["ok"], True)
    mine.do("POST", "/admin/variant/sync", {})
    check("c) the next sync", {n: worlds.meaning(winter, f"world_gallery/P/{n}") for n in new}, new)

    print("d) killed while it renames")
    new, (sync_id, status) = killed(2, lambda new: there(winter, list(new)[:1]) or there(winter, new), "d")
    print(f"      the sync was {status}, {there(winter, new)} of {PICTURES} pictures were in place")
    check("d) the database", status, "committed")
    variant.start()
    arrived = {n: worlds.meaning(winter, f"world_gallery/P/{n}") for n in new if there(winter, [n])}
    mine = Client(other, "admin", password)
    state = mine.do("GET", "/admin/variant")
    check("d) the next start: the new world", (sum(arrived.get(n) != new[n] for n in new), state["last_sync"]["status"], state["unfinished"], mine.do("GET", "/world/freeze-status")["frozen"]), (0, "done", False, False))
    check("d) what was acknowledged before", built - on_map(mine)[1], set())

    print("e) both are stopped")
    held_open = open_files(variant)
    check("e) the variant's server has its own database open, and nothing of the base",
          (str(winter / "world.db") in held_open, [path for path in held_open if path.startswith(f"{home}/")]), (True, []))
    for server in servers:
        server.stop()
        lines_of = {(who, text) for who, text in made.rows(server.root, "SELECT speaker, content FROM utterances")}
        name, who = ("variant", "Berta") if server is variant else ("base", "Anna")
        check(f"e) {name}: every line that was acknowledged", {line for line in said[name] if (who, line) not in lines_of}, set())
        check(f"e) {name}: the database is sound", made.rows(server.root, "PRAGMA integrity_check"), [("ok",)])
        tasks = sqlite3.connect(server.root / "task_queue.db")
        kinds = [kind for kind, in tasks.execute("SELECT DISTINCT task_type FROM tasks").fetchall()]
        tasks.close()
        check(f"e) {name}: no job", [k for k in kinds if re.search("image|mesh|video|model|anim", k)], [])
        errors = {line.split(" ERROR ")[-1][:200] for line in server.said.splitlines() if " ERROR " in line or " CRITICAL " in line}
        check(f"e) {name}: no error in the log, but that nobody tells what the lines lead to", sorted(e for e in errors if "no LLM available" not in e), [])
    in_rooms = sum(entry.get("quantity", 1) for meta, in made.rows(winter, "SELECT meta FROM rooms") for entry in json.loads(meta).get("items") or [] if entry["item_id"] == coin)
    held = sum(n for n, in made.rows(winter, f"SELECT quantity FROM inventory_items WHERE item_id='{coin}'"))
    print(f"      coins: {held} held, {in_rooms} lying")
    check("e) five coins", held + in_rooms, 5)
    of_base, of_variant = everything(home), everything(winter)
    check("e) the base knows nothing of the variant", [x for x in ("Berta", "Winter", str(winter), *built) if x in of_base], [])
    check("e) nor in its folder", [p.name for p in home.rglob("*.json") if "Berta" in (text := p.read_text(errors="replace")) or str(winter) in text], [])
    check("e) the variant knows no character of the base and none of the lines", "Anna" in of_variant, False)
    print(f"      (seconds to /health: {base.seconds:.1f}, {variant.seconds:.1f})")


if __name__ == "__main__":
    sys.exit(main())
