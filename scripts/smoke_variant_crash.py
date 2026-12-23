#!/usr/bin/env python3
"""Smoke: a sync that breaks off anywhere leaves the old world or the new one, never something between (app/core/variant_apply.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_crash.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4 and acceptance point 5. The worlds are those of smoke_variant_sync.py: a variant
that is about to take over export 2 of its base. The process of the sync ends with os._exit at one point; no finally runs. Then a new process
calls recover(), as a boot does before it reads the config, and settle_freeze() afterwards.

  died after          the world on the disk             recover()    then
  the freeze          old                               dropped      old
  the staging         old, with a staging folder        dropped      old
  the commit          rows new, files old               finished     new
  rename 1 of n       rows new, one file new            finished     new
  rename n of n       new, and nobody noted it          finished     new

"new" is the world of a sync nobody disturbed: the same units, the same files. Each time: the world was running and runs again; recover() itself leaves
the freeze flag alone, and says so by what is owed; a second recover() says "nothing"; the next sync has nothing to do after "finished" and does
everything after "dropped". Who stood in a place that went is put where they belong by the repairs of every boot. Frozen before: frozen afterwards, too (at two of the points).
A recover() that dies in the middle is finished by the next one. One that meets a broken disk raises, and the world stays "committed".
It needs neither config nor models, and an ordinary world, one without a database and one from before the tables are "nothing", untouched.
What an undo leaves when it breaks off after its commit is finished the same way.
A staged file that is gone at recovery is an error of its own (StagedMissing), again each time, after all the others are in place: the sync stays
"committed", is nowhere called done or kept, and no other one starts. With the file back in place it is finished.
Every folder that a sync makes is flushed in the folder above it, up to the world: else a power cut takes the folder with what was renamed into it.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check
DEAD = 77


def dies(root, where, action="sync", frozen=""):
    """Run a sync and end the process at one point of it."""
    from app.core import variant_apply, variant_sync
    from app.models.world import set_world_frozen
    if frozen:
        set_world_frozen(True)
    replace, moved = os.replace, []

    def last(function):
        def then(*args, **kwargs):
            function(*args, **kwargs)
            os._exit(DEAD)
        return then

    def rename(source, target, **kwargs):
        out = replace(source, target, **kwargs)
        if "/.variant/staging/" in str(source) and not Path(source).name.startswith("."):
            moved.append(target)
            if where == "first rename":
                os._exit(DEAD)
        return out

    if where == "freeze":
        variant_apply.backup = lambda *args: os._exit(DEAD)
    if where == "staging":
        variant_apply.Staging.stage = last(variant_apply.Staging.stage)
        variant_sync.Staging = variant_apply.Staging
    if where == "commit":
        variant_apply.place_files = lambda *args: os._exit(DEAD)
    if where == "first rename":
        variant_apply.os.replace = rename
    if where == "last rename":
        place_files = variant_apply.place_files

        def dies_at_the_first_flush(*args):
            variant_apply.sync_dir = lambda folder: os._exit(DEAD)
            return place_files(*args)
        variant_apply.place_files = dies_at_the_first_flush
    getattr(variant_sync, action)()
    return "survived"


def recover(root, how=""):
    """What a boot does first. No world is opened."""
    from app.core import variant_apply
    replace, count = os.replace, []

    def failing(source, target, **kwargs):
        if "/.variant/staging/" in str(source):
            count.append(target)
            if len(count) == 2:
                if how == "die":
                    os._exit(DEAD)
                raise OSError(5, "Input/output error")
        return replace(source, target, **kwargs)
    if how:
        variant_apply.os.replace = failing
    try:
        said = variant_apply.recover(root)
    except OSError as e:
        said = f"{type(e).__name__} {e.strerror or e}"
    loaded = sorted(m for m in sys.modules if m == "app.core.config" or m == "app.core.db" or m.startswith("app.models"))
    return [said, loaded]


def flushed(root):
    """The folders a sync made and did not flush in the one above."""
    from app.core import variant_apply, variant_sync
    sync_dir, seen, made, mkdir = variant_apply.sync_dir, set(), set(), os.mkdir

    def noted(folder):
        seen.add(Path(folder))
        sync_dir(folder)

    def making(path, *args, **kwargs):
        mkdir(path, *args, **kwargs)
        made.add(Path(path))
    variant_apply.sync_dir, os.mkdir = noted, making
    variant_sync.sync()
    os.mkdir = mkdir
    return [len(made), sorted(str(folder.relative_to(root)) for folder in made if folder.is_relative_to(root) and folder.parent not in seen)]


def refused(root):
    from app.core import variant_sync
    try:
        return str(variant_sync.sync())
    except variant_sync.SyncBusy as e:
        return "busy: " + str(e)


def boot(root):
    """The repairs every server start runs, for who stood in a place that went."""
    from app.core.belonging import place_unplaced_characters
    from app.models.world import cleanup_orphan_location_references
    cleanup_orphan_location_references()
    return place_unplaced_characters()


def settle(root):
    from app.core import variant_sync
    from app.models.world import is_world_frozen
    before = is_world_frozen()
    variant_sync.settle_freeze()
    return [before, is_world_frozen()]


def run(root, role, *args, dead=False):
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *args], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    if dead:
        return done.returncode if done.returncode in (DEAD, 0) else done.stdout[-2000:] + done.stderr[-4000:]
    lines = [line for line in done.stdout.splitlines() if line.startswith("=> ")]
    if done.returncode or not lines:
        raise SystemExit(f"{role} in {root.name} failed ({done.returncode})\n{done.stdout[-2000:]}\n{done.stderr[-5000:]}")
    return json.loads(lines[-1][3:])


def state(root):
    """Units, files on the disk, and rows of play."""
    seen = run(root, "world_state")
    return {k: seen[k] for k in ("units", "lying", "standing")} | {"files": {p: worlds.meaning(root, p) for p in seen["files"]}}


def frozen_flag(root):
    conn = sqlite3.connect(root / "world.db")
    try:
        row = conn.execute("SELECT value FROM world_kv WHERE key='world_frozen'").fetchone()
        owed = conn.execute("SELECT status, was_frozen FROM variant_syncs WHERE was_frozen IS NOT NULL").fetchall()
        return row and row[0], [list(r) for r in owed]
    finally:
        conn.close()


def main():
    with tempfile.TemporaryDirectory(prefix="variant-crash-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        run(base, "make_base")
        ready = worlds.new_variant(folder, base, "ready", json.loads((base / "build_export/world.json").read_text())["id"])
        run(ready, "fill"), run(ready, "play"), run(base, "change_base")
        old = state(ready)
        whole = worlds.copy_world(ready, "whole")
        run(whole, "again")
        new = state(whole)
        check("old and new differ", (old["units"] != new["units"], old["files"] != new["files"], old["lying"] != new["lying"]), (True, True, True))

        def after(label, root, said, expected, owed_status, was_frozen=False):
            check(f"{label}: frozen, and owed", frozen_flag(root), ("1", [[{"dropped": "staging", "finished": "committed"}[said], int(was_frozen)]]))
            check(f"{label}: recover", run(root, "recover"), [said, []])
            check(f"{label}: the flag is still as it was, and still owed", frozen_flag(root), ("1", [[owed_status, int(was_frozen)]]))
            check(f"{label}: a second recover", run(root, "recover"), ["nothing", []])
            check(f"{label}: the freeze is settled", (run(root, "settle"), frozen_flag(root)), ([True, was_frozen], ("1" if was_frozen else "0", [])))
            now = state(root)
            for part, value in expected.items():
                check(f"{label}: {part}", now[part] == value or worlds.only_in(now[part], value), True)
            check(f"{label}: nothing is left over", worlds.list_dir(root / ".variant/staging"), [])

        for where, said in (("freeze", "dropped"), ("staging", "dropped"), ("commit", "finished"), ("first rename", "finished"), ("last rename", "finished")):
            root = worlds.copy_world(ready, "after-" + where.replace(" ", "-"))
            check(f"died after the {where}", run(root, "dies", where, dead=True), DEAD)
            after(where, root, said, old if said == "dropped" else {k: v for k, v in new.items() if k != "standing"}, "failed" if said == "dropped" else "done")
            check(f"{where}: who stood in the quarry goes home", run(root, "boot"), {} if said == "dropped" else {worlds.WHO[1]: "home"})
            check(f"{where}: the next sync", run(root, "again")["written"], said == "dropped")
            check(f"{where}: and then the world is the new one", {k: v for k, v in state(root).items()} == new, True)
        for where, said in (("staging", "dropped"), ("commit", "finished")):
            root = worlds.copy_world(ready, "frozen-" + where)
            check(f"frozen before, died after the {where}", run(root, "dies", where, "sync", "frozen", dead=True), DEAD)
            after(f"frozen, {where}", root, said, {}, "failed" if said == "dropped" else "done", was_frozen=True)

        root = worlds.copy_world(ready, "twice")
        check("died after the commit", run(root, "dies", "commit", dead=True), DEAD)
        check("recover meets a broken disk", (run(root, "recover", "broken"), frozen_flag(root)[1]), (["OSError Input/output error", []], [["committed", 0]]))
        check("recover dies in the middle", run(root, "recover", "die", dead=True), DEAD)
        after("the third recover", root, "finished", {k: v for k, v in new.items() if k != "standing"}, "done")

        root = worlds.copy_world(ready, "lost")
        check("died after the commit, and a new file is lost", run(root, "dies", "commit", dead=True), DEAD)
        lost = "world_gallery/P/2.png"
        content = next((root / ".variant/staging").rglob("2.png"))
        content.rename(folder / "found.png")
        for time in ("first", "second"):
            check(f"lost: the {time} recover", run(root, "recover"), [f"StagedMissing 1 new files are lost: {lost}", []])
        conn = sqlite3.connect(root / "world.db")
        rows = (conn.execute("SELECT status FROM variant_syncs ORDER BY id DESC LIMIT 1").fetchall(), conn.execute("SELECT path FROM variant_files WHERE state='staged'").fetchall(),
                conn.execute("SELECT path FROM variant_files WHERE state='kept'").fetchall())
        conn.close()
        check("lost: not done, not kept, and only this one is missing", rows, ([("committed",)], [(lost,)], []))
        check("lost: no other sync starts", run(root, "refused"), f"busy: The files of the last sync are not all in place yet: 1 new files are lost: {lost}")
        shutil.copy(folder / "found.png", root / lost)
        after("lost, and found again", root, "finished", {k: v for k, v in new.items() if k != "standing"}, "done")
        made, open_ones = run(worlds.copy_world(ready, "flushing"), "flushed")
        check("every new folder is flushed in the one above", (made > 5, open_ones), (True, []))

        root = worlds.copy_world(whole, "undoing")
        check("an undo dies at its first rename", run(root, "dies", "first rename", "undo", dead=True), DEAD)
        after("undo", root, "finished", {k: v for k, v in old.items() if k != "standing"}, "done")

        plain = folder / "plain"
        plain.mkdir()
        check("a folder without anything", (run(plain, "recover"), worlds.list_dir(plain)), (["nothing", []], []))
        (plain / ".variant").mkdir()
        check("without a database", (run(plain, "recover"), worlds.list_dir(plain)), (["nothing", []], [".variant"]))
        sqlite3.connect(plain / "world.db").close()
        check("without the tables", (run(plain, "recover"), (plain / "world.db").stat().st_size), (["nothing", []], 0))
        bytes_before = worlds.files(base, but=())
        check("an ordinary world", (run(base, "recover"), worlds.files(base, but=()) == bytes_before), (["nothing", []], True))
        shutil.rmtree(plain)
    print(f"\n{len(worlds.FAILURES)} failures" if worlds.FAILURES else "\nall ok")
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root, name = Path(sys.argv[2]), sys.argv[3]
        if name != "recover":
            from app.core import paths
            paths.init(world_root)
            worlds.open_world(world_root)
        answer = {**worlds.ROLES, "dies": dies, "recover": recover, "settle": settle, "boot": boot, "flushed": flushed, "refused": refused}[name](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
