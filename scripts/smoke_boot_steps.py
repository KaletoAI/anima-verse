#!/usr/bin/env python3
"""Smoke: a boot migration that fails logs at ERROR with its name and stays listed for the dashboard.

Usage:  PYTHONPATH=. ./.venv/bin/python scripts/smoke_boot_steps.py     (temporary world, no server, no network)

[1] ``boot_step``. A body that raises: the code after it runs, exactly 1 ERROR record that holds the name, the reason and
    a traceback, 1 entry in ``failed_steps`` with name and "ValueError: …". A body that works: 0 records, 0 entries.

[2] The eleven steps of the finding (review 2026-12-25), each block taken out of the source of app/server.py and run on a
    fresh world whose migration cannot work, once at its beginning and once at its end:
      - ten of them read their marker first and write it last, through ``app.models.world``; the one, then the other raises
        "database is locked" (the entry-room step needs the marker of the ground rooms, it finds it);
      - the eleventh (legacy-model) has no marker and works per character: the folder of the one character raises.
    Expected per step and place: exactly 1 ERROR record, it starts with "Boot step failed: <name>", and the start goes on.
    OLD code (d2ceaea6e): 0 ERROR records in 11 of 11 blocks at both places. (At the beginning most said nothing above
    DEBUG; at the end the migration caught the failure itself and wrote a WARNING, so the block never saw it.)

[3] The source, so that the next migration follows:
      - in app/server.py and boot_migrations.py no ``try`` holds an import of a ``*migrat*`` / ``*_once`` name;
      - no function that runs at boot under such a name ends in a broad handler of its own around its whole work: the
        migrations of the eleven steps hold no ``except Exception`` but the per-character one of the legacy-model step;
      - every step name is used once.

[4] ``prepare_runtime`` is not under a boot_step (a prop document it cannot convert ends the start). The prop field
    migration in it never ended the start and does not now: it raises, 1 ERROR record "prop field migration".

[5] ``GET /dashboard/boot-steps`` gives an admin the list; the page has the box, the script fills it.
"""
import ast
import logging
import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.TemporaryDirectory(prefix="boot-steps-")
for _key, _dir in (("STORAGE_DIR", "world"), ("INSTANCE_DIR", "instance"), ("ANIMATION_CLIPS_DIR", "clips")):
    (Path(TMP.name) / _dir).mkdir()
    os.environ[_key] = str(Path(TMP.name) / _dir)

from app.core import paths  # noqa: E402
paths.init(Path(TMP.name) / "world")
paths.init_instance(Path(TMP.name) / "instance")
from app.core import boot_steps, config, db  # noqa: E402
config.load(paths.get_config_path())
db.init_schema()

OLD = "d2ceaea6e"
#: step name -> (module, migration)
ELEVEN = {
    "storyteller-speaker migration": ("app.models.perception_store", "migrate_storyteller_speaker_once"),
    "stale-template migration": ("app.models.character_template", "migrate_stale_templates_once"),
    "stale-stats prune": ("app.models.character_template", "migrate_prune_stale_stats_once"),
    "height migration": ("app.core.height", "migrate_height_to_profile_once"),
    "dead-appearance-token migration": ("app.core.appearance_token_migration", "migrate_dead_appearance_tokens_once"),
    "legacy workflow-spec migration": ("app.core.workflow_spec_migration", "migrate_legacy_workflow_specs_once"),
    "legacy-model migration": ("app.core.model3d", "migrate_legacy_model_store_once"),
    "ground-room migration": ("app.models.world", "migrate_ground_rooms_once"),
    "floor-room migration": ("app.models.world", "migrate_floor_rooms_once"),
    "exit-door migration": ("app.models.world", "migrate_room_exits_once"),
    "entry-room migration": ("app.models.world", "migrate_clear_entry_rooms_once"),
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


def run_broken(code, module, broken):
    """Run one boot block on a world where the ``broken`` marker access raises; its records."""
    from app.models import character, world
    def marker(key, default=""):
        return "done" if key == "migration.ground_room_v1" and "entry_rooms" in code else default
    access = {"get_world_setting": marker, broken: locked}
    space = {"logger": logging.getLogger("server"), "boot_step": boot_steps.boot_step}
    with Records() as records, \
            patch.multiple(world, **access), \
            patch.object(character, "list_available_characters", lambda: ["Kira"]), \
            patch.object(character, "get_character_dir", locked):
        exec(compile(code, module, "exec"), space)
    return records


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
    now = blocks((ROOT / "app/server.py").read_text(encoding="utf-8"), ast.With)
    boot_steps._failed.clear()
    for name, (module, migration) in ELEVEN.items():
        for place, broken in (("beginning", "get_world_setting"), ("end", "set_world_setting")):
            said = [r.getMessage() for r in run_broken(now[migration], module, broken).errors]
            check(f"{name}, {place}: one ERROR with its name", [m.startswith(f"Boot step failed: {name}") for m in said], [True])
    check("all eleven listed", len(boot_steps.failed_steps()), 11)


def old_eleven():
    """The blocks of the old server with the migrations of the old tree, in a process of its own."""
    print(f"[2] the old code ({OLD})")
    with tempfile.TemporaryDirectory(prefix="boot-steps-old-") as tree:
        archive = subprocess.run(["git", "archive", OLD, "app", "shared/templates", "shared/config"], cwd=ROOT, capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", tree], input=archive.stdout, check=True)
        (Path(tree) / "world").mkdir()
        (Path(tree) / "instance").mkdir()
        probe = textwrap.dedent('''
            import ast, logging, sys, textwrap
            from unittest.mock import patch
            from app.core import paths
            paths.init(); paths.init_instance()
            from app.core import config, db
            config.load(paths.get_config_path()); db.init_schema()
            from app.models import character, world
            import app
            source = open(app.__path__[0] + "/server.py", encoding="utf-8").read()
            seen = []
            logging.getLogger().setLevel(logging.DEBUG)
            class H(logging.Handler):
                def emit(self, r): seen.append(r.levelno)
            logging.getLogger().addHandler(H())
            def locked(*a, **k): raise RuntimeError("database is locked")
            for broken in ("get_world_setting", "set_world_setting"):
                silent = 0
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Try) and any(isinstance(i, ast.ImportFrom) and i.names[0].name in sys.argv[1:] for i in node.body):
                        code = textwrap.dedent(ast.get_source_segment(source, node, padded=True))
                        marker = lambda key, default="": "done" if key == "migration.ground_room_v1" and "entry_rooms" in code else default
                        del seen[:]
                        with patch.multiple(world, **{"get_world_setting": marker, broken: locked}), \\
                                patch.object(character, "get_character_dir", locked), \\
                                patch.object(character, "list_available_characters", lambda: ["Kira"]):
                            exec(code, {"logger": logging.getLogger("server")})
                        silent += bool(seen) and not any(level >= logging.ERROR for level in seen)
                print("SILENT", broken, silent)
        ''')
        env = {**os.environ, "PYTHONPATH": tree, "STORAGE_DIR": f"{tree}/world", "INSTANCE_DIR": f"{tree}/instance"}
        run = subprocess.run([sys.executable, "-c", probe, *(m for _, m in ELEVEN.values())], cwd=tree, env=env, capture_output=True, text=True)
        check("eleven of eleven fail without an ERROR", [line for line in run.stdout.splitlines() if line.startswith("SILENT")],
              ["SILENT get_world_setting 11", "SILENT set_world_setting 11"])
        if run.returncode:
            print(run.stderr[-2000:])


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
    broad = []
    for module, migration in ELEVEN.values():
        tree = ast.parse((ROOT / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8"))
        body = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == migration)
        if any(isinstance(n, ast.Try) and any(getattr(h.type, "id", "") == "Exception" for h in n.handlers) for n in body.body):
            broad.append(migration)
    check("none of the eleven catches its own failure", broad, [])


def prop_fields():
    print("[4] the prop field migration inside prepare_runtime")
    from app.core import prop_action_migration, prop_field_migration
    boot_steps._failed.clear()
    with Records() as records, patch.object(prop_field_migration, "move_prop_fields", locked):
        out = prop_action_migration.prepare_runtime()
    check("one ERROR with its name", [r.getMessage() for r in records.errors], ["Boot step failed: prop field migration: database is locked"])
    check("the rest is prepared", (out["prerequisites"]["fields"], out["applied"]["issues"]), (None, []))


def dashboard():
    print("[5] the dashboard")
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
    one_step()
    eleven_steps()
    old_eleven()
    the_source()
    prop_fields()
    dashboard()
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    sys.exit(1 if FAILURES else 0)
