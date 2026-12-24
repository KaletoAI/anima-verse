#!/usr/bin/env python3
"""Smoke: a variant is created from a build export, starts for real, and the migrations of a boot make no deviations
(app/core/variant_create.py, scripts/create_variant.py, app/core/variant_boot.py, the boot in app/server.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_create.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3 and § 4, acceptance points 1 and 10. Everything lies in one temp folder. The
servers are real ones on free ports, started with the very commands the creation prints; their instance has no providers and no media, and
a proxy that does not exist keeps them off the network. The worlds are those of smoke_variant_sync.py (make_base, play, change_base).

THE BASE: place P (ground, hall, shed), Q (ground, cell), R (ground); props table and lamp; item key, 2 of it in the hall; rule r1; 2 pictures. A real
  server boots it once, so that all done-markers are set. Then its admin makes the hall the entry room of P, gives the coat the mode
  "template" and hides the keys at difficulty 30, all three of which a one-time migration would undo; one character lives there, with a chat,
  an explored cell and a user. Export.

a) Point 1. The script answers 0; the target, an empty folder with a blank and a quote in its path, holds the world. Nothing to do in preview().
   Tables with rows: the build tables the base has rows in, the two that hold the done-markers, and three of the sync. No characters folder.
   The markers are those of the export, the computed one is what the base itself stores. The base is as before, and its database was not opened.
b) The printed commands start a server that answers /health; it makes one admin and says so once. Afterwards preview() is still empty and the
   entry room, the mode and the difficulty are what they were. A second start changes nothing either. Control: the same world without its
   markers loses all three, and the server notes that nobody decided that: preview() says "changed" for them, not "own". The command line is none that start.sh would stop ("uvicorn app.server:app").
c) The folder of the base is gone: the server starts. variant.json is damaged: it does not, and says which file.
d) Point 10. A sync died while it staged: the server starts with the old state. It died after the commit: with the new one, and who stood in the
   deleted quarry is at home. A staged file is lost: it starts, the sync stays open. Each time the world is not frozen.
   The server that finished it stops before it settled anything: the keys lie on a table that is gone, and the next start puts them on the floor. The
   database refuses: the start ends, and the log names sync 2.
e) A migration renames a field in 5 items: "old" -> "new", value v1 to v5; in the variant item 5 says "mine". Right after it items 1 to 4 are as in the
   base, item 5 is not (2 fields: the old one is gone, the new one is there). The base migrates too and exports: 1 conflict (item 5: base "v5",
   variant "mine"), nothing to take over. Then the base sets item 1 to "later" and item 5 to "later": item 1 follows, item 5 still says "mine".
   Another one writes into P how many rooms it has. In the base there are 2 (ground, hall). A variant that added one says 3, one that hides the hall says
   1, and both are deviations: when the base has migrated too they are conflicts, and a sync leaves them. A variant with neither says 2 and has none.
f) What else B must not forget: a player took 1 of 2 keys and a migration gives the entry its places: B still says 2, and has the places. A field
   the migration adds to a hidden object is not in B. Columns that this code adds are missing before the migrations: no deviation. Either
   half fails: no exception, B as before. An ordinary world: not one query.
g) --instance names the folder the printed commands copy, also when it is relative; without it that is INSTANCE_DIR, else instance/ of the program. One that is not there is refused.
   Refused (2), with nothing left behind: a base that is a variant, without an export, with one of another engine, of an older format, with a
   damaged file; a target that is not empty, is a file, lies in the base, in the program or in another world, is above the base, is the base; relative paths; no name; no port; a creation at work,
   whose folder stays; a "-run" folder that is there; a name that ends with ".creating". Failed (1): the disk is full; the folder beside it stays, the
   folders made above it go. Not failed: the last flush after the rename. No server starts on a folder that ends with ".creating".
   In the program only <program>/worlds/<name> is right, where start.sh --world and Docker look: not worlds/ itself, nothing deeper, nothing beside it. git ignores
   what is made there: the world, its "-run" folder with the copy of the instance, and one that is being created.
h) What goes through all worlds beside each other. Texture folders of old worlds: a variant takes nothing out of the base beside it. The same for old files of
   model capabilities, and for "Migrate items now (ALL worlds)": from the variant that is the variant and a third world, from the base all three.
"""
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
COAT, KEY = "item_coat", "item_key"
ITEMS = [f"item_number_{n}" for n in range(1, 6)]
#: No instance has one of these, and no server may reach out.
INSTANCE = {"providers": [], "llm_routing": [], "image_generation": {"enabled": False, "backends": []}, "tts": {"enabled": False},
            "embedding": {"backend": "external"}}
NOWHERE = "http://127.0.0.1:9"


# --- inside a world: every function here runs in a process of its own ---------------------------------------------------

def furnish(root):
    """What an admin decides after the first start of the base, and somebody who lives there."""
    from app.core import build_export, users
    from app.core.db import transaction
    from app.models import character, inventory, world
    place = world.get_location_by_id("P")
    place["entry_room"] = worlds.HALL
    entry = next(r for r in place["rooms"] if r["id"] == worlds.HALL)["items"][0]
    entry.update(hidden=True, discovery_difficulty=30)
    assert worlds.save(place)
    inventory.add_item("Coat", category="outfit_piece", item_id=COAT, outfit_piece={"slots": ["outer"], "mesh_mode": "template"})
    assert character.save_character_profile(worlds.WHO[0], {"name": worlds.WHO[0], "age": 30, "template": "human-default"}, create_new=True)
    character.save_character_current_location(worlds.WHO[0], "P")
    users.create_user("demo", "a long password 1")
    with transaction() as conn:
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, 'x', '2026-01-01T00:00:00+00:00', 'user', 'hello')", worlds.WHO[:1])
        conn.execute("INSERT INTO explored_cells (character_id, cx, cz) VALUES (?, 1, 1)", worlds.WHO[:1])
    return build_export.write_export()["number"]


def decided(root):
    """The three things a one-time migration would undo."""
    from app.models import inventory, world
    place = world.get_location_by_id("P")
    entry = next(r for r in place["rooms"] if r["id"] == worlds.HALL)["items"][0]
    return [place.get("entry_room"), (inventory.get_item(COAT).get("outfit_piece") or {}).get("mesh_mode"), entry.get("discovery_difficulty")]


def commands(root, port, instance):
    from app.core.variant_create import start_commands
    os.environ["INSTANCE_DIR"] = instance
    return start_commands(root, int(port))


def computed(root):
    from app.core.expression_sets_migration import ungrouped_shared_keys
    return json.dumps(ungrouped_shared_keys())


def preview(root):
    from app.core import variant_sync
    said = variant_sync.preview()
    return {"touched": sum(said["counts"].values()), "items": [[i["change"], i["kind"], i["id"], i["fields"], i.get("new"), i.get("variant")] for i in said["items"]]}


def without_markers(root):
    from app.core.db import transaction
    from app.core.world_partition import BUILD_MARKERS
    with transaction() as conn:
        for table, keys in BUILD_MARKERS.items():
            conn.executemany(f"DELETE FROM {table} WHERE key=?", [(key,) for key in keys if not key.startswith("rooms_")])


def frozen(root):
    from app.core.db import get_connection
    from app.models.world import is_world_frozen
    row = get_connection().execute("SELECT status, was_frozen FROM variant_syncs ORDER BY id DESC LIMIT 1").fetchone()
    return [is_world_frozen(), row[0], row[1]]


# e) and f): a boot with one migration of our own, without a server

def meta_of(conn, item):
    return json.loads(conn.execute("SELECT meta FROM items WHERE id=?", (item,)).fetchone()[0])


def set_meta(item, change):
    from app.core.db import transaction
    with transaction() as conn:
        meta = meta_of(conn, item)
        change(meta)
        conn.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(meta), item))


def rename_field():
    for item in ITEMS:
        set_meta(item, lambda meta: meta.update(new=meta.pop("old")))


def five_items(root):
    from app.models import inventory
    for number, item in enumerate(ITEMS, 1):
        inventory.add_item(f"Number {number}", item_id=item)
        set_meta(item, lambda meta: meta.update(old=f"v{number}"))      # noqa: B023 — called right here
    return worlds.write_export(root)


def migrate_base(root):
    rename_field()
    return worlds.write_export(root)


def set_new(root, value, *items):
    for item in items:
        set_meta(item, lambda meta: meta.update(new=value))
    return worlds.write_export(root)


def mine(root):
    set_meta(ITEMS[4], lambda meta: meta.update(old="mine"))


def deviating():
    """What is not as the variant knows the base."""
    from app.core import variant_apply
    from app.core.db import get_connection
    from app.core.paths import get_storage_dir
    from app.core.variant_plan import current
    from app.core.variant_units import same
    base, now = variant_apply.read_base(get_connection()), current(get_connection(), get_storage_dir())
    known = {unit[:2] for unit in base}
    return sorted([list(unit) for unit in {**base, **now} if unit[:2] in known and not same(unit, now.get(unit), base.get(unit))])


def booted(migration):
    from app.core import variant_boot
    variant_boot.before_migrations()
    migration()
    variant_boot.after_migrations()


def count_rooms():
    from app.models import world
    place = world.get_location_by_id("P")
    place["description"] = f"{len(place['rooms'])} rooms"
    assert worlds.save(place)


def rooms_counted(root, change=""):
    """A boot whose migration writes a field of the place from what lies in it -> whether that is a deviation."""
    from app.models import world
    place = world.get_location_by_id("P")
    if change == "added":
        place["rooms"].append({"id": "p-attic-1", "name": "Attic", "layout": {"x": 20, "y": 0, "w": 3, "d": 3}})
    if change == "hidden":
        place["rooms"] = [room for room in place["rooms"] if room["id"] != worlds.HALL]
    assert worlds.save(place)
    booted(count_rooms)
    return ["place", "P", "description"] in deviating()


def base_counts(root):
    count_rooms()
    return worlds.write_export(root)


def says(root):
    from app.models import world
    return world.get_location_by_id("P")["description"]


def recovered(root):
    """A server that finishes a sync and stops right after it. The keys lie on a table that went with the sync."""
    from app.core.db import transaction
    from app.core.variant_apply import recover
    from app.models import inventory
    said = recover(root)
    assert inventory.update_item(KEY, {"world_placeable": True})
    with transaction() as conn:
        meta = json.loads(conn.execute("SELECT meta FROM rooms WHERE id=?", (worlds.HALL,)).fetchone()[0])
        next(entry for entry in meta["items"] if entry["item_id"] == KEY)["anchors"] = [{"at": [1.0, 1.0], "y": 0.7, "yaw": 0.0, "on": "gone"}] * 2
        conn.execute("UPDATE rooms SET meta=? WHERE id=?", (json.dumps(meta), worlds.HALL))
    return said


def lying_on(root):
    """What the keys in the hall lie on, as it is stored."""
    items = json.loads(rows(root, f"SELECT meta FROM rooms WHERE id='{worlds.HALL}'")[0][0])["items"]
    return sorted({anchor.get("on") or "floor" for entry in items if entry["item_id"] == KEY for anchor in entry.get("anchors") or [{"on": "nowhere"}]})


def migrate(root):
    before = deviating()
    booted(rename_field)
    return [before, deviating()]


def values(root):
    from app.core.db import get_connection
    return [meta_of(get_connection(), item).get("new") for item in ITEMS]


def base_of(ident, *fields):
    from app.core import variant_apply
    from app.core.db import get_connection
    known = variant_apply.read_base(get_connection())
    return [known.get((*ident, field)) for field in fields]


def pieces(root):
    from app.models import world
    key = ("room_item", f"P/{worlds.HALL}/{KEY}")

    def entry_of(place):
        return next(r for r in place["rooms"] if r["id"] == worlds.HALL)["items"][0]

    def lay():
        place = world.get_location_by_id("P")
        entry_of(place)["anchors"] = [{"at": [1.0, 1.0], "y": 0.0, "yaw": 0.0}]
        assert worlds.save(place)

    place = world.get_location_by_id("P")
    entry_of(place)["quantity"] = 1
    entry_of(place).pop("anchors", None)
    assert worlds.save(place)
    from app.core.db import transaction
    with transaction() as conn:
        conn.execute("DELETE FROM variant_base WHERE kind=? AND object_id=? AND field='anchors'", key)
    booted(lay)
    quantity, anchors = base_of(key, "quantity", "anchors")
    return [quantity, len(anchors or [])]


def hidden(root):
    """An item this variant has deleted comes back through a migration, with a new field."""
    from app.core.db import get_connection, transaction
    row = tuple(get_connection().execute("SELECT * FROM items WHERE id=?", (ITEMS[0],)).fetchone())
    with transaction() as conn:
        conn.execute("DELETE FROM items WHERE id=?", (ITEMS[0],))

    def back():
        with transaction() as conn:
            conn.execute(f"INSERT INTO items VALUES ({', '.join('?' * len(row))})", row)
        set_meta(ITEMS[0], lambda meta: meta.update(added="x"))
    booted(back)
    return base_of(("item", ITEMS[0]), "", "meta.old", "meta.added")


def older_tables(root):
    from app.core import db
    conn = db.get_connection()
    for column in ("motion", "building"):
        conn.execute(f"ALTER TABLE world_props DROP COLUMN {column}")
    conn.commit()
    from app.core import variant_boot
    variant_boot.before_migrations()
    seen = variant_boot._unmigrated is not None
    db.init_schema()
    variant_boot.after_migrations()
    return [seen, deviating()]


def failing(root, half):
    from app.core import variant_apply, variant_boot
    from app.core.db import get_connection
    before, current = variant_apply.read_base(get_connection()), variant_boot.current
    calls = []

    def broken(*args):
        calls.append(1)
        if len(calls) == int(half):
            raise OSError(5, "Input/output error")
        return current(*args)
    variant_boot.current = broken
    booted(rename_field)
    return [len(calls), variant_apply.read_base(get_connection()) == before]


def ordinary(root):
    from app.core import variant_boot
    asked = []
    variant_boot.get_connection = lambda: asked.append(1)
    booted(lambda: None)
    return asked


def created(base, target, instance):
    """In this process, which has no INSTANCE_DIR."""
    from app.core import variant_create
    os.environ["INSTANCE_DIR"] = instance
    return variant_create.create(base, target, "x", 8001)


def full_disk(root, base, target, instance):
    from app.core import variant_apply
    copy, count = variant_apply.copy_checked, []

    def full(source, to, sha256):
        count.append(1)
        if len(count) == 2:
            raise OSError(28, "No space left on device")
        return copy(source, to, sha256)
    variant_apply.copy_checked = full
    try:
        created(base, target, instance)
    except OSError as e:
        return [e.strerror, len(count)]


def no_folder(root, base, target, instance):
    """The folders above can be made, the one for the world itself cannot."""
    mkdir = Path.mkdir

    def failing(self, *args, **kwargs):
        if self.name.endswith(".creating"):
            raise PermissionError(13, "Permission denied")
        return mkdir(self, *args, **kwargs)
    Path.mkdir = failing
    try:
        created(base, target, instance)
    except OSError as e:
        return e.strerror


def flush_fails(root, base, target, instance):
    from app.core import variant_create

    def fail(folder):
        raise OSError(5, "Input/output error")
    variant_create.sync_dir = fail
    try:
        return [created(base, target, instance)["path"], (Path(target) / "world.db").is_file()]
    except OSError as e:
        return e.strerror


def textures(root):
    from app.core import surface_textures
    library = root.parent / "texture-library"
    library.mkdir(exist_ok=True)
    surface_textures._dir = lambda create=False: library
    surface_textures.migrate_world_dirs_once()
    return worlds.list_dir(library)


def in_program(root, base, program):
    """Where in the program folder a variant may lie: what check() says, and one that is really made."""
    from app.core import variant_create
    from app.core.build_names import Refusal
    variant_create.REPO = program = Path(program)
    said = {}
    for where in ("", "worlds", "worlds/deep/winter", "static/winter", "winter", "worlds/winter"):
        try:
            variant_create.check(base, program / where, "x", 8001)
            said[where] = "yes"
        except Refusal as e:
            said[where] = "program folder" in str(e) or str(e)
    variant_create.create(base, program / "worlds/winter", "x", 8001)
    return [said, worlds.list_dir(program / "worlds")]


def neighbours(root):
    """What reads or rewrites files of all worlds in worlds/ goes into which of them."""
    from app.core import image_postprocess, model_capabilities_migration as capabilities, paths
    paths.get_shared_dir = capabilities.get_shared_dir = lambda: root.parent.parent / "shared"
    return [sorted({path.relative_to(root.parent).parts[0] for path in found}) for found in (
        image_postprocess._walk_targets("item", world_scope="all"), capabilities.find_world_capability_files())]


ROLES = {f.__name__: f for f in (furnish, decided, commands, computed, preview, without_markers, frozen, five_items, migrate_base, set_new, mine, migrate, values, pieces,
                                 hidden, older_tables, failing, ordinary, full_disk, no_folder, flush_fails, textures, rooms_counted, base_counts, says, recovered, lying_on, in_program, neighbours)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args, noisy=False):
    return worlds.run(root, role, *map(str, args), script=__file__ if role in ROLES else worlds.__file__, noisy=noisy)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch(root, typed, log):
    """Type the commands -> the process of the server, leader of its own group. The first ones only when the world has no "-run" folder yet."""
    env = {**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "PYTHONPATH", "LOG_LEVEL")}, "ANIMATION_CLIPS_DIR": str(root.parent / "clips"),
           "HF_HUB_OFFLINE": "1", **{name: NOWHERE for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}}
    if not root.with_name(root.name + "-run").exists():
        for command in typed[:-1]:
            subprocess.run(["bash", "-c", command], check=True, env=env)
    with open(log, "w") as out:
        return subprocess.Popen(["bash", "-c", typed[-1]], stdout=out, stderr=subprocess.STDOUT, start_new_session=True, env=env)


class Boot:
    """One start of a real server and its end. ``said`` is its log, ``line`` what the process table shows."""

    def __init__(self, root, typed=None, port=0, wait_for=""):
        port = port or free_port()
        typed = typed or run(root, "commands", port, os.environ["INSTANCE_DIR"])
        log = root.with_name(root.name + ".log")
        begun, self.health, self.line = time.monotonic(), None, ""
        server = launch(root, typed, log)
        ask = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while server.poll() is None and time.monotonic() - begun < 180:
            try:
                self.health = ask.open(f"http://127.0.0.1:{port}/health", timeout=2).status
                self.line = " ".join(Path(f"/proc/{p}/cmdline").read_text().replace("\0", " ") for p in group(server.pid))
                break
            except OSError:
                time.sleep(0.2)
        while self.health and wait_for not in log.read_text() and time.monotonic() - begun < 180:
            time.sleep(0.2)
        self.seconds = time.monotonic() - begun
        for sign in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(server.pid, sign)
                server.wait(60)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
        self.said = log.read_text()

    def errors(self):
        return [line for line in self.said.splitlines() if " ERROR " in line or " CRITICAL " in line]


def group(leader):
    """The processes of a process group."""
    return [int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit() and _group_of(int(p.name)) == leader]


def _group_of(pid):
    try:
        return os.getpgid(pid)
    except OSError:
        return None


def create(base, target, *more, name="Winter", port="8001"):
    """The script as an admin runs it -> (exit code, what it says)."""
    done = subprocess.run([sys.executable, str(ROOT / "scripts/create_variant.py"), "--base", str(base), "--target", str(target), "--name", name, "--port", str(port), *more],
                          capture_output=True, text=True, cwd=base.parent if isinstance(base, Path) else ROOT, timeout=600)
    return done.returncode, done.stdout + done.stderr


def printed(text):
    """The commands in what the script says."""
    return [line.strip() for line in text.split("To start it:")[1].split("Notes:")[0].splitlines() if line.strip()]


def rows(root, query):
    conn = sqlite3.connect(root / "world.db")
    try:
        return [tuple(row) for row in conn.execute(query).fetchall()]
    finally:
        conn.close()


def markers(root):
    from app.core.world_partition import BUILD_MARKERS
    return {table: {key: value for key, value in rows(root, f"SELECT key, value FROM {table}") if key in keys} for table, keys in BUILD_MARKERS.items()}


def main():
    with tempfile.TemporaryDirectory(prefix="variant-create-") as folder:
        folder = Path(folder)
        (folder / "clips").mkdir()
        instance = folder / "instance of the base"
        instance.mkdir(mode=0o700)
        (instance / "config.json").write_text(json.dumps({**INSTANCE, "image_generation": {**INSTANCE["image_generation"], "u2net_home": str(folder / "u2net")}}))
        os.environ["INSTANCE_DIR"] = str(instance)
        base = folder / "base"
        base.mkdir()
        run(base, "make_base")
        first = Boot(base)
        check("the base starts", (first.health, first.errors()), (200, []))
        number = run(base, "furnish")
        manifest = json.loads((base / f"build_export/exports/{number}/manifest.json").read_text())
        base_before = worlds.tables(base), worlds.files(base, but=())
        wanted = [worlds.HALL, "template", 30]
        check("what the admin of the base decided", run(base, "decided"), wanted)

        print("a) the new world")
        (folder / "my worlds").mkdir()
        target = folder / "my worlds" / "winter's night"
        target.mkdir()
        port = free_port()
        code, text = create(base, target, port=port)
        check("a) the script", (code, f"Created {target}: " in text), (0, True))
        check("a) one whole world, nothing beside it", worlds.list_dir(target.parent), [target.name])
        check("a) variant.json", {k: v for k, v in json.loads((target / "variant.json").read_text()).items() if k != "created_at"},
              {"base": str(base), "base_id": manifest["world_id"], "name": "Winter"})
        filled = {n for n, content in worlds.tables(target).items() if content}
        check("a) no character, user, chat or explored cell: the tables with rows", filled,
              {t for t, content in manifest["tables"].items() if content} | {"schema_meta", "world_kv", "variant_base", "variant_syncs", "variant_files"})
        check("a) world_kv holds the markers and nothing else", {k for k, in rows(target, "SELECT key FROM world_kv")} - {"walk.bounds", "news.title", "news.style"},
              set(manifest["markers"]["world_kv"]))
        ids = "SELECT 'place', id FROM locations UNION SELECT location_id, id FROM rooms UNION SELECT 'item', id FROM items UNION SELECT 'rule', id FROM rules"
        check("a) the same ids", sorted(rows(target, ids)), sorted(rows(base, ids)))
        check("a) nothing is left to do", run(target, "preview"), {"touched": 0, "items": []})
        built = {p: h[0] for p, h in worlds.files(target).items() if p not in ("variant.json", "config.json")}
        check("a) the same files, JSON in its content", {p: worlds.meaning(target, p) for p in built}, {p: worlds.meaning(base, p) for p in manifest["files"]})
        check("a) what the script counted", re.search(r": (\d+) files", text).group(1), str(len(built) + (target / "config.json").exists()))
        said = markers(target)
        check("a) the markers", {t: {k: None if k == "expression_sets_v1" else v for k, v in keys.items()} for t, keys in said.items()}, manifest["markers"])
        check("a) the computed one", (said["schema_meta"]["expression_sets_v1"], said["schema_meta"]["expression_sets_v1"]), (run(target, "computed"), markers(base)["schema_meta"]["expression_sets_v1"]))
        check("a) the base is as it was, also what lies beside its database", (worlds.files(base, but=()) == base_before[1], worlds.tables(base) == base_before[0]), (True, True))
        fresh = worlds.copy_world(target, "fresh")

        print("b) the first start")
        typed = printed(text)
        boot = Boot(target, typed, port)
        check("b) the printed commands start it", (boot.health, boot.errors()), (200, []))
        check("b) an admin, and the password once", (rows(target, "SELECT username FROM users"), boot.said.count("BOOTSTRAP ADMIN")), ([("admin",)], 1))
        check("b) start.sh does not take it for its own", ("app.server:app" in boot.line, "uvicorn app.server:app" in boot.line), (True, False))
        run_folder = target.with_name(target.name + "-run")
        check("b) its own instance, private", ((run_folder / "instance").stat().st_mode & 0o777, (instance / "config.json").exists()), (0o700, True))
        check("b) the working folder", {p.name for p in run_folder.iterdir()} >= {"instance", "logs", "static"}, True)
        check("b) no deviation", run(target, "preview"), {"touched": 0, "items": []})
        check("b) what the base decided", run(target, "decided"), wanted)
        again = Boot(target, typed, port)
        check("b) the second start", (again.health, again.said.count("BOOTSTRAP ADMIN"), run(target, "preview"), run(target, "decided")),
              (200, 0, {"touched": 0, "items": []}, wanted))
        unmarked = worlds.copy_world(fresh, "unmarked")
        run(unmarked, "without_markers")
        followed = Boot(unmarked).said.count("the base state follows the migrations of this boot")
        lost = run(unmarked, "decided")
        check("b) control: without the markers all three are lost", (lost[0] or None, lost[1], lost[2]), (None, None, 101))
        changes = [item[:4] for item in run(unmarked, "preview")["items"]]
        check("b) control: what the start did counts as nobody's decision, the base's values would come back", (followed, sorted(changes)), (1, [
            ["changed", "item", COAT, ["pieces.mesh_mode"]], ["changed", "place", "P", ["entry_room"]], ["changed", "room_item", f"P/{worlds.HALL}/{KEY}", ["discovery_difficulty"]]]))
        check("b) the base still is as it was", worlds.files(base, but=()) == base_before[1])
        print(f"      (seconds to /health: {boot.seconds:.1f}, {again.seconds:.1f})")

        print("c) without its base, and damaged")
        away = base.rename(folder / "moved away")
        alone = Boot(target, typed, port)
        away.rename(base)
        check("c) no base: it starts", (alone.health, alone.errors()), (200, []))
        damaged = worlds.copy_world(fresh, "damaged")
        (damaged / "variant.json").write_text("{")
        stopped = Boot(damaged)
        check("c) damaged: it does not", (stopped.health, f"VariantDamaged: {damaged / 'variant.json'}" in stopped.said), (None, True))

        print("d) a sync that broke off")
        house = folder / "house"
        house.mkdir()
        run(house, "make_base")
        code, text = create(house, folder / "ready")
        check("d) created", code, 0)
        ready = folder / "ready"
        run(ready, "play"), run(house, "change_base")
        whole = worlds.copy_world(ready, "whole")
        run(whole, "again")
        for root in (whole, undisturbed := worlds.copy_world(ready, "undisturbed")):
            Boot(root)
        old, new = run(undisturbed, "world_state"), run(whole, "world_state")
        check("d) old and new differ", old["units"] != new["units"])
        import smoke_variant_crash as crash
        for where, expected, status in (("staging", old, "failed"), ("commit", new, "done")):
            root = worlds.copy_world(ready, "died-" + where)
            check(f"d) {where}: died", crash.run(root, "dies", where, dead=True), crash.DEAD)
            boot = Boot(root, wait_for="has a place again" if where == "commit" else "")
            now = run(root, "world_state")
            check(f"d) {where}: it starts", (boot.health, boot.errors(), run(root, "frozen")), (200, [], [False, status, None]))
            check(f"d) {where}: the state", (worlds.only_in(now["units"], expected["units"]), now["standing"], now["lying"]), (([], []), expected["standing"], expected["lying"]))
        root = worlds.copy_world(ready, "lost")
        check("d) a lost file: died", crash.run(root, "dies", "commit", dead=True), crash.DEAD)
        next((root / ".variant/staging").rglob("2.png")).unlink()
        boot = Boot(root)
        check("d) a lost file: it starts, and says so", (boot.health, len(boot.errors()), any("1 new files are lost" in line for line in boot.errors())), (200, 1, True))
        check("d) a lost file: the sync stays open, the world runs", run(root, "frozen"), [False, "committed", None])

        root = worlds.copy_world(ready, "stopped")
        check("d) stopped: died", crash.run(root, "dies", "commit", dead=True), crash.DEAD)
        check("d) stopped: finished, and stopped before it settled anything", run(root, "recovered"), "finished")
        check("d) stopped: the keys lie on nothing", run(root, "lying_on"), ["gone"])
        boot = Boot(root, wait_for="has a place again")
        now = run(root, "world_state")
        check("d) stopped: the next start settles it", (boot.health, boot.errors(), run(root, "lying_on"), now["standing"]), (200, [], ["floor"], new["standing"]))
        check("d) stopped: it was the next start that did it", boot.said.count("the recovered sync 2 has a place again"), 1)
        check("d) stopped: and the one after that has nothing to do", "has a place again" in Boot(root).said, False)
        root = worlds.copy_world(ready, "refuses")
        crash.run(root, "dies", "commit", dead=True)
        conn = sqlite3.connect(root / "world.db")
        conn.execute("CREATE TRIGGER no BEFORE UPDATE ON variant_syncs BEGIN SELECT RAISE(ABORT, 'not now'); END")
        conn.close()
        boot = Boot(root)
        check("d) the database refuses: the start ends and names the sync", (boot.health, [line.split(" ERROR ")[-1] for line in boot.errors()]),
              (None, ["Sync 2 broke off and could not be recovered, the database refuses: not now"]))

        print("e) a migration that renames a field")
        run(house, "five_items")
        check("e) created", create(house, folder / "five")[0], 0)
        five = folder / "five"
        copies = {name: worlds.copy_world(five, name) for name in ("pieces", "hidden", "older", "half-1", "half-2", "rooms", "rooms-added", "rooms-hidden")}
        run(five, "mine")
        check("e) before and after it", run(five, "migrate"), [[["item", ITEMS[4], "meta.old"]], [["item", ITEMS[4], "meta.new"], ["item", ITEMS[4], "meta.old"]]])
        run(house, "migrate_base")
        check("e) the base migrates as well", run(five, "preview"), {"touched": 1, "items": [["conflict", "item", ITEMS[4], ["meta.new"], "v5", "mine"]]})
        run(five, "again")
        run(house, "set_new", "later", ITEMS[0], ITEMS[4])
        run(five, "again")
        check("e) and goes on", run(five, "values"), ["later", "v2", "v3", "v4", "mine"])
        for name, change, deviates in (("rooms", "", False), ("rooms-added", "added", True), ("rooms-hidden", "hidden", True)):
            check(f"e) {name}: counted from what lies in the place", run(copies[name], "rooms_counted", change), deviates)
        run(house, "base_counts")
        for name, expected in (("rooms", "2 rooms"), ("rooms-added", "3 rooms"), ("rooms-hidden", "1 rooms")):
            run(copies[name], "again")
            check(f"e) {name}: after a sync", run(copies[name], "says"), expected)
            named = [i[3] for i in run(copies[name], "preview")["items"] if i[:3] == ["conflict", "place", "P"]]
            check(f"e) {name}: a conflict", named, [["description"]] if name != "rooms" else [])

        print("f) what B must not forget")
        check("f) the pieces of players", run(copies["pieces"], "pieces"), [2, 1])
        check("f) a hidden object", run(copies["hidden"], "hidden"), [True, "v1", None])
        check("f) older tables", run(copies["older"], "older_tables"), [True, []])
        for half in (1, 2):
            check(f"f) half {half} fails", run(copies[f"half-{half}"], "failing", half, noisy=True), [half, True])
        check("f) an ordinary world", run(house, "ordinary"), [])

        print("g) refused and failed")
        def refused(label, part, base=house, target=folder / "never", code=2, left=(), **more):
            said = create(base, target, **more)
            check(f"g) {label}", (said[0], part in said[1] or said[1]), (code, True))
            check(f"g) {label}: nothing is left", [p.name for p in (folder / "never", folder / "never.creating") if p.exists()], list(left))
        refused("the base is a variant", "is a variant itself", base=five)
        empty = folder / "empty"
        empty.mkdir()
        refused("no export", "no build export", base=empty)
        refused("no world", "no build export", base=folder / "nowhere")
        refused("relative base", "no absolute path", base="house")
        refused("relative target", "no absolute path", target="never")
        refused("no name", "needs a name", name="  ")
        refused("no port", "is no port", port=70000)
        said = create(house, folder / "never", "--instance", str(folder / "nowhere"))
        check("g) no instance folder", (said[0], f"The instance folder {folder / 'nowhere'} is not there" in said[1] or said[1], (folder / "never").exists()), (2, True, False))
        (folder / "other instance").mkdir()
        said = create(house, folder / "with-instance", "--instance", "other instance")
        check("g) the copy is one of the folder that was named", (said[0], said[0] or shlex.split(printed(said[1])[1])), (0, ["cp", "-a", str(folder / "other instance"), str(folder / "with-instance-run/instance")]))
        shutil.rmtree(folder / "with-instance", ignore_errors=True)
        refused("not empty", "not empty", target=base)
        (folder / "file").write_text("x")
        refused("a file", "not empty", target=folder / "file")
        refused("inside the base", "in each other", target=house / "new")
        refused("above the base", "in each other", target=folder)
        refused("the base itself", "in each other", target=house)
        refused("in the program", "program folder", target=worlds.ROOT / "static/zz-never")
        refused("in another world", "is a world already", target=five / "deep/never")
        program = folder / "program"
        (program / "static").mkdir(parents=True)
        (program / "worlds").mkdir()
        (program / "instance").mkdir()
        check("g) where in the program", run(empty, "in_program", house, program),
              [{"": True, "worlds": True, "worlds/deep/winter": True, "static/winter": True, "winter": True, "worlds/winter": "yes"}, ["winter"]])
        ignored = [f"worlds/{name}" for name in ("zz-winter/variant.json", "zz-winter/world.db", "zz-winter/.variant/backups/1.db", "zz-winter-run/instance/config.json",
                                                 "zz-winter-run/instance/secrets.json", "zz-winter.creating/variant.json")]
        check("g) git ignores all of it", subprocess.run(["git", "check-ignore", *ignored], cwd=ROOT, capture_output=True, text=True).stdout.split(), ignored)
        current = json.loads((house / "build_export/current.json").read_text())["number"]
        path = house / f"build_export/exports/{current}/manifest.json"
        original = path.read_bytes()
        for label, part, change in (("another engine", "other code", {"engine": {"schema_version": 3, "fingerprint": "f" * 64}}), ("an older format", "Write a new one there", {"format": 1}),
                                    ("a strange marker", "no done-marker", {"markers": {"world_kv": {"world_frozen": "1"}, "schema_meta": {}}})):
            path.write_text(json.dumps({**json.loads(original), **change}))
            refused(label, part)
        path.write_bytes(original)
        blob = house / "build_export/blobs" / json.loads(original)["files"]["world_gallery/P/2.png"]["sha256"]
        content = blob.read_bytes()
        blob.write_bytes(content[::-1])
        refused("a damaged file", "damaged")
        blob.write_bytes(content)
        (folder / "never.creating").mkdir()
        (folder / "never.creating/kept").write_text("x")
        refused("another creation", "is being created right now", left=["never.creating"])
        check("g) whose folder stays", (folder / "never.creating/kept").exists())
        shutil.rmtree(folder / "never.creating")
        (folder / "never-run").mkdir()
        refused("a run folder that is there", "never-run is there already")
        (folder / "never-run").rmdir()
        refused("a name for what is half made", "cannot end with .creating", target=folder / "never.creating")
        refused("a file in the way", "Failed", target=folder / "file" / "new", code=1)
        neighbours = worlds.list_dir(folder)
        check("g) a full disk", run(empty, "full_disk", house, folder / "never", instance, noisy=True), ["No space left on device", 2])
        check("g) a full disk: nothing is left, everything else is", worlds.list_dir(folder), neighbours)

        (folder / "there").mkdir()
        check("g) a full disk, far down", run(empty, "full_disk", house, folder / "there/far/down/never", instance, noisy=True), ["No space left on device", 2])
        check("g) a full disk, far down: the folders that were made go, the one that was there stays", worlds.list_dir(folder / "there"), [])
        check("g) no folder for the world itself", run(empty, "no_folder", house, folder / "there/far/down/never", instance, noisy=True), "Permission denied")
        check("g) no folder for the world itself: those above go as well", worlds.list_dir(folder / "there"), [])
        flushed = folder / "there/new/flushed"
        check("g) the last flush fails: the world is there, and that is what is said", run(empty, "flush_fails", house, flushed, instance, noisy=True), [str(flushed), True])
        half = worlds.copy_world(fresh, "fresh.creating")
        boot = Boot(half)
        check("g) no server starts on a half-made world", (boot.health, f"VariantUnfinished: {half} is a variant that is being created" in boot.said), (None, True))
        check("g) and it says so to whoever creates one", "Nobody may start a server" in text)

        print("h) texture folders of old worlds")
        for world in (house, five):
            (world / "surface_textures").mkdir()
            (world / "surface_textures" / f"zz-{world.name}.png").write_text("texture")
        check("h) a variant looks at itself only", (run(five, "textures"), worlds.list_dir(house / "surface_textures")), (["zz-five.png"], ["zz-house.png"]))
        check("h) an ordinary world as ever", run(house, "textures"), ["zz-five.png", "zz-house.png"])
        beside = program / "worlds"
        shutil.rmtree(beside)
        shutil.copytree(house, beside / "house")
        shutil.copytree(house, beside / "third")
        shutil.copytree(five, beside / "five")
        said = json.loads((five / "variant.json").read_text())
        (beside / "five/variant.json").write_text(json.dumps({**said, "base": str(beside / "house")}))
        for world in worlds.list_dir(beside):
            worlds.put(beside / world, "items/item_zz/1.png", "picture")
            worlds.put(beside / world, "model_capabilities.json", "{}")
        for world, expected in (("five", ["five", "third"]), ("house", ["five", "house", "third"])):
            check(f"h) pictures of items and old capabilities, from {world}", run(beside / world, "neighbours"), [expected, expected])
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        worlds.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
