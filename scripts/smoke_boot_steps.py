#!/usr/bin/env python3
"""Smoke: a boot migration that fails logs at ERROR with its name and stays listed for the dashboard.

Usage:  PYTHONPATH=. ./.venv/bin/python scripts/smoke_boot_steps.py     (temporary world, no server, no network)

[1] ``boot_step``. A body that raises: the code after it runs, exactly 1 ERROR record that holds the name, the reason and
    a traceback, 1 entry in ``failed_steps`` with name and "ValueError: …". A body that works: 0 records, 0 entries.

[2] The eleven steps of the finding (review 2026-12-25), each block taken out of the source of app/server.py and run on
    records that need it, in a world whose DATABASE refuses (a trigger that aborts). One place, one storey above the
    ground, one exit point, one entry room; two characters, Kira and Mara, each with an unknown template, a stat no
    template declares, a height word, a dead token and an old render spec; one utterance of the old narrator.
      records  the table of the records refuses (locations; characters, only the row of Kira; utterances):
                 exactly 1 line "Boot step failed: <name>", the entry in ``failed_steps``, the marker UNSET. The five
                 character steps finish Mara first and name Kira.
      marker   only the marker's row in world_kv refuses: the same three.
      free     nothing refuses: no such line, no entry, the marker set.
    legacy-model has no marker and writes files: Kira's old model is a folder named model.glb, which cannot be read.
    1 line that names the step and Kira, 1 entry.
    OLD code (d2ceaea6e), same world, same blocks: 0 such lines, and after "records" the marker of 9 of the 10 steps is
    SET: nothing would have run them again. (The tenth, storyteller-speaker, writes in one transaction that raises.)

[3] The source, so that the next migration follows. "At boot" = imported inside a boot_step block of app/server.py or
    anywhere in boot_migrations.py.
      - in app/server.py and boot_migrations.py no ``try`` holds an import of a ``*migrat*`` / ``*_once`` name;
      - no function that runs at boot swallows: a handler of ``Exception`` in it raises, or calls step_failed, or is in
        SWALLOWS with its reason;
      - every done-marker (set_world_setting) of these functions and of every app/core/*migrat*.py is written strict;
      - the eleven are steps, every step name is used once.

[4] ``prepare_runtime`` is not under a boot_step (a prop document it cannot convert ends the start). The migrations before
    that are: a prop field migration that raises is 1 ERROR record "prop field migration", and the rest is prepared.

[5] A step that goes on after a part failed names step and part, 1 ERROR and 1 entry: the fit-globs clean-up where the
    database refuses Kira's row (Mara is cleaned, no marker, so Kira is retried), and the room stands where Kira's
    standing point raises (Mara is moved, marked as before: a figure without one is placed when it next moves). A soul text
    of Kira that does not read back from its file: 1 and 1, and the profile keeps it.

[6] ``GET /dashboard/boot-steps`` gives an admin the list; the page has the box, the script fills it.
"""
import ast
import json
import logging
import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
#: The tree whose code runs: this one, or the old one in the process old_steps() starts.
TREE = Path(os.environ.get("BOOT_STEPS_TREE") or ROOT)
sys.path.insert(0, str(TREE))
TMP = tempfile.TemporaryDirectory(prefix="boot-steps-")
for _key, _dir in (("STORAGE_DIR", "world"), ("INSTANCE_DIR", "instance"), ("ANIMATION_CLIPS_DIR", "clips")):
    (Path(TMP.name) / _dir).mkdir()
    os.environ[_key] = str(Path(TMP.name) / _dir)

from app.core import paths  # noqa: E402
paths.init(Path(TMP.name) / "world")
paths.init_instance(Path(TMP.name) / "instance")
from app.core import config, db  # noqa: E402
if TREE == ROOT:
    from app.core import boot_steps  # noqa: E402
config.load(paths.get_config_path())
db.init_schema()

OLD = "d2ceaea6e"
#: step name -> (module, migration, marker, table that refuses, WHEN of its trigger)
ELEVEN = {
    "storyteller-speaker migration": ("app.models.perception_store", "migrate_storyteller_speaker_once", "migration.storyteller_speaker_v1", "utterances"),
    "stale-template migration": ("app.models.character_template", "migrate_stale_templates_once", "migration.stale_templates_v1", "characters"),
    "stale-stats prune": ("app.models.character_template", "migrate_prune_stale_stats_once", "migration.prune_stale_stats_v1", "characters"),
    "height migration": ("app.core.height", "migrate_height_to_profile_once", "migrated_height_cm", "characters"),
    "dead-appearance-token migration": ("app.core.appearance_token_migration", "migrate_dead_appearance_tokens_once", "migrated_dead_appearance_tokens", "characters"),
    "legacy workflow-spec migration": ("app.core.workflow_spec_migration", "migrate_legacy_workflow_specs_once", "migrated_legacy_workflow_specs_v2", "characters"),
    "legacy-model migration": ("app.core.model3d", "migrate_legacy_model_store_once", "", ""),
    "ground-room migration": ("app.models.world", "migrate_ground_rooms_once", "migration.ground_room_v1", "locations"),
    "floor-room migration": ("app.models.world", "migrate_floor_rooms_once", "migration.floor_rooms_v1", "locations"),
    "exit-door migration": ("app.models.world", "migrate_room_exits_once", "migration.room_exit_doors_v1", "locations"),
    "entry-room migration": ("app.models.world", "migrate_clear_entry_rooms_once", "migration.clear_entry_room_v1", "locations"),
}
#: function -> why a broad handler in it may go on without step_failed
NO_LIBRARY = "a clip library that is not configured has nothing to migrate"
SWALLOWS = {
    "migrate_bend_limits_total": NO_LIBRARY, "migrate_contact_target_words": NO_LIBRARY,
    "migrate_partner_shift_roles": NO_LIBRARY, "migrate_partner_turn_roles": NO_LIBRARY,
    "migrate_legacy_model_store_once": "an unreadable outfit counts as none; its import reports itself",
    "migrate_place_groups_once": "a cache that runs out by itself, the records are stored",
    "migrate_stale_templates_once": "collects the names and raises with them at the end",
    "repair_families": "runs in the periodic tick too and logs its own ERROR",
}
FAILURES = []


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


class Records(logging.Handler):
    """The records of the root logger while the block runs."""

    def __init__(self):
        super().__init__()
        self.all = []

    def emit(self, record):
        self.all.append(record)

    def __enter__(self):
        logging.getLogger().addHandler(self)
        return self

    def __exit__(self, *_exc):
        logging.getLogger().removeHandler(self)

    @property
    def errors(self):
        return [r for r in self.all if r.levelno >= logging.ERROR]


def locked(*_args, **_kwargs):
    raise RuntimeError("database is locked")


def blocks(source, kind):
    """migration name -> the innermost ``kind`` statement of the source that imports it, as code that runs alone."""
    found = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, kind):
            for inner in node.body:
                if isinstance(inner, ast.ImportFrom):
                    for alias in inner.names:
                        found[alias.name] = textwrap.dedent(ast.get_source_segment(source, node, padded=True))
    return found


def seed_place():
    """The place as an old world has it: written past the writer, which would bring ground and corridor along."""
    from app.models import world
    place = {"id": "L1", "name": "Inn", "entry_room": "hall", "ground_name": "Yard", "rooms": [
        {"id": "hall", "name": "Hall", "layout": {"x": 0, "y": 0, "w": 6, "d": 6, "level": 0, "exit": {"x": 3, "y": 0}}},
        {"id": "attic", "name": "Attic", "layout": {"x": 0, "y": 0, "w": 6, "d": 6, "level": 1}}]}
    with db.transaction() as conn:
        conn.execute("DELETE FROM rooms WHERE location_id='L1'")
        conn.execute("DELETE FROM locations WHERE id='L1'")
        conn.execute("INSERT INTO locations (id, name, meta, created_at, updated_at) VALUES ('L1', 'Inn', ?, '', '')", (json.dumps(place),))
        for at, room in enumerate(place["rooms"]):
            conn.execute("INSERT INTO rooms (id, location_id, name, meta) VALUES (?, 'L1', ?, ?)", (room["id"], room["name"], json.dumps(room)))
    world._bump_world_generation()


def seed():
    """The records every one of the eleven has something to do on."""
    from app.models import character
    seed_place()
    for name in ("Kira", "Mara"):
        assert character.save_character_profile(name, {"name": name, "template": "human-default"}, create_new=True)
        old = {"name": name, "template": "no-such-template", "gender": "female", "status_effects": {"no_such_stat": 5},
               "body_slots": {"build": {"height": "tall"}}, "character_appearance": "{skin_color} skin, freckles",
               "outfit_imagegen": {"workflow": "workflow:Demo"}}
        with db.transaction() as conn:
            conn.execute("UPDATE characters SET template=?, profile_json=? WHERE name=?", (old["template"], json.dumps(old), name))
    with db.transaction() as conn:
        conn.execute("INSERT INTO utterances (ts, speaker, content, volume, location_id, room_id) VALUES ('2026-01-01T00:00:00', ?, 'Rain.', 'normal', 'L1', 'hall')",
                     ("Erz" + "ähler",))
    model = character.get_character_dir("Kira") / "model" / "model.glb"
    model.mkdir(parents=True)


def refuse(table, when=""):
    with db.transaction() as conn:
        for verb in ("INSERT", "UPDATE"):
            conn.execute(f"CREATE TRIGGER refuse_{verb} BEFORE {verb} ON {table} {when} BEGIN SELECT RAISE(ABORT, 'refused'); END")


def allow():
    with db.transaction() as conn:
        for verb in ("INSERT", "UPDATE"):
            conn.execute(f"DROP TRIGGER IF EXISTS refuse_{verb}")


def drive(kind):
    """Run the eleven blocks of TREE's server: {step: {phase: [lines that name the step, listed entries, marker]}}."""
    seed()
    found = blocks((TREE / "app/server.py").read_text(encoding="utf-8"), kind)
    space = {"logger": logging.getLogger("server")}
    if TREE == ROOT:
        space["boot_step"] = boot_steps.boot_step
    out = {}
    for name, (module, migration, marker, table) in ELEVEN.items():
        out[name] = {}
        if table == "locations":            # the write of the step before settled this one too
            seed_place()
        phases = {"free": None}
        if marker:
            phases = {"records": (table, "WHEN NEW.name='Kira'" if table == "characters" else ""),
                      "marker": ("world_kv", f"WHEN NEW.key='{marker}'"), "free": None}
        for phase, refused in phases.items():
            if TREE == ROOT:
                boot_steps._failed.clear()
            else:                           # the old code may call it done after the first phase
                with db.transaction() as conn:
                    conn.execute("DELETE FROM world_kv WHERE key=?", (marker,))
            if refused:
                refuse(*refused)
            try:
                with Records() as records:
                    exec(compile(found[migration], module, "exec"), dict(space))
            finally:
                allow()
            row = db.get_connection().execute("SELECT value FROM world_kv WHERE key=?", (marker,)).fetchone()
            out[name][phase] = {
                "lines": [r.getMessage() for r in records.errors if r.getMessage().startswith(f"Boot step failed: {name}")],
                "listed": [s for s in boot_steps.failed_steps() if s["name"].startswith(name)] if TREE == ROOT else [],
                "marker": bool(row)}
    out["Mara"] = json.loads(db.get_connection().execute("SELECT profile_json FROM characters WHERE name='Mara'").fetchone()[0])
    return out


def one_step():
    print("[1] boot_step")
    boot_steps._failed.clear()
    after = []
    with Records() as records:
        with boot_steps.boot_step("a step that works"):
            after.append("worked")
        check("a step that works leaves nothing", (len(records.all), boot_steps.failed_steps()), (0, []))
        with boot_steps.boot_step("a step that breaks"):
            raise ValueError("no ground")
        after.append("went on")
    check("the start goes on", after, ["worked", "went on"])
    check("one ERROR", [r.getMessage() for r in records.all if r.levelno == logging.ERROR],
          ["Boot step failed: a step that breaks: no ground"])
    check("with its traceback", records.errors[0].exc_info[0], ValueError)
    check("listed", [(s["name"], s["error"]) for s in boot_steps.failed_steps()], [("a step that breaks", "ValueError: no ground")])


def eleven_steps():
    print("[2] the eleven steps")
    out = drive(ast.With)
    for name, (_module, _migration, marker, table) in ELEVEN.items():
        got = out[name]
        if not marker:
            check(f"{name}: one line and one entry, for Kira", ([" of Kira: " in line for line in got["free"]["lines"]], len(got["free"]["listed"])), ([True], 1))
            continue
        for phase in ("records", "marker"):
            check(f"{name}, {phase} refused: one line, one entry, not marked",
                  (len(got[phase]["lines"]), len(got[phase]["listed"]), got[phase]["marker"]), (1, 1, False))
        if table == "characters":
            check(f"{name}: Kira is named, Mara is not", ["Kira" in got["records"]["lines"][0], "Mara" in got["records"]["lines"][0]], [True, False])
        check(f"{name}, nothing refused: silent and marked", (got["free"]["lines"], got["free"]["listed"], got["free"]["marker"]), ([], [], True))


def old_steps():
    print(f"[2] the old code ({OLD})")
    with tempfile.TemporaryDirectory(prefix="boot-steps-old-") as tree:
        archive = subprocess.run(["git", "archive", OLD, "app", "shared/templates", "shared/config"], cwd=ROOT, capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", tree], input=archive.stdout, check=True)
        run = subprocess.run([sys.executable, __file__, "--drive-old"], cwd=tree, env={**os.environ, "BOOT_STEPS_TREE": tree, "PYTHONPATH": tree},
                             capture_output=True, text=True)
        found = [line for line in run.stdout.splitlines() if line.startswith("OLD ")]
        if not found:
            check("the old tree ran", run.stderr[-1500:], "")
            return
        out = json.loads(found[0][4:])
    out.pop("Mara")
    check("no line names a step", [line for phases in out.values() for got in phases.values() for line in got["lines"]], [])
    marked = sorted(name for name, phases in out.items() if phases.get("records", {}).get("marker"))
    check("nine are marked as done although their records were refused", marked,
          sorted(n for n, (_m, _f, marker, _t) in ELEVEN.items() if marker and n != "storyteller-speaker migration"))


def boot_functions():
    """(module path, function node) of every function that runs at boot (docstring [3])."""
    names = set()
    for path in ("app/server.py", "app/core/boot_migrations.py"):
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        roots = [tree] if path.endswith("boot_migrations.py") else \
            [n for n in ast.walk(tree) if isinstance(n, ast.With) and getattr(getattr(n.items[0].context_expr, "func", None), "id", "") == "boot_step"]
        for root in roots:
            names |= {(i.module, a.name) for i in ast.walk(root) if isinstance(i, ast.ImportFrom) and i.module.startswith("app.") for a in i.names}
    names |= {("app.core.places_migration", "migrate_places_once"), ("app.core.prop_field_migration", "migrate_prop_fields_once"),
              ("app.core.place_group_migration", "migrate_place_groups_once")}
    for module, name in sorted(names):
        path = module.replace(".", "/") + ".py"
        if (ROOT / path).is_file():
            for node in ast.parse((ROOT / path).read_text(encoding="utf-8")).body:
                if isinstance(node, ast.FunctionDef) and node.name == name:
                    yield path, node


def the_source():
    print("[3] the source")
    names, tried = [], []
    for path in ("app/server.py", "app/core/boot_migrations.py"):
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Try):
                tried += [a.name for i in ast.walk(node) if isinstance(i, ast.ImportFrom) for a in i.names
                          if "migrat" in a.name or a.name.endswith("_once")]
            if isinstance(node, ast.With):
                names += [i.context_expr.args[0].value for i in node.items
                          if isinstance(i.context_expr, ast.Call) and getattr(i.context_expr.func, "id", "") == "boot_step"]
    check("no migration in a try of its own", tried, [])
    check("the eleven are steps", sorted(set(ELEVEN) - set(names)), [])
    check("every name once", sorted(n for n in set(names) if names.count(n) > 1), [])
    functions = list(boot_functions())
    silent, lax = [], []
    for path, function in functions:
        for handler in (n for n in ast.walk(function) if isinstance(n, ast.ExceptHandler)
                        and (n.type is None or getattr(n.type, "id", "") in ("Exception", "BaseException"))):
            inside = [n for statement in handler.body for n in ast.walk(statement)]
            if not any(isinstance(n, ast.Raise) or (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "step_failed") for n in inside):
                silent.append(function.name)
    check(f"none of the {len(functions)} functions swallows a failure without a reason", sorted(set(silent)), sorted(SWALLOWS))
    whole = [(p.relative_to(ROOT).as_posix(), ast.parse(p.read_text(encoding="utf-8"))) for p in sorted((ROOT / "app/core").glob("*migrat*.py"))]
    for path, tree in functions + whole:
        lax += [f"{path}:{n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "set_world_setting"
                and not any(k.arg == "strict" and k.value.value is True for k in n.keywords)]
    check("every marker is written strict", sorted(set(lax)), [])


def prop_fields():
    print("[4] the prop field migration inside prepare_runtime")
    from app.core import prop_action_migration, prop_field_migration
    boot_steps._failed.clear()
    with Records() as records, patch.object(prop_field_migration, "move_prop_fields", locked):
        out = prop_action_migration.prepare_runtime()
    check("one ERROR with its name", [r.getMessage() for r in records.errors], ["Boot step failed: prop field migration: database is locked"])
    check("the rest is prepared", (out["prerequisites"]["fields"], out["applied"]["issues"]), (None, []))


def parts():
    print("[5] one part of a step fails")
    from app.core import figure_migration, room_stand, room_stand_migration
    from app.models import character
    from app.models.world import get_world_setting
    key = sorted(figure_migration.REMOVED_FIT_GLOBS)[0]
    for name in ("Kira", "Mara"):
        profile = character.get_character_profile(name)
        profile.update(outfit_imagegen={key: "demo"}, current_location="L1", current_room="hall")
        profile.pop("place", None)
        assert character.save_character_profile(name, profile)

    def stand_up(name):
        if name == "Kira":
            raise OSError("no floor")
        return True

    for title, step, marker, marked, refused in (
            ("Removed fit globs clean-up", figure_migration.drop_fit_globs_once, figure_migration.FIT_GLOBS_FLAG, False, True),
            ("room stand migration", room_stand_migration.migrate_room_stands_once, room_stand_migration._FLAG, True, False)):
        boot_steps._failed.clear()
        if refused:
            refuse("characters", "WHEN NEW.name='Kira'")
        try:
            with Records() as records, patch.object(room_stand, "stand_up", stand_up):
                out = step()
        finally:
            allow()
        check(f"{title}: one ERROR and one entry that name Kira",
              ([r.getMessage().split(": ")[1] for r in records.errors if r.getMessage().startswith("Boot step failed: ")],
               [s["name"] for s in boot_steps.failed_steps()]), ([f"{title}, Kira"], [f"{title}, Kira"]))
        check(f"{title}: Mara is done, the marker", (out.get("Mara") or out.get("moved"), bool(get_world_setting(marker))),
              ([key] if refused else 1, marked))

    from app.core.soul_blob_migration import migrate_soul_blobs_once
    with db.transaction() as conn:
        conn.execute("UPDATE characters SET profile_json=? WHERE name='Kira'",
                     (json.dumps({"name": "Kira", "template": "human-default", "character_personality": "Calm."}),))
    boot_steps._failed.clear()
    with Records() as records, patch("app.models.character_template.load_source_file", lambda *_a: ""):
        migrate_soul_blobs_once()
    check("soul-blob migration: a text that does not read back names Kira, the key stays",
          ([s["name"].split(", ")[:2] for s in boot_steps.failed_steps()], len(records.errors),
           "Calm." in db.get_connection().execute("SELECT profile_json FROM characters WHERE name='Kira'").fetchone()[0]),
          ([["soul-blob migration", "Kira"]], 1, True))


def dashboard():
    print("[6] the dashboard")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core.auth_dependency import require_admin
    from app.routes import dashboard as page
    boot_steps._failed.clear()
    boot_steps.step_failed("ground-room migration", RuntimeError("database is locked"))
    app = FastAPI()
    app.include_router(page.router)
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
    with TestClient(app) as client:
        failed = client.get("/dashboard/boot-steps").json()["failed"]
        html = client.get("/dashboard").text
    check("the list", [(s["name"], s["error"]) for s in failed], [("ground-room migration", "RuntimeError: database is locked")])
    check("the box is on the page", html.count('id="bootSteps"'), 1)
    script = (ROOT / "static/admin/dashboard.js").read_text(encoding="utf-8")
    check("the script fills it", ("/dashboard/boot-steps" in script, "loadBootSteps();" in script), (True, True))


if __name__ == "__main__":
    if "--drive-old" in sys.argv:
        print("OLD " + json.dumps(drive(ast.Try)))
        sys.exit(0)
    one_step()
    eleven_steps()
    old_steps()
    the_source()
    prop_fields()
    parts()
    dashboard()
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    sys.exit(1 if FAILURES else 0)
