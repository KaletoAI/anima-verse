#!/usr/bin/env python3
"""Smoke: nothing an export or the journal says leads a sync out of the build folders (app/core/variant_paths.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_paths.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. The worlds are those of smoke_variant_sync.py. Around them lie files that belong
to nobody here: a victim beside the worlds, a character's picture in the variant, a folder elsewhere that links lead to.

a) An export with one bad entry is refused whole, by a sync and by the filling of a new variant: BaseUnreachable, no row, no file, nothing outside. Bad are
   the paths ../x, props/../../x, /…/x, characters/…, world.db, an unknown folder, an empty part, ".", a backslash, NUL, "", a build folder itself and config.json
   (13); a hash that is a path, upper case, too short or a number (4); a size that is a text, a bool, a fraction or below 0 (4); a place called "..",
   a place "a/b", a room in the place "..", an item "../x", a world prop of the prop "../x", a held prop "../x" (6). 27 in all.
b) A folder of the variant that is a link: what would go there stays and is reported, for a sync, for filling and for an undo; elsewhere nothing changes.
c) Forged rows in the database, before an undo and before recover(): the victims stay, the path is reported or marked kept, the sync ends as done.
d) The work folder: .variant/undo as a link is not emptied, .variant/staging as a link stops the sync before it wrote anything.
e) A record called ".." or "" that goes takes no other file along.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_crash as crash  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check = worlds.check


def bad_entries(outside):
    """Label -> a change of the manifest."""
    def path(text):
        return lambda m, good: m["files"].update({text: good})

    def info(**values):
        return lambda m, good: m["files"].update({"props/table/more.bin": {**good, **values}})

    def row(table, **values):
        return lambda m, good: m["tables"][table].append({**m["tables"][table][0], **values})
    out = {f"path {text!r}": path(text) for text in (
        "../x", "props/../../x", f"{outside}/x", "characters/demo-one/x.png", "world.db", "nowhere/x", "props//x", "props/./x", "props/a\\b", "props/a\0b", "",
        "props", "config.json")}
    out.update({f"hash {text!r}": info(sha256=text) for text in ("../../../../secret", "A" * 64, "a" * 63, 5)})
    out.update({f"size {size!r}": info(size=size) for size in ("5", True, 1.5, -1)})
    out.update({"place ..": row("locations", id=".."), "place a/b": row("locations", id="a/b"), "room in ..": row("rooms", location_id=".."),
                "item ../x": row("items", id="../x"), "world prop ../x": row("world_props", prop_id="../x"),
                "held prop ../x": lambda m, good: m["held_props"].update({"../x": ["demo"]})})
    return out


def each_bad_entry(root, action):
    """Label -> what the sync says to an export with this entry."""
    from app.core import build_export, variant_sync
    base = Path(json.loads((root / "variant.json").read_text())["base"])
    number = json.loads((base / "build_export/world.json").read_text()).get("number") or build_export.read_current(base)["number"]
    manifest = base / f"build_export/exports/{number}/manifest.json"
    original, out = manifest.read_bytes(), {}
    try:
        for label, change in bad_entries(root.parent / "elsewhere").items():
            value = json.loads(original)
            change(value, value["files"]["props/table/model.glb"])
            manifest.write_text(json.dumps(value))
            try:
                out[label] = f"written: {getattr(variant_sync, action)()['written']}"
            except Exception as e:  # noqa: BLE001 — that is what is asked
                out[label] = type(e).__name__
    finally:
        manifest.write_bytes(original)
    return out


def refused(root):
    from app.core import variant_sync
    try:
        return ["written", variant_sync.sync()["kept_files"]]
    except Exception as e:  # noqa: BLE001
        return [type(e).__name__, str(e)]


def strange_records(root):
    """What _left_behind would take along with records of these names."""
    from app.core import variant_sync
    from app.core.variant_plan import Plan
    from app.core.variant_units import PRESENT, Joined
    out = {}
    for one in (("prop", ".."), ("place", ".."), ("item", ".."), ("prop", ""), ("place", ""), ("prop", "../characters")):
        plan = Plan({}, {(*one, PRESENT)}, {}, [], [], [], [], [])
        out["/".join(one)] = len(variant_sync._left_behind(root, plan, Joined(), [], variant_sync._hashes()))
    return out


def opened(root):
    """Nothing but the tables."""


ROLES = {f.__name__: f for f in (opened, each_bad_entry, refused, strange_records)}


def run(root, role, *args, noisy=False):
    script = {**dict.fromkeys(ROLES, __file__), "dies": crash.__file__, "recover": crash.__file__}.get(role, worlds.__file__)
    if role == "dies":
        return crash.run(root, role, *args, dead=True)
    if role == "recover":
        return crash.run(root, role, *args)
    return worlds.run(root, role, *args, script=script, noisy=noisy)


def everything(folder):
    """Every file that belongs to nobody: path -> content."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def around(folder):
    """The files directly beside the worlds, and what is elsewhere."""
    return {p.name for p in folder.iterdir()}, everything(folder / "elsewhere"), (folder / "victim.txt").read_text()


def pictures(root):
    return sorted(p.name for p in (root / "characters/demo-one").glob("*.png"))


def rows(root, sql, *values):
    conn = sqlite3.connect(root / "world.db")
    try:
        out = conn.execute(sql, values).fetchall()
        conn.commit()
        return out
    finally:
        conn.close()


def link_away(root, path, elsewhere):
    """Move a folder of the world elsewhere and leave a link."""
    if (root / path).exists():
        shutil.move(root / path, elsewhere)
    else:
        elsewhere.mkdir(parents=True)
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).symlink_to(elsewhere)


def forge(root, sync_id, state):
    """Rows as an older version or a stranger could have left them, with files where a careless rename would pick them up."""
    work, sha = root / ".variant", lambda text: hashlib.sha256(text.encode()).hexdigest()
    absolute = str(root.parent / "elsewhere/absolute.txt")
    taken = [("../victim.txt", "victim"), ("props/../../victim.txt", "victim"), (absolute, "absolute"), ("characters/demo-one/own.png", "own picture"),
             ("world_gallery/R/../../../victim.txt", "victim")]
    given = ["characters/demo-one/new.png", "../new.txt", "world_gallery/R/../../../new.txt", "props//new.txt", "world_gallery/R/a\\b"]
    for path, text in taken:            # to be removed
        rows(root, "INSERT INTO variant_files (sync_id, path, sha256, before_sha256, state) VALUES (?, ?, '', ?, ?)", sync_id, path, sha(text), state)
    for path in given:                  # to be written
        for folder in ("staging", "undo"):
            source = Path(os.path.normpath(work / folder / str(sync_id) / path))
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("new")
        new, old = (sha("new"), "") if state == "staged" else ("", sha("new"))
        rows(root, "INSERT INTO variant_files (sync_id, path, sha256, before_sha256, state) VALUES (?, ?, ?, ?, ?)", sync_id, path, new, old, state)
    return sorted([path for path, _ in taken] + given)


def main():
    with tempfile.TemporaryDirectory(prefix="variant-paths-") as folder:
        folder = Path(folder)
        base = folder / "base"
        base.mkdir()
        (folder / "elsewhere").mkdir()
        (folder / "victim.txt").write_text("victim")
        (folder / "elsewhere/absolute.txt").write_text("absolute")
        run(base, "make_base")
        world_id = json.loads((base / "build_export/world.json").read_text())["id"]
        ready = worlds.new_variant(folder, base, "ready", world_id)
        run(ready, "fill"), run(ready, "play"), run(base, "change_base")
        worlds.put(ready, "characters/demo-one/own.png", "own picture")
        empty = worlds.new_variant(folder, base, "empty", world_id)
        run(empty, "opened")

        print("a) an export with one bad entry")
        for root, action in ((ready, "sync"), (empty, "fill")):
            quiet = lambda: (worlds.tables(root, lambda n: n not in ("world_kv", "variant_syncs")), worlds.files(root), around(folder))  # noqa: B023, E731
            before = quiet()
            said = run(root, "each_bad_entry", action)
            check(f"a) {action}: refused", {label: text for label, text in said.items() if text != "BaseUnreachable"}, {})
            check(f"a) {action}: 27 of them, and nothing was written anywhere", (len(said), quiet() == before, rows(root, "SELECT COUNT(*) FROM variant_syncs WHERE status='staging'")),
                  (27, True, [(0,)]))

        print("b) links")
        linked = worlds.copy_world(ready, "linked")
        link_away(linked, "props/bench", folder / "elsewhere/bench")
        link_away(linked, "world_gallery/P", folder / "elsewhere/pictures")
        before = around(folder)
        kept = run(linked, "again")["kept_files"]
        check("b) a sync writes nothing through a link", around(folder) == before, True)
        check("b) and reports it", {p for p in kept if p.startswith(("props/bench/", "world_gallery/P/"))} == set(kept) and
              {"props/bench/model.glb", "props/bench/sidecar.json", "world_gallery/P/2.png"} <= set(kept), True)
        check("b) everything else came", (linked / "props/table/model.glb").read_bytes() == (base / "props/table/model.glb").read_bytes(), True)
        filled = worlds.new_variant(folder, base, "filled", world_id)
        link_away(filled, "props", folder / "elsewhere/props")
        before = around(folder)
        kept = run(filled, "fill")["kept_files"]
        check("b) filling neither", (around(folder) == before, {p.split("/")[0] for p in kept}, (filled / "world_gallery/P/1.png").is_file()), (True, {"props"}, True))
        synced = worlds.copy_world(ready, "synced")
        run(synced, "again")
        undone = worlds.copy_world(synced, "undone")
        link_away(undone, "world_gallery/P", folder / "elsewhere/more_pictures")
        before = around(folder)
        said = run(undone, "undo")["result"]
        check("b) an undo neither", around(folder) == before, True)
        check("b) and names what it left", (any(p.startswith("world_gallery/P/") for p in said["kept_files"]) or any(k["kind"] in ("picture", "gallery", "place_picture") or
              "P/" in k["id"] for k in said["kept"])), True)

        print("c) forged rows")
        forged = worlds.copy_world(synced, "forged")
        paths = forge(forged, 2, "done")
        before = around(folder)
        said = run(forged, "undo")["result"]
        check("c) undo: nothing outside", (around(folder) == before, pictures(forged)), (True, ["own.png"]))
        check("c) undo: reported", sorted(said["kept_files"]), paths)
        check("c) undo: the rest went back", (forged / "world_gallery/P/1.png").read_text(), "picture one")
        broken = worlds.copy_world(ready, "broken")
        check("c) a sync dies after its commit", run(broken, "dies", "commit"), crash.DEAD)
        paths = forge(broken, 2, "staged")
        link_away(broken, "props/bench", folder / "elsewhere/other_bench")
        before = around(folder)
        check("c) recover", run(broken, "recover"), ["finished", []])
        check("c) recover: nothing outside", (around(folder) == before, pictures(broken)), (True, ["own.png"]))
        marked = {path for path, in rows(broken, "SELECT path FROM variant_files WHERE state='kept'")}
        check("c) recover: marked as kept, with what lies behind the link", (set(paths) <= marked, {p.rsplit("/", 1)[0] for p in marked - set(paths)}), (True, {"props/bench"}))
        check("c) recover: the rest is there", ((broken / "world_gallery/P/2.png").read_text(), rows(broken, "SELECT status FROM variant_syncs WHERE id=2")), ("picture two", [("done",)]))

        print("d) the work folder")
        moved = worlds.copy_world(ready, "moved")
        (folder / "elsewhere/undo/7").mkdir(parents=True)
        (folder / "elsewhere/undo/7/keep.txt").write_text("keep")
        link_away(moved, ".variant/undo", folder / "elsewhere/undo_link")
        shutil.move(folder / "elsewhere/undo/7", folder / "elsewhere/undo_link/7")
        before = around(folder)
        said = run(moved, "refused")
        check("d) undo as a link: what is replaced stays, nothing there is removed", (said[0], "world_gallery/P/1.png" in said[1], around(folder) == before), ("written", True, True))
        moved = worlds.copy_world(ready, "moved2")
        (moved / ".variant/staging").exists() and shutil.rmtree(moved / ".variant/staging")
        link_away(moved, ".variant/staging", folder / "elsewhere/staging")
        before = (around(folder), worlds.files(moved))
        said = run(moved, "refused")
        check("d) staging as a link: no sync", (said[0], "link" in said[1], (around(folder), worlds.files(moved)) == before), ("OSError", True, True))

        print("e) records with strange names")
        check("e) nothing goes with them", set(run(ready, "strange_records").values()), {0})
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
