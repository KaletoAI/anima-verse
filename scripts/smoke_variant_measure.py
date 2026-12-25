#!/usr/bin/env python3
"""Smoke: the measuring script leaves the copy of a world as it was, also when it fails, and releases every character that may come (scripts/measure_variant_sync.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_measure.py

THE WORLD: that of smoke_variant_sync.make_base(), with demo-old (30, may come), demo-body (another body of demo-old, may come once the leader may) and demo-young (no age, may not). No server, no job.
a) REFUSED (2), nothing written: a world.db that is a symbolic link, and one with a second hard link: the row the script changes would change in the other folder as well.
b) ALL OF IT with --release-all: 0. Two come, one does not and it says why; undone again. The copy says the same as before, and the work folder is gone.
c) CREATING the variant happens in the frame of the other steps: a connection it tries is refused, and its instance folder is the empty one of this script.
d) THE PROCESS OF THE BASE DIES right after the place was changed: 1, it is put back by another process, and the comparison is made. When no other process can be started, 1, the comparison is made and the
   names of what is left are said: the row of the place, twice (name and meta); this world has no prop on the map.
e) A SERVER OF ANOTHER WORLD that opens and closes files all the time (its command says app.server:app) is no user of this one, however often
   we look: a descriptor that is gone when it is read is a closed file, not a server that does not let us look. While it holds a file of this
   world it is the one user. A server that does not let us look (PR_SET_DUMPABLE 0, as one of another group or namespace) counts as a user: 1.

A server that was running before this check cannot have a world made here, yet by the rule of e) it would refuse b) and d) when it does not let us look (a server of start.sh
in the group render, one a check left behind). So the measured script is told which processes were there before, and leaves only those out; e) asks users_of() as it is.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
#: The processes that were there before this check made its world.
BEFORE = {int(one.name) for one in Path("/proc").glob("[0-9]*")}


def people(root):
    assert gate.make("demo-old", 30) and gate.make("demo-body", None, linked_to="demo-old") and gate.make("demo-young", None)


ROLES = {"people": people}


def measured(world, work, *more, fault=""):
    """-> (exit code, what it says). fault: "dies" | "dies for good", see d)."""
    done = subprocess.run([sys.executable, __file__, "--measure", fault, ",".join(map(str, BEFORE)), "--world", str(world), "--work", str(work), *more], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    return done.returncode, done.stdout + done.stderr


def with_fault(fault, before):
    """The script as it is, but the processes of ``before`` are no users, and with a fault the process of the base is killed when it is asked for the export after the change."""
    import measure_variant_sync as script
    look = script.users_of
    script.users_of = lambda world: [one for one in look(world) if int(one.split()[0]) not in before]
    ask, start, state = script.World.ask, script.World.__init__, {"changed": False, "dead": False}

    def dying(self, role, *args):
        if role == "put":
            state["changed"] = True
        elif role == "export" and state["changed"] and not state["dead"]:
            state["dead"] = True
            self.process.kill()
            self.process.wait()
        return ask(self, role, *args)

    def starting(self, *args):
        if state["dead"] and fault == "dies for good":
            raise OSError("no more processes")
        start(self, *args)
    if fault:
        script.World.ask, script.World.__init__ = dying, starting
    return script.main()


def framed(folder):
    """The side of the script that creates, with a creation that only looks around."""
    import socket
    import measure_variant_sync as script
    from app.core import variant_create

    def looks(*args):
        try:
            socket.create_connection(("127.0.0.1", 9), 1)
            tried = "connected"
        except ConnectionRefusedError as e:
            tried = "refused" if "talks to nobody" in str(e) else "went out"
        config = json.loads((Path(os.environ["INSTANCE_DIR"]) / "config.json").read_text())
        return {"files": 0, "bytes": 0, "seconds": f"{tried} and {'empty' if config == script.INSTANCE else 'real'}"}
    variant_create.create = looks
    script.create_here(folder / "base", folder / "target")


def content(world):
    conn = sqlite3.connect(world / "world.db")
    names = conn.execute("SELECT id, name, meta FROM locations ORDER BY id").fetchall(), conn.execute("SELECT id, x FROM world_props ORDER BY id").fetchall()
    conn.close()
    return names


def main():
    with tempfile.TemporaryDirectory(prefix="variant-measure-") as folder:
        folder = Path(folder)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        base = folder / "base"
        base.mkdir()
        worlds.run(base, "make_base", script=worlds.__file__)
        worlds.run(base, "people", script=__file__)
        shutil.rmtree(base / "build_export")        # it has none yet, so none may be left
        old = content(base)

        print("a) refused")
        linked = folder / "linked"
        linked.mkdir()
        (linked / "world.db").symlink_to(base / "world.db")
        code, said = measured(linked, folder / "work")
        check("a symbolic link", (code, "world.db is a symbolic link" in said or said[-300:]), (2, True))
        (linked / "world.db").unlink()
        os.link(base / "world.db", linked / "world.db")
        code, said = measured(linked, folder / "work")
        check("a second hard link", (code, "has 2 hard links" in said or said[-300:]), (2, True))
        (linked / "world.db").unlink()
        check("nothing was written", ((folder / "work").exists(), content(base) == old), (False, True))

        print("b) all of it")
        code, said = measured(base, folder / "work", "--release-all")
        check("done", (code, "is as it was" in said, (folder / "work").exists(), (base / "build_export").exists()), (0, True, False, False))
        check("who came", re.findall(r"^Came: (.*)$", said, re.M), ["demo-body, demo-old"])
        check("who did not, and why", [line for line in said.splitlines() if line.startswith("Did not come: demo-young: ")] != [], True)
        steps = [line for line in said.splitlines() if re.match("release every|sync that brings|undo of the characters", line)]
        check("three steps in the table", len(steps), 3)
        if code or len(steps) != 3:
            print(said[-3000:])

        print("c) the frame of the creation")
        done = subprocess.run([sys.executable, __file__, "--framed", str(folder)], cwd=ROOT, capture_output=True, text=True, timeout=600, env={**os.environ, "PYTHONPATH": str(ROOT)})
        check("no connection, an instance of its own", done.stdout.splitlines()[-1:], ['=> "0 files, 0.0 MB, refused and empty s"'])

        print("d) the process of the base dies")
        code, said = measured(base, folder / "work", fault="dies")
        check("put back all the same", (code, content(base) == old, "is as it was" in said), (1, True, True))
        broken = worlds.copy_world(base, "broken")
        code, said = measured(broken, folder / "work", fault="dies for good")
        check("said what is left", (code, "NOT as it was" in said, len(re.findall("^  still changed: ", said, re.M))), (1, True, 2))
        if worlds.FAILURES:
            print(said[-3000:])

        print("e) a busy server of another world")
        from measure_variant_sync import users_of
        busy = "import itertools, sys\nprint('up', flush=True)\nfor _ in itertools.count():\n    held = [open('/dev/null') for _ in range(50)]\n    del held"
        holds = "import sys, time\nheld = open(sys.argv[2])\nprint('up', flush=True)\ntime.sleep(600)"
        closed = "import ctypes, time\nassert ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) == 0\nprint('up', flush=True)\ntime.sleep(600)"
        for label, code, want in (("closing files", busy, 0), ("holding world.db", holds, 1), ("does not let us look", closed, 1)):
            server = subprocess.Popen([sys.executable, "-c", code, "app.server:app", str(base / "world.db")], stdout=subprocess.PIPE, text=True,
                                      env={k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")})
            try:
                server.stdout.readline()
                seen = {sum(one.startswith(f"{server.pid} ") for one in users_of(base.resolve())) for _ in range(40)}
            finally:
                server.kill()
                server.wait()
            check(label, seen, {want})
    print(f"{len(worlds.FAILURES)} failures" + "".join(f"\n  {label}" for label in worlds.FAILURES))
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        root, role, *args = sys.argv[2:]
        from app.core import paths
        paths.init(Path(root))      # open_world does it too; said here for smoke_scripts_storage_lint.py
        worlds.open_world(Path(root))
        print("=> " + json.dumps(ROLES[role](Path(root), *args)))
    elif sys.argv[1:2] == ["--framed"]:
        framed(Path(sys.argv[2]))
    elif sys.argv[1:2] == ["--measure"]:
        fault, before = sys.argv[2], {int(one) for one in sys.argv[3].split(",")}
        del sys.argv[1:4]
        sys.exit(with_fault(fault, before))
    else:
        sys.exit(main())
