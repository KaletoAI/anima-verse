#!/usr/bin/env python3
"""Smoke: the 13 acceptance points of the world variants in their order, over the routes of a base and its variant.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_acceptance.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, "Prüfung", and the points of its requirement, quoted here in short. Each world is the whole server
in a process of its own, without its background services, behind its real gate; an admin logs in and does everything over HTTP. World Dev starts over its route, with
a model that says fixed replies. The ticks the services would make (build_export.tick, variant_sync.tick) are called. Takes about three minutes, most of them for the points with a smoke of their own.

THE BASE: worlds.make_base() (places P with hall and shed, Q, R; props table and lamp; item key; rule r1; a picture) and the screen W1 at (20, 5) that says OPEN. Anna, 30, stands in its hall with
5 coins, has said something and remembers something.

 1 "Bauzustand gleich, kein Spielstand, keine Figuren." Created over the route. Every unit of the base is in the variant with the same value and the other way round, but for the coin, which only Anna has.
   Of the tables of play and characters only the login of the admin has rows; in the base people, chats, memories and inventories have some.
 2 "Per World Dev und im Game-Admin bauen (Haus, Raum, Prop, Zone, Zug): alles erscheint mit gleicher ID." Both ways each: a building, a room with a table, a lamp on the map, an atmosphere zone, a viaduct with a train.
   By hand, the new rows over HTTP: buildings 2 and lamps 2 (4 world props), rooms 2 with one table each and the ground of the new place, zones 2, viaducts 2, trains 2. An open run is in no export (409). The first tick after Accept writes; what an
   admin built is written on the second. Each time the next tick of the variant brings it. Afterwards the units of both worlds are the same.
 3 "Frames in der Variante tauschen, danach in der Basis verschieben. Neue Position, eigener Inhalt." World Dev of the variant lets W1 say SHUT ("· own version"); the base hangs it at (40, 5), turned by 90.
   The variant has both and still its own model, and no conflict; the base says OPEN.
 4 "C3 nur in der Variante bauen, zweimal abgleichen: C3 bleibt." A stall with a counter and a lamp on it, built by the admin; the base changes something twice; two syncs that write. C3 reads the same, letter by letter.
 5 "Jeden Konfliktfall einmal auslösen und auflösen": scripts/smoke_variant_conflicts.py.
 6 "Chats, Erinnerungen, Spielzeit vor und nach dem Abgleich: gleich." Berta, 30, in the variant's hall with 5 coins, a line and a memory. In a frozen world the game time is the same to the second and every row of
   play and characters too. In a running one the rows are the same, and the clock went on by no more than the time that passed (it stands during the sync). Left out of the rows of the
   running one, for a sync stops and starts the clocks: game_time.anchor_real, .anchor_game, .factor, .anchors_frozen, .alive_real and motion_clock.anchor_real, .anchor_s, .anchors_frozen; the factor is what multiplies the time above.
   The memories of Anna and Berta are written by a function (memory.add_memory): no route does it.
 7 "Figuren": scripts/smoke_variant_acceptance_characters.py. Here only: Anna never came.
 8 "Basis vor und nach allen Schritten unverändert, abgesehen vom Bauabzug. Bauabzug und Exporte enthalten nichts aus der Variante." Every row, every file with its time. The base is looked at before each step of its own and
   must be what its last own step left; the look after the step is the next measure. So no step of the variant can hide in one of the base. Not looked at as files: build_export/ (searched below), world.db with -wal and -shm (its rows
   are), task_queue.db with -wal and -shm, logs/ and .cache/.
   No file of the export, no row of the base, no exported place or prop knows Winter, its folder, SHUT, the stall or Berta. The same search finds all of them in the variant.
 9 "Beide Server laufen gleichzeitig, kein verlorener Schreibvorgang": scripts/smoke_variant_two_servers.py, with real servers.
10 "Abbruch mitten im Abgleich": scripts/smoke_variant_crash.py at every step, and the two servers above with SIGKILL.
11 "Zweiter Abgleich ohne Änderung schreibt nichts." By the button and by the tick: no row and no file of the variant changed, .variant included.
12 "Der Abgleich löst keinen Bild- oder Modellauftrag aus." Media are switched on; every function that starts a job is replaced and notes the call: none, and no new task in the queue, in all syncs above.
13 "Hollerbrunn ohne Variante: unverändert." That world is not here; a world without variant.json and without an export stands for it. Both ticks say "off" and change no row and no file; no folder of an export or of a variant
   appears, also after building; GET /admin/variant says no and the rest is 422; World Dev does not know the tools. That its prompt is the same byte by byte: scripts/smoke_world_dev_roles.py.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402
import smoke_variant_two_servers as two  # noqa: E402

check = worlds.check
PASSWORD = "a long password 1"
INSTANCE = {"providers": [], "llm_routing": [], "image_generation": {"backends": []}, "tts": {"enabled": False}, "embedding": {"backend": "external"}}
VIADUCT = {"deck_height_m": 6, "width_m": 5, "pillar_spacing_m": 20, "pillar_size_m": 1}
TRAIN = {"interval_s": 60, "length_cars": 2, "speed_mps": 15}
HOUSE = {"footprint": [12, 10], "storeys": 3, "style": "beton_neon"}
OWN_SMOKES = {5: "smoke_variant_conflicts.py", 7: "smoke_variant_acceptance_characters.py", 9: "smoke_variant_two_servers.py", 10: "smoke_variant_crash.py", 13: "smoke_world_dev_roles.py"}


# --- inside a world: one process, asked line by line --------------------------------------------------------------------

REPLIES, CALLED, ALLOWED = [], [], []


def known(value):
    """In the arguments of a tool "@Mill" is the id of that place, "@Mill/Loft" of its room, "@viaduct" of the one viaduct."""
    from app.models import scenery, world
    if isinstance(value, dict):
        return {key: known(one) for key, one in value.items()}
    if isinstance(value, list):
        return [known(one) for one in value]
    if not isinstance(value, str) or not value.startswith("@"):
        return value
    if value == "@viaduct":
        return next(row["id"] for row in scenery.list_scenery() if row["kind"] == "viaduct")
    name, _, room = value[1:].partition("/")
    place = next(one for one in world.list_locations() if one["name"] == name)
    return next(one["id"] for one in place["rooms"] if one.get("name") == room) if room else place["id"]


def model_says(root, calls):
    """What the model of the next run replies, one tool call per step."""
    def call(tool, args):
        return lambda: f'<tool name="{tool}">{json.dumps(known(args))}</tool>'
    REPLIES[:] = [*(call(*one) for one in calls), "Done."]


def rows_of(sides):
    from app.core import world_partition as partition
    from app.core.db import get_connection
    conn = get_connection()
    names = [n for n, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    return {n: sorted(repr(tuple(row)) for row in conn.execute(f'SELECT * FROM "{n}"').fetchall()) for n in names if not sides or partition.side_of_table(n) in sides}


def look(root):
    """Every row and every file, but for the export of a base."""
    left_out = ("build_export", "world.db", "world.db-wal", "world.db-shm", "logs", ".cache", "task_queue.db", "task_queue.db-wal", "task_queue.db-shm")
    return {"rows": rows_of(()), "files": worlds.files(root, left_out)}


def play(root):
    """The rows of play and characters without the sync's own, and what play keeps in world_kv."""
    from app.core import world_partition as partition
    from app.core.db import get_connection
    kv = get_connection().execute("SELECT key, value FROM world_kv ORDER BY key").fetchall()
    return {**{name: rows for name, rows in rows_of((partition.PLAY, partition.CHARACTER)).items() if not name.startswith("variant_") and name != "world_kv"},
            "world_kv": [[key, value] for key, value in kv if partition.side_of_kv(key) == partition.PLAY and not key.startswith("variant.")]}


def units(root):
    from app.core.db import get_connection
    from app.core.variant_plan import current
    return {json.dumps(unit): json.dumps(value, sort_keys=True, default=str) for unit, value in current(get_connection(), root).items()}


def remembers(root, who, text):
    """No route writes a memory; the talk of a character does."""
    from app.models import memory
    return bool(memory.add_memory(who, text))


def tick(root):
    from app.core import build_export, variant_sync
    return [build_export.tick(), variant_sync.tick()]


def no_jobs(root):
    """From here on every job that starts is noted, an expression picture as well."""
    from app.core import expression_regen
    from smoke_variant_characters import no_jobs as noted
    expression_regen._allowed = ALLOWED.pop()
    CALLED.append(noted())


def jobs(root):
    """What was started since no_jobs(): [the calls, the tasks in the queue]."""
    from app.core.task_queue import get_task_queue
    with get_task_queue()._connect() as conn:
        return [CALLED[0], conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]]


def serve(root, instance):
    """The whole server without its lifespan, and with a model of World Dev that says REPLIES."""
    from contextlib import asynccontextmanager
    os.environ["STORAGE_DIR"] = str(root)           # app.server reads both
    os.environ["INSTANCE_DIR"] = str(instance)
    from fastapi.testclient import TestClient
    from app.core import building_props, expression_regen, users, world_dev_agent
    from app.core.llm_client import LLMChunk
    from app.server import app

    def hull(*args, **more):
        """The rough box is the building: no Blender here."""
        if CALLED:
            CALLED[0].append("building_props.request_full")
        return []
    building_props.request_full = hull
    # Whoever is put somewhere gets an expression picture 10 s later; no backend is there to make it, so a run slow enough
    # to see it had an error in its log. None is due before no_jobs().
    ALLOWED.append(expression_regen._allowed)
    expression_regen._allowed = lambda *_: False

    class Model:
        async def astream(self, messages):
            reply = REPLIES.pop(0)
            yield LLMChunk(content=reply() if callable(reply) else reply)

    async def active(model):
        return ""

    @asynccontextmanager
    async def nothing_else(app):
        yield
    world_dev_agent._chat_active, world_dev_agent._chat_done = active, lambda task_id: None
    world_dev_agent.get_run_manager().llm_factory = lambda model, provider, max_tokens: (Model(), None)
    app.router.lifespan_context = nothing_else
    if not users.get_user_by_username("demo-admin"):
        users.create_user("demo-admin", PASSWORD, role=users.ROLE_ADMIN)
    with TestClient(app, raise_server_exceptions=False) as http:
        def ask(root, method, path, body, params, cookies):
            http.cookies.clear()
            answer = http.request(method, path, json=body, params=params, headers={"Cookie": cookies} if cookies else {})
            is_json = answer.headers.get("content-type", "").startswith("application/json")
            return [answer.status_code, answer.json() if is_json else base64.b64encode(answer.content).decode(), dict(answer.cookies)]
        roles = {role.__name__: role for role in (ask, model_says, look, play, units, remembers, tick, no_jobs, jobs)}
        print("=> true", flush=True)
        for line in sys.stdin:
            role, args = json.loads(line)
            print("=> " + json.dumps(roles[role](root, *args), default=str), flush=True)


# --- outside -----------------------------------------------------------------------------------------------------------

class World:
    """A running world. A method of the process inside is called by its name."""

    def __init__(self, root, instance):
        self.root, self.log = root, root.with_name(root.name + ".log")
        with self.log.open("w") as log:
            self.process = subprocess.Popen([sys.executable, __file__, "--in", str(root), str(instance)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True,
                                            env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
        self._answer()
        self.admin = Login(self, "demo-admin")

    def _answer(self):
        for line in self.process.stdout:
            if line.startswith("=> "):
                return json.loads(line[3:])
        raise SystemExit(f"{self.root.name} ended\n{self.log.read_text()[-6000:]}")

    def __getattr__(self, role):
        def call(*args):
            self.process.stdin.write(json.dumps([role, args]) + "\n")
            self.process.stdin.flush()
            return self._answer()
        return call

    def end(self):
        self.process.stdin.close()
        self.process.wait(60)
        errors = [line for line in self.log.read_text().splitlines() if " ERROR " in line and "no LLM available" not in line]
        check(f"{self.root.name}: no error in the log", errors, [])


class Login:
    def __init__(self, world, name):
        self.world, self.cookies = world, ""
        status, said, cookies = world.ask("POST", "/auth/login", {"username": name, "password": PASSWORD}, None, "")
        assert status == 200, said
        self.cookies = "; ".join(f"{key}={value}" for key, value in cookies.items())

    def ask(self, method, path, body=None, **params):
        return self.world.ask(method, path, body, params or None, self.cookies)[:2]

    def do(self, method, path, body=None, **params):
        status, said = self.ask(method, path, body, **params)
        assert status in (200, 201), f"{method} {path}: {status} {said}"
        return said

    def run(self, *calls, end="accept"):
        """A run of World Dev with these tool calls and no media -> [the id, the lines of its journal]."""
        self.world.model_says(calls)
        run = self.do("POST", "/world-dev/free/start", {"task": "a task", "model": "a model", "generate_media": False})["run_id"]
        for _ in range(1500):
            now = self.do("GET", f"/world-dev/free/{run}")
            if now["run"]["status"] != "running" and not now["busy"]:
                break
            time.sleep(0.02)
        assert now["run"]["status"] != "rolled_back", (now["run"], self.world.log.read_text()[-4000:])
        if end:
            self.do("POST", f"/world-dev/free/{run}/{end}")
        return run, [step["line"] for step in now["steps"]]


def moves_in(world, name, who):
    """Somebody of 30 years with a player, 5 coins, a line and a memory -> the id of the coin."""
    admin = world.admin
    two.PASSWORD = PASSWORD
    coin = two.settle(admin, name, who)
    player = Login(world, name)
    player.do("POST", "/account/switch-character", {"character_name": who})
    assert player.do("POST", "/play/say", {"content": f"{who} says hello."})["ok"]
    assert world.remembers(who, f"{who} was here.")
    return coin


def quiet(world):
    """The rows of play once nothing writes them any more: a line makes others think."""
    now, same = world.play(), 0
    while same < 3:
        time.sleep(0.3)
        before, now = now, world.play()
        same = same + 1 if now == before else 0
    return now


def differ_in(one, other):
    """The ids of what two worlds do not say alike, as a sync compares: 4 and 4.0, and an empty text and none, are alike."""
    from app.core.variant_units import same
    return {json.loads(unit)[1] for unit in {**one, **other} if not same(tuple(json.loads(unit)), *(json.loads(side.get(unit, "null")) for side in (one, other)))}


def new_in(before, after):
    return sorted(set(after) - set(before))


def built(admin):
    """What an admin sees of the kinds point 2 names: id -> what it is."""
    places = admin.do("GET", "/world/locations")["locations"]
    zones = (admin.do("GET", "/admin/world-settings")["values"].get("atmosphere") or {}).get("zones") or []
    return {**{("room", place["id"], room["id"]): [room.get("name"), sorted((p["id"], p["prop_id"]) for p in (room.get("layout") or {}).get("props") or [])] for place in places for room in place["rooms"]},
            **{("world prop", row["id"]): [row["prop_id"], row["x"], row["z"], row["yaw_deg"]] for row in admin.do("GET", "/world/world-props")["world_props"]},
            **{(row["kind"], row["id"]): row["spec"] for row in admin.do("GET", "/world/scenery")["scenery"]}, **{("zone", zone["id"]): zone["label"] for zone in zones}}


def screen(admin):
    row = next(row for row in admin.do("GET", "/world/world-props")["world_props"] if row["id"] == "W1")
    return {"at": [row["x"], row["z"], row["yaw_deg"]], "frames": [frame["text"] for frame in admin.do("GET", "/world/props/screen/variants/0/motion")["screen"]["frames"]]}


def models(world):
    return sorted(worlds.meaning(world.root, path.relative_to(world.root).as_posix()) for path in (world.root / "props/screen").glob("*.glb"))


def zipped(admin, path):
    return b"".join(name.encode() + content.read(name) for content in [zipfile.ZipFile(io.BytesIO(base64.b64decode(admin.do("GET", path))))] for name in content.namelist())


def text_of(rows):
    return "\n".join(line for lines in rows.values() for line in lines).encode()


def main():
    with tempfile.TemporaryDirectory(prefix="variant-accepted-") as folder:
        folder = Path(folder)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        (folder / "clips").mkdir()
        running = []
        try:
            the_points(folder, running)
        finally:
            for world in running:
                world.process.kill()
    with ThreadPoolExecutor() as pool:
        for number, done in pool.map(lambda one: (one[0], subprocess.run([sys.executable, f"scripts/{one[1]}"], cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})), OWN_SMOKES.items()):
            check(f"{number}) {OWN_SMOKES[number]}", done.returncode, 0)
            if done.returncode:
                print(done.stdout[-3000:], done.stderr[-2000:])
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


def the_points(folder, running):
    def world(name):
        """A server for the world in this folder. In the variant media are on, so that no job is skipped for want of the switch."""
        instance = folder / f"{name}-server"
        instance.mkdir(mode=0o700)
        (instance / "config.json").write_text(json.dumps({**INSTANCE, "image_generation": {**INSTANCE["image_generation"], "enabled": name == "winter", "u2net_home": str(folder / "u2net")}}))
        running.append(World(folder / name, instance))
        return running[-1]
    home, winter = folder / "base", folder / "winter"
    home.mkdir()
    worlds.run(home, "make_base"), worlds.run(home, "make_screen")
    shutil.rmtree(home / "build_export")
    plain = worlds.copy_world(home, "plain")
    base = world("base")
    coin = moves_in(base, "demo-anna", "Anna")
    quiet(base)
    seen = []        # the base after its own last step

    def base_did():
        seen[:] = [base.look()]

    def in_base(step):
        """A step of the base. What it is before it is what its last own step left: nothing the variant did in between is taken for the base's own."""
        base_is_the_same("what the variant did up to the base's next step")
        said = step()
        base_did()
        return said

    def base_is_the_same(when):
        now = base.look()
        check(f"8) the base after {when}: every row and every file", [worlds.only_in(now["rows"].items(), seen[0]["rows"].items()), worlds.only_in(now["files"].items(), seen[0]["files"].items())], [([], [])] * 2)

    print("1) created")
    base_did()
    made = base.admin.do("POST", "/admin/variant/create", {"name": "Winter", "target": str(winter), "port": 8123})
    check("1) over the route", (made["path"], len(made["commands"])), (str(winter), 4))
    base_is_the_same("the creation")
    variant = world("winter")
    here, there = variant.units(), in_base(base.units)      # the one who asks lets the base note the hashes of its files
    check("1) the same build, but for the coin", (differ_in(here, there), len(here) > 50), ({coin}, True))
    used = [{name for name, rows in one.play().items() if rows} for one in (variant, base)]
    check("1) no play and nobody", used[0] - {"users", "user_sessions", "schema_meta", "world_kv"}, set())
    check("1) of which the base has some", {"characters", "character_state", "utterances", "memories", "inventory_items"} - used[1], set())
    check("1) nobody in the list", (variant.admin.do("GET", "/characters/list")["characters"], "Anna" in str(base.admin.do("GET", "/characters/list"))), ([], True))

    # somebody plays in the variant all the time; from here on nothing may start a job in it
    own_coin = moves_in(variant, "demo-berta", "Berta")
    quiet(variant)
    variant.no_jobs()

    def without_a_job(step):
        before = variant.jobs()
        said = step()
        check("12) no job, no task", (variant.jobs(), before[0]), (before, []))
        return said

    def by_itself():
        """The next look of the variant."""
        return without_a_job(variant.tick)[1]

    def button():
        return without_a_job(lambda: variant.admin.do("POST", "/admin/variant/sync", {}))

    def exported():
        return in_base(lambda: base.admin.do("POST", "/admin/build-export", {}))["written"]

    print("2) building in the base, by World Dev")
    before = built(base.admin)
    run, lines = in_base(lambda: base.admin.run(
        ["create_location", {"data": {"name": "Mill", "rooms": [{"name": "Loft"}]}, "x": 250, "z": 0}],
        ["set_room_layout", {"location_id": "@Mill", "layout": {"rooms": [{"id": "@Mill/Loft", "x": -3, "y": -2, "w": 6, "d": 4}]}}],
        ["place_room_prop", {"location_id": "@Mill", "room_id": "@Mill/Loft", "prop_id": "table", "x": 2, "z": 2}],
        ["place_building", {"x": 300, "z": 100, **HOUSE}], ["place_world_prop", {"prop_id": "lamp", "x": 30, "z": 5}],
        ["set_atmosphere_zone", {"label": "Haze", "polygon": [[0, 0], [90, 0], [90, 90], [0, 90]], "fog": {"density": 0.01}}],
        ["place_viaduct", {"path": [[0, 250], [200, 250]], **VIADUCT}], ["add_train_line", {"viaduct_id": "@viaduct", **TRAIN}], end=""))
    check("2) nothing was refused", [line for line in lines if line.startswith("error")], [])
    check("2) no export of an open run", in_base(lambda: base.admin.ask("POST", "/admin/build-export", {}))[0], 409)
    check("2) ... nor by itself, and nothing in the variant", (in_base(base.tick)[0], by_itself()), ("run open", "unchanged"))
    in_base(lambda: base.admin.do("POST", f"/world-dev/free/{run}/accept"))
    check("2) accepted, and written on the next tick", in_base(base.tick)[0], "written")
    first = built(base.admin)
    check("2) by itself", by_itself(), "synced")
    base_is_the_same("a sync")

    print("2) and in the Game-Admin")
    in_base(lambda: base.admin.do("POST", "/world/buildings", {"spec": {"style": HOUSE["style"], "storeys": 5, "outline": [[-6, -5], [6, -5], [6, 5], [-6, 5]]}, "x": 340, "z": 100}))
    place = next(one for one in base.admin.do("GET", "/world/locations")["locations"] if one["id"] == "P")
    place["rooms"].append({"name": "Den", "layout": {"x": 0, "y": 6, "w": 5, "d": 4, "props": [worlds.placed("d1", "table", (2, 2))]}})
    in_base(lambda: base.admin.do("PUT", "/world/locations/P", {**place, "base_revision": place["revision"]}))
    in_base(lambda: base.admin.do("POST", "/world/world-props", {"prop_id": "lamp", "x": 35.0, "z": 5.0, "yaw_deg": 0.0}))
    settings = base.admin.do("GET", "/admin/world-settings")
    zones = settings["values"]["atmosphere"]["zones"]
    zones.append({**zones[0], "id": "zone_dusk", "label": "Dusk", "polygon": [[200, 0], [290, 0], [290, 90], [200, 90]]})
    in_base(lambda: base.admin.do("PUT", "/admin/world-settings", {"values": settings["values"], "resets": [], "base_revision": settings["revision"]}))
    rail = in_base(lambda: base.admin.do("POST", "/world/scenery", {"kind": "viaduct", "spec": {**VIADUCT, "path": [[0, 300], [200, 300]], "style": "steel"}}))["scenery"]["id"]
    in_base(lambda: base.admin.do("POST", "/world/scenery", {"kind": "train_line", "spec": {**TRAIN, "viaduct_id": rail, "direction": "forward"}}))
    check("2) written when it is still the same on the second look", (in_base(base.tick)[0], by_itself(), in_base(base.tick)[0]), ("settling", "unchanged", "written"))
    check("2) by itself again", by_itself(), "synced")
    after, mine = built(base.admin), built(variant.admin)
    for label, new in (("World Dev", new_in(before, first)), ("Game-Admin", new_in(first, after))):
        kinds = [one[0] for one in new]
        check(f"2) {label}: house and lamp, room, zone, viaduct, train", {kind: kinds.count(kind) for kind in kinds}, {"world prop": 2, "zone": 1, "viaduct": 1, "train_line": 1, "room": 2 if label == "World Dev" else 1})
        check(f"2) {label}: with the same ids and values in the variant", {one: mine.get(one) for one in new}, {one: after[one] for one in new})
    check("2) a table in each new room", sorted(after[one][1][0][1] for one in new_in(before, after) if one[0] == "room" and after[one][1]), ["table", "table"])
    here, there = variant.units(), in_base(base.units)      # the one who asks lets the base note the hashes of its files
    check("2) and all else is the same", differ_in(here, there), {coin, own_coin})

    print("3) the screen W1")
    check("3) as it was made", (screen(base.admin), screen(variant.admin)), ({"at": [20.0, 5.0, 0.0], "frames": ["OPEN"]},) * 2)
    _, lines = variant.admin.run(["update_screen", {"prop_id": "screen", "frames": [{"text": "SHUT", "colors": ["#0000ff"]}]}])
    check("3) World Dev calls it an own version", [line.endswith("· own version") for line in lines], [True])
    ours = models(variant)
    row = next(row for row in base.admin.do("GET", "/world/world-props")["world_props"] if row["id"] == "W1")
    in_base(lambda: base.admin.do("PUT", "/world/world-props/W1", {**{key: row[key] for key in ("prop_id", "offset_y")}, "x": 40.0, "z": 5.0, "yaw_deg": 90.0}))
    check("3) exported, synced", (exported(), button()["written"]), (True, True))
    check("3) the new position, the own content", screen(variant.admin), {"at": [40.0, 5.0, 90.0], "frames": ["SHUT"]})
    check("3) with its own model", (models(variant), ours != models(base)), (ours, True))
    check("3) the base", screen(base.admin), {"at": [40.0, 5.0, 90.0], "frames": ["OPEN"]})
    base_is_the_same("an own version and a sync")

    print("4) C3 only here")
    stall = variant.admin.do("POST", "/world/locations", {"name": "Container stall C3", "pos_x": 60.0, "pos_z": 60.0, "rooms": [
        {"name": "Counter", "layout": {"x": 0, "y": 0, "w": 4, "d": 3, "props": [worlds.placed("c1", "table", (2, 1)), worlds.placed("c2", "lamp", (2, 1), on="c1")]}}]})

    def c3(admin):
        return [one for one in admin.do("GET", "/world/locations")["locations"] if one["name"] == "Container stall C3"]
    as_built = c3(variant.admin)
    check("4) it is there", (len(as_built), "Counter" in str(stall), [len(room["layout"]["props"]) for room in as_built[0]["rooms"] if room.get("name") == "Counter"]), (1, True, [2]))
    for name in ("Ridge two", "Ridge three"):
        ridge = {**next(one for one in base.admin.do("GET", "/world/locations")["locations"] if one["id"] == "R"), "name": name}
        in_base(lambda: base.admin.do("PUT", "/world/locations/R", {**ridge, "base_revision": ridge["revision"]}))
        check(f"4) {name}: exported, synced", (exported(), button()["written"]), (True, True))
        check(f"4) {name}: C3 as it was built", (c3(variant.admin) == as_built, name in str(variant.admin.do("GET", "/world/locations"))), (True, True))
    check("4) not in the base", c3(base.admin), [])
    base_is_the_same("two more")

    print("6) play")

    def game_time():
        return variant.admin.do("GET", "/world/game-time")["game"]["total_seconds"]
    factor = variant.admin.do("GET", "/world/game-time")["factor"]
    for frozen in (True, False):
        how = "frozen" if frozen else "running"
        variant.admin.do("POST", "/world/freeze" if frozen else "/world/unfreeze")
        in_base(lambda: base.admin.do("POST", "/world/world-props", {"prop_id": "lamp", "x": 50.0 + frozen, "z": 5.0, "yaw_deg": 0.0}))
        exported()
        before, clock, begun = quiet(variant), game_time(), time.monotonic()
        written, now, passed = button()["written"], game_time(), time.monotonic() - begun
        after = variant.play()
        if not frozen:      # where a clock stands is noted when it is stopped and started: its time is what counts
            before, after = ({**one, "world_kv": [row for row in one["world_kv"] if not row[0].startswith(("game_time", "motion_clock"))]} for one in (before, after))
        check(f"6) {how}: chats, memories, everything else of play", (written, {name: worlds.only_in(map(str, after[name]), map(str, before[name])) for name in before if after[name] != before[name]}), (True, {}))
        check(f"6) {how}: the game time", now == clock if frozen else 0 <= now - clock <= passed * factor + 1)
        check(f"6) {how}: as before the sync", variant.admin.do("GET", "/world/freeze-status")["frozen"], frozen)
    check("6) there was something to lose", [name for name in ("utterances", "memories", "inventory_items", "characters") if not after[name]], [])
    check("7) Anna never came", [row for row in after["characters"] if "Anna" in row], [])

    print("11) a second sync without a change")
    variant.tick()
    before = variant.look()
    check("11) by the button", button()["written"], False)
    check("11) by itself", by_itself(), "unchanged")
    now = variant.look()
    check("11) no row and no file", [worlds.only_in(now[what].items(), before[what].items()) for what in ("rows", "files")], [([], [])] * 2)

    print("8) what the base knows")
    base_is_the_same("everything")
    marks = [text.encode() for text in ("Winter", str(winter), "SHUT", "Container stall", "Berta")]
    kept = b"\n".join(path.read_bytes() for path in sorted((home / "build_export").rglob("*")) if path.is_file())
    check("8) its export", (len(kept) > 1000, [mark for mark in marks if mark in kept]), (True, []))
    rows = text_of(base.look()["rows"])
    check("8) its database", [mark for mark in marks if mark in rows], [])
    packs = [zipped(base.admin, path) for path in ("/world/locations/P/export", "/world/locations/R/export", "/world/props/screen/export")]
    check("8) exported places and props", (b"OPEN" in packs[-1], [mark for mark in marks if any(mark in pack for pack in packs)]), (True, []))
    ours = text_of(variant.look()["rows"]) + (winter / "variant.json").read_bytes() + zipped(variant.admin, "/world/props/screen/export")
    check("8) the same search in the variant", [mark for mark in marks if mark not in ours and mark != str(winter).encode()], [])

    print("13) a world without a variant")
    assert plain.is_dir()
    ordinary = world("plain")
    before = ordinary.look()
    check("13) the ticks", ordinary.tick(), ["off", "off"])
    check("13) no row and no file", ordinary.look(), before)
    check("13) it is asked, and says no", ordinary.admin.do("GET", "/admin/variant"), {"variant": False})
    refused = [("GET", "/marks"), ("GET", "/media"), ("GET", "/last"), ("GET", "/parked"), ("GET", "/characters"), ("POST", "/preview"), ("POST", "/sync"), ("POST", "/undo")]
    check("13) and refuses the rest", {ordinary.admin.ask(method, f"/admin/variant{path}", {} if method == "POST" else None)[0] for method, path in refused}, {422})
    _, lines = ordinary.admin.run(["variant_status", {}], ["sync_variant", {}], ["read_manual", {"section": "variants"}], ["place_world_prop", {"prop_id": "lamp", "x": 30, "z": 5}])
    check("13) World Dev does not know the tools and names no version", ([line.startswith(said) for line, said in zip(lines, ("error: unknown tool", "error: unknown tool", "error: no manual section", "placed"))],
          [word for word in ("own version", "only here") if word in lines[-1]]), ([True] * 4, []))
    check("13) no folder", (ordinary.tick(), [name for name in ("build_export", ".variant", "variant.json") if (plain / name).exists()]), (["off", "off"], []))
    for one in running:
        one.end()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        serve(Path(sys.argv[2]), Path(sys.argv[3]))
        os._exit(0)
    sys.exit(main())
