#!/usr/bin/env python3
"""Measure what a variant costs a world: its export, a new variant, syncs, preview, undo, marks and hints, on a COPY of the world.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/measure_variant_sync.py --world <copy of a world folder> --work <empty folder> [--release-all]

  --world  the copy, made while no server had the world open (cp -a). It is written to: an export goes into its build_export/, and the name of one place and the position of one
           prop change for a moment. At the end both are put back, and every row and file is compared with what was there before.
  --work   where the variant and a server folder without keys are made: empty or missing, on a disk with room for the world.
  --release-all  besides: release every character that may come, sync, and undo it again. Afterwards it says who came, and who did not and why.

Refused, before anything is written: a world a server has open, or that lies in worlds/ of a program folder, where the real ones are; a database that is a symbolic
link or has a second hard link, because writing it writes another world; a variant; a work folder that is not empty,
not writable, or in the world; too little space. Afterwards what this script made is gone: the variant, and the export unless the copy had one before.

Nothing is started but this script itself: no server, no scheduler; what starts a job is replaced, and no connection leaves a process of it, that of the creation included. When a step fails, or the process that has the
base open dies, the name and the position are put back all the same, by another process if need be, and everything is compared; what could not be put back is said.

The columns: seconds of the call; MB and files this step added to the export or the variant (with the backup of the database); what it said. Files the machine has read before come out of memory: a step on a
world nobody has read lately takes longer the first time. The snapshot at the beginning reads the database, but of the files only size and times.

Exit code: 0 done, 1 something is not as it was, or failed, 2 refused.
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
EXPORT, WORK = "build_export", ".variant"
#: Beside the export: the database is compared row by row, and opening it moves its -wal into it.
NOT_COMPARED = (EXPORT, "world.db", "world.db-wal", "world.db-shm")
#: A server writes that it is alive every 10 seconds.
ALIVE_S = 12
RESERVE = 200_000_000
INSTANCE = {"providers": [], "llm_routing": [], "image_generation": {"enabled": False, "backends": []}, "tts": {"enabled": False}, "embedding": {"backend": "external"}}


class Refused(Exception):
    pass


def say(text):
    print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)


def mb(size):
    return f"{size / 1e6:,.1f} MB"


# --- what is refused ---------------------------------------------------------------------------------------------------

def open_files(process):
    """What the process holds open; a file it closes while we look is no longer one of them."""
    for one in (process / "fd").iterdir():
        try:
            yield os.readlink(one)
        except FileNotFoundError:
            pass


def users_of(world):
    """The processes that have this world: by STORAGE_DIR, by an open file, or a server that does not let us look."""
    found = []
    for process in Path("/proc").glob("[0-9]*"):
        if int(process.name) == os.getpid():
            continue
        try:
            command = (process / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue        # it has ended
        try:
            env = dict(line.partition(b"=")[::2] for line in (process / "environ").read_bytes().split(b"\0"))
            storage = env.get(b"STORAGE_DIR", b"").decode(errors="replace")
            named = storage and (process / "cwd").resolve().joinpath(storage).resolve() == world
            held = any(Path(target).is_relative_to(world) for target in open_files(process))
        except (FileNotFoundError, ProcessLookupError):
            continue        # it has ended while we looked
        except OSError:
            named, held = "app.server:app" in command, False
        if named or held:
            found.append(f"{process.name} ({command.strip()[:80]})")
    return found


def check_world(world):
    if not (world / "world.db").is_file():
        raise Refused(f"{world} is no world: it has no world.db.")
    for name in ("world.db", "world.db-wal"):
        if (world / name).is_symlink():
            raise Refused(f"{world / name} is a symbolic link: writing it writes the world it leads to. Make a real copy (cp -aL).")
        if (world / name).exists() and (links := (world / name).stat().st_nlink) > 1:
            raise Refused(f"{world / name} has {links} hard links: writing it writes the other one too. Make a real copy (cp -a).")
    if world.parent.name == "worlds" and (world.parent.parent / "app" / "server.py").is_file():
        raise Refused(f"{world} is one of the worlds of a program folder. Make a copy somewhere else.")
    if os.path.lexists(world / "variant.json"):
        raise Refused(f"{world} is a variant. A variant has no export.")
    for folder in (world, world / "world.db", *(one for one in (world / EXPORT,) if one.exists())):
        if not os.access(folder, os.W_OK):
            raise Refused(f"{folder} cannot be written.")
    if users := users_of(world):
        raise Refused(f"{world} is in use by {', '.join(users)}.")

    def written():
        return {name: (world / name).stat().st_mtime_ns for name in ("world.db", "world.db-wal") if (world / name).exists()}
    before = written()
    if max(before.values()) / 1e9 > time.time() - 60:       # one in a container, or on another machine, is no process here
        say(f"the database is less than a minute old: is somebody writing it? {ALIVE_S} seconds …")
        time.sleep(ALIVE_S)
        if written() != before:
            raise Refused(f"The database of {world} is being written: a server has it open.")


def check_work(work, world):
    if work == world or work in world.parents or world in work.parents:
        raise Refused("The world and the work folder cannot lie in each other.")
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        raise Refused(f"{work} is not an empty folder.")
    above = next(folder for folder in (work, *work.parents) if folder.exists())
    if not os.access(above, os.W_OK | os.X_OK):
        raise Refused(f"{above} cannot be written.")
    return above


def check_space(world, above):
    """At most all files of the build and the characters go into the export, and once more into the variant."""
    from app.core import world_partition as partition
    build = sum(size_of(entry)[0] for entry in world.iterdir() if partition.side_of_entry(entry.name) in (partition.BUILD, partition.CHARACTER))
    database = sum((world / name).stat().st_size for name in ("world.db", "world.db-wal") if (world / name).exists())
    needs = {world: build + RESERVE, above: build + 5 * database + RESERVE}
    say(f"at most {mb(needs[world])} are needed in {world} and {mb(needs[above])} in the work folder, {mb(build)} of it for the files")
    if world.stat().st_dev == above.stat().st_dev:
        needs = {world: sum(needs.values())}
    for folder, need in needs.items():
        if (free := shutil.disk_usage(folder).free) < need:
            raise Refused(f"{folder}: {mb(need)} are needed, {mb(free)} are free.")


# --- what is there -----------------------------------------------------------------------------------------------------

def walk(folder):
    if folder.is_symlink() or not folder.is_dir():
        yield folder
        return
    for path, folders, names in os.walk(folder):
        yield from (Path(path, name) for name in names)
        yield from (Path(path, name) for name in folders if Path(path, name).is_symlink())


def size_of(folder):
    """[bytes, files]"""
    sizes = [path.lstat().st_size for path in walk(folder)] if folder.exists() else []
    return [sum(sizes), len(sizes)]


def rows_of(world):
    """Table -> how many rows, and a sum over their hashes. The program does not have the world open."""
    conn = sqlite3.connect(world / "world.db")
    try:
        out = {}
        for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            count = total = 0
            for row in conn.execute(f'SELECT * FROM "{name}"'):
                count, total = count + 1, (total + int.from_bytes(hashlib.sha256(repr(row).encode()).digest(), "big")) % 2 ** 256
            out[name] = (count, total)
        return out
    finally:
        conn.close()


def files_of(world):
    """Path -> size and times. The time of the last change of any kind cannot be set back, so no content has to be read."""
    return {path.relative_to(world).as_posix(): (said.st_size, said.st_mtime_ns, said.st_ctime_ns)
            for entry in world.iterdir() if entry.name not in NOT_COMPARED for path in walk(entry) for said in [path.lstat()]}


def differing(one, other):
    return sorted(name for name in {**one, **other} if one.get(name) != other.get(name))


# --- in a world: a process that has it open, asked line by line -----------------------------------------------------------

def frame(instance):
    """No connection, no job, and in this folder an instance that knows no backend, no provider and no key."""
    (instance / "config.json").write_text(json.dumps(INSTANCE))
    os.environ["INSTANCE_DIR"] = str(instance)
    import socket

    def nobody(*args, **more):
        raise ConnectionRefusedError("this script talks to nobody")
    socket.socket.connect = socket.socket.connect_ex = nobody
    from smoke_variant_sync import no_jobs
    no_jobs()


def open_world(root, work):
    os.environ["STORAGE_DIR"] = str(root)
    instance = Path(tempfile.mkdtemp(prefix="instance-", dir=work))
    frame(instance)
    from app.core import config, db, paths
    paths.init(root), paths.init_instance(instance)
    db.init_schema()
    config.load(root / "config.json")


def opened(root):
    return ""


def export(root):
    from app.core import build_export
    done = build_export.write_export()
    return f"export {done['number']}: {done['files']:,} files, {mb(done['bytes'])}" if done["written"] else "nothing written"


def look(root):
    from app.core import build_export
    return build_export.tick()


def change(root):
    """Another name for the place with the most rooms, another position for a prop -> [what is there, what shall be]. By column, so that nothing else of a row changes. Writes nothing."""
    from app.core.db import get_connection
    conn, old, new = get_connection(), [], []
    if place := conn.execute("SELECT l.id, l.name, l.meta FROM locations l LEFT JOIN rooms r ON r.location_id=l.id GROUP BY l.id ORDER BY COUNT(r.id) DESC, l.id LIMIT 1").fetchone():
        ident, name, meta = place       # a place is one document; the column beside it repeats its name
        old += [["locations", "name", ident, name], ["locations", "meta", ident, meta]]
        new += [["locations", "name", ident, f"{name} (measured)"], ["locations", "meta", ident, json.dumps({**json.loads(meta), "name": f"{name} (measured)"}, ensure_ascii=False)]]
    if prop := conn.execute("SELECT id, x FROM world_props ORDER BY id LIMIT 1").fetchone():
        old.append(["world_props", "x", prop[0], prop[1]])
        new.append(["world_props", "x", prop[0], prop[1] + 0.5])
    return [old, new]


def put(root, values):
    from app.core.db import transaction
    with transaction() as conn:
        for table, column, ident, value in values:
            conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (value, ident))


def own_things(root):
    """What marks and hints have to look at: a place with another name, and one more of the same prop where one stands already, on the map and in a room."""
    import copy
    from app.models import world, world_props
    said, props = [], world_props.list_world_props()
    if props:
        world_props.save_world_prop({**{key: value for key, value in props[0].items() if key != "id"}})
        said.append("a prop on the map")
    places = sorted(world.list_locations(), key=lambda place: -len(place.get("rooms") or []))
    if places:
        place = copy.deepcopy(places[0])
        place["name"] = f"{place['name']} (own)"
        for room in place.get("rooms") or []:
            if standing := (room.get("layout") or {}).get("props"):
                standing.append({**standing[0], "id": "measured-1"})
                said.append("a prop in a room")
                break
        world.upsert_location(place, sync_world=False)
        said.append("the name of a place")
    return ", ".join(said) or "nothing to change"


def _counts(said):
    return ", ".join(f"{key} {value}" for key, value in said.items() if value and isinstance(value, int)) or "nothing"


def preview(root):
    from app.core import variant_page
    return ", ".join(f"{one['count']} {one['kind']} {one['change']}" for one in variant_page.look_ahead()["groups"]) or "nothing"


def sync(root):
    from app.core import variant_sync
    done = variant_sync.sync()
    return ("written: " + _counts(done.get("counts") or {})) if done["written"] else "nothing written"


def undo(root):
    from app.core import variant_undo
    done = variant_undo.undo()
    return f"{done['restored']} objects, {len(done['kept'])} kept"


def marks(root):
    from app.core import variant_marks
    return _counts({kind: len(ids) for kind, ids in variant_marks.marks()["marks"].items()})


def media(root):
    from app.core import variant_media
    return f"{len(variant_media.rows()['rows'])} rows"


def release_all(root):
    """Every character that may come, a leader before its bodies."""
    from app.core import variant_release
    done, tried = [], set()
    while ready := [row["name"] for row in variant_release.listed() if row["can_release"] and row["name"] not in tried]:
        tried.update(ready)
        for name in ready:
            variant_release.release(name)
            done.append(name)
    return f"{len(done)} released"


def who_came(root):
    """[who is here, [who is not, why]]"""
    from app.core import variant_release
    rows = variant_release.listed()
    came = [row["name"] for row in rows if row["came"] and not row["blocked"]]
    return [came, [[row["name"], row["refusal"] or row["blocked"] or str(row["why_not"] or "no reason given")] for row in rows if row["name"] not in came]]


def hints(root):
    from app.core import variant_apply, variant_hints
    from app.core.db import get_connection
    from app.core.variant_plan import read_world
    conn = get_connection()
    return f"{len(variant_hints.hints(variant_apply.read_base(conn), read_world(conn, root)))} hints"


def close(root):
    from app.core.db import get_connection
    get_connection().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return ""


ROLES = {role.__name__: role for role in (opened, export, look, change, put, own_things, preview, sync, undo, marks, media, hints, release_all, who_came, close)}


def serve(root, work):
    open_world(root, work)
    for line in sys.stdin:
        role, args = json.loads(line)
        begun = time.perf_counter()
        said = ROLES[role](root, *args)
        print("=> " + json.dumps([time.perf_counter() - begun, said], default=str), flush=True)


class World:
    """A world that is open in a process of its own, as in a server."""

    def __init__(self, root, work, log):
        self.root, self.log = root, log
        env = {**{key: value for key, value in os.environ.items() if key not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)}
        with log.open("a") as out:
            self.process = subprocess.Popen([sys.executable, __file__, "--in", str(root), str(work)], cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out, text=True,
                                            start_new_session=True)     # Ctrl-C is for this script, which has to put something back first

    def ask(self, role, *args):
        self.process.stdin.write(json.dumps([role, args]) + "\n")
        self.process.stdin.flush()
        for line in self.process.stdout:
            if line.startswith("=> "):
                return json.loads(line[3:])
        raise RuntimeError(f"{role} failed in {self.root}:\n{self.log.read_text()[-3000:]}")

    def end(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(600)      # what it was asked for before it was stopped is still to be done
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


# --- the measuring -----------------------------------------------------------------------------------------------------

class Table:
    def __init__(self):
        self.rows, self.notes = [], []

    def step(self, name, folder, call):
        """folder: whose size the step changes, None when it only reads."""
        say(f"{name} …")
        before = size_of(folder) if folder else [0, 0]
        begun = time.perf_counter()
        seconds, said = call()
        seconds = time.perf_counter() - begun if seconds is None else seconds
        after = size_of(folder) if folder else [0, 0]
        self.rows.append((name, f"{seconds:.2f}", f"{(after[0] - before[0]) / 1e6:,.1f}" if folder else "–", f"{after[1] - before[1]:,}" if folder else "–", str(said)))
        say(f"    {seconds:.2f} s  {said}")

    def show(self):
        rows = [("Step", "Seconds", "MB", "Files", "Said"), *self.rows]
        wide = [max(len(row[i]) for row in rows) for i in range(4)]
        print()
        for row in rows:
            print(f"{row[0]:<{wide[0]}}  {row[1]:>{wide[1]}}  {row[2]:>{wide[2]}}  {row[3]:>{wide[3]}}  {row[4]}")
        print("\n".join(["", *self.notes]))


def create(world, target, log):
    env = {**{key: value for key, value in os.environ.items() if key not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)}
    with log.open("a") as out:
        done = subprocess.run([sys.executable, __file__, "--create", str(world), str(target)], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=out, text=True)
    said = next((line[3:] for line in done.stdout.splitlines() if line.startswith("=> ")), "")
    if done.returncode or not said:
        raise RuntimeError(f"creating the variant failed:\n{log.read_text()[-3000:]}")
    return None, json.loads(said)


def create_here(world, target):
    """The other side of create(): scripts/create_variant.py without its arguments, in the frame of the other steps."""
    instance = Path(tempfile.mkdtemp(prefix="instance-", dir=target.parent))
    frame(instance)
    from app.core.variant_create import create as build
    made = build(world, target, "Measured")
    print("=> " + json.dumps(f"{made['files']} files, {mb(made['bytes'])}, {made['seconds']} s"), flush=True)


def put_back(base, changed, run, world):
    """The values that were there, by the process that has the base open, or by a new one -> what could not be put back."""
    try:
        try:
            base.ask("put", changed)
        except (OSError, RuntimeError, ValueError):     # it has died
            base.end()
            base = run(world)
            base.ask("put", changed)
        base.ask("close")
        return []
    except Exception as e:  # noqa: BLE001 — the comparison follows, and what is left is said
        print(f"Failed: what was changed could not be put back: {type(e).__name__}: {e}", file=sys.stderr)
        return changed


def measure(world, work, table, release_all=False):
    """-> whether all of it went well and the world is as it was."""
    target, log = work / "variant", work / "log.txt"
    blobs, had_export = world / EXPORT, (world / EXPORT).exists()
    say("what is there: every row, and size and times of every file …")
    rows, files = opened_rows, opened_files = rows_of(world), files_of(world)
    say(f"    {sum(count for count, _ in rows.values()):,} rows, {len(files):,} files" + (", and an export: the first one below writes only what is new" if had_export else ""))
    running, changed, base, failed = [], None, None, False

    def run(root):
        running.append(World(root, work, log))
        return running[-1]
    try:
        table.step("open the world", None, lambda: (None, run(world).ask("opened")[1]))
        base = running[0]
        # what opening alone does to a world of an older program: its migrations
        opened_rows, opened_files = rows_of(world), files_of(world)
        table.step("first export", blobs, lambda: base.ask("export"))
        table.step("export, nothing changed", blobs, lambda: base.ask("export"))
        table.step("automatic check, the first", None, lambda: base.ask("look"))
        table.step("automatic check, the next", None, lambda: base.ask("look"))
        table.step("create the variant", work, lambda: create(world, target, log))
        table.step("open the variant", None, lambda: (None, run(target).ask("opened")[1]))
        variant = running[1]
        table.step("sync, nothing changed", target, lambda: variant.ask("sync"))
        changed, new = base.ask("change")[1]        # known before it is written: whoever stops the script gets it back
        base.ask("put", new)
        table.step("export, a place and a prop changed", blobs, lambda: base.ask("export"))
        table.step("preview of that", None, lambda: variant.ask("preview"))
        table.step("sync of that", target, lambda: variant.ask("sync"))
        table.step("undo of that", target, lambda: variant.ask("undo"))
        say(f"changed in the variant: {variant.ask('own_things')[1]}")
        for name, role in (("hints", "hints"), ("marks", "marks"), ("media", "media"), ("preview with own versions", "preview")):
            table.step(name, None, lambda: variant.ask(role))
            table.step(f"{name}, again", None, lambda: variant.ask(role))
        table.step("sync with own versions", target, lambda: variant.ask("sync"))
        if release_all:
            table.step("release every character", None, lambda: variant.ask("release_all"))
            table.step("sync that brings them", target, lambda: variant.ask("sync"))
            came, others = variant.ask("who_came")[1]
            table.step("undo of the characters", target, lambda: variant.ask("undo"))
            table.notes += [f"Came: {', '.join(came) or 'nobody'}", *(f"Did not come: {name}: {why}" for name, why in others)]
        variant.ask("close")
    except Exception as e:  # noqa: BLE001 — what failed is told, and the copy is put back and compared all the same
        print(f"Failed: {type(e).__name__}: {e}", file=sys.stderr)
        failed = True
    finally:
        try:
            stays = put_back(base, changed, run, world) if changed else []
            if not changed and base and base.process.poll() is None:
                base.ask("close")
        finally:
            for one in running:
                one.end()
            if not had_export:
                shutil.rmtree(blobs, ignore_errors=True)
    say("the same again, to compare …")
    now_rows, now_files = rows_of(world), files_of(world)
    if by_opening := [*differing(rows, opened_rows), *differing(files, opened_files)]:
        print(f"\nOnly opening the world with this program changed: {', '.join(by_opening[:20])}. A server does the same at its start.")
    for row in stays:
        print(f"  still changed: {row[0]}.{row[1]} of {row[2]}; it was {str(row[3])[:200]}")
    left = [*differing(opened_rows, now_rows), *differing(opened_files, now_files)]
    print(f"\nNOT as it was: {', '.join(left[:20])}" if left else f"\nEvery row and every file of the copy is as it was, apart from {EXPORT}/ ({'three newer exports at most' if had_export else 'removed again'}).")
    return not left and not failed


def main():
    parser = argparse.ArgumentParser(description="Measure what a variant costs, on a copy of a world.")
    parser.add_argument("--world", required=True, type=Path, help="copy of a world folder")
    parser.add_argument("--work", required=True, type=Path, help="empty folder")
    parser.add_argument("--release-all", action="store_true", help="release every character that may come, sync, undo")
    args = parser.parse_args()
    world, work = args.world.resolve(), args.work.resolve()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))       # so that the copy is put back and what was made is removed
    try:
        above = check_work(work, world)
        check_world(world)
        check_space(world, above)
    except Refused as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    was_there, table = work.exists(), Table()
    work.mkdir(parents=True, exist_ok=True)
    own = Path(tempfile.mkdtemp(prefix="measured-", dir=work))
    try:
        same = measure(world, own, table, args.release_all)
    except Exception as e:  # noqa: BLE001 — the exit code says it, the text says what
        print(f"Failed: {type(e).__name__}: {e}", file=sys.stderr)
        same = False
    finally:
        shutil.rmtree(own, ignore_errors=True)
        if not was_there:
            work.rmdir()
    table.show()
    return 0 if same else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        serve(Path(sys.argv[2]), Path(sys.argv[3]))
        os._exit(0)
    if sys.argv[1:2] == ["--create"]:
        create_here(Path(sys.argv[2]), Path(sys.argv[3]))
        os._exit(0)
    sys.exit(main())
