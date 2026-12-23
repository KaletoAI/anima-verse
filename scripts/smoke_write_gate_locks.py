"""Smoke: nobody waits at the write gate of a variant with a lock in hand that the sync takes.

Usage: PYTHONPATH=. ./.venv/bin/python scripts/smoke_write_gate_locks.py [scripts/smoke_x.py …]

The sync holds the gate (app/core/write_gate.py) and then takes world_write_lock, rules.layer_lock, item_write_lock, a
prop's author mutex, config._LOCK, the lock of stat_rules and transactions. A thread that waits in writing() with one of
them in hand would never be let in, and the sync would never get the lock. That is a matter of the order alone, so no sync
is needed to see it: every smoke below runs in a process of its own in which each world has a gate, and a probe looks at
each FIRST entry of a context which of those locks its thread holds. Expected: none, at every entry. try_writing() is left
out, it never waits. A keyed_lock("item_mesh", …) outside the gate is allowed: the sync does not take it.

Self-test, by hand: seven deliberate violations, one per lock, are seven findings with the lock's name; the same entry
without a lock, inside a stay the context already has, and through try_writing() is none.

Without arguments the scripts in SCRIPTS are run: together they reach the publishers of props, items, footwear, locations,
furnishing and quests. With arguments those scripts. Each must reach the gate at least once, or the run proves nothing.
Whether such a script passes is its own matter and only noted. smoke_prop_generation_concurrency.py is not for this probe:
it takes an author mutex itself and publishes under it.
"""
import json
import os
import runpy
import subprocess
import sys
import tempfile
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "scripts")]

SCRIPTS = (
    "accessory_pendant", "blender_retexture", "content_location_full", "door_models", "footwear_source", "house_build",
    "hub_job_resume", "hull_model", "hull_routes", "item_auto_assets", "item_export_parts", "item_mesh", "item_mesh_faces",
    "item_mesh_recover", "model_selection_rmw", "model_store", "model_surface", "model_water", "prop_action_write_lock",
    "prop_bulk_save", "prop_light", "prop_variants", "props_areas", "quest_effects", "quest_packs", "quest_routes",
    "room_furnish", "sign_mesh", "small_motion", "world_dev_buildings", "world_dev_media_lifecycle")

entries = 0
findings: dict = {}


def held() -> list:
    """The names of the sync's locks this thread holds. Only modules that are loaded can have a lock taken."""
    loaded = sys.modules.get
    found = []

    def look(name: str, module: str, get) -> None:
        there = loaded(module)
        if there is not None and get(there):
            found.append(name)
    look("world_write_lock", "app.models.world", lambda m: m.world_write_lock._is_owned())
    look("rules.layer_lock", "app.models.rules", lambda m: m._LAYER_LOCK._is_owned())
    look("item_write_lock", "app.models.inventory", lambda m: m.item_write_lock()._is_owned())
    look("props author mutex", "app.core.props", lambda m: any(lock._is_owned() for lock in list(m._author_locks.values())))
    look("config._LOCK", "app.core.config", lambda m: m._LOCK._is_owned())
    look("stat_rules lock", "app.core.stat_rules", lambda m: m._snapshot_lock._is_owned())
    look("transaction", "app.core.db", lambda m: getattr(m._LOCAL, "tx_depth", 0))
    return found


def install() -> None:
    from app.core import write_gate
    enter_now = write_gate._enter_now

    def probed():
        global entries
        lease = write_gate._current.get()
        if not (lease is not None and lease.members) and sys._getframe(1).f_code.co_name != "try_writing":
            entries += 1
            for name in held():
                where = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_stack()[:-1]
                         if Path(f.filename).name not in ("contextlib.py", "write_gate.py", "runpy.py")]
                findings.setdefault(f"{name}: {' < '.join(reversed(where[-6:]))}", 0)
        return enter_now()
    write_gate.applies = lambda: True
    write_gate._enter_now = probed


def probe(script: str, report: str) -> None:
    """In a process of its own: run the script under the probe and write down what was seen."""
    install()
    sys.argv = [script]
    try:
        runpy.run_path(script, run_name="__main__")
    finally:
        Path(report).write_text(json.dumps([entries, list(findings)]), encoding="utf-8")


def self_test(root: Path) -> list:
    os.environ["STORAGE_DIR"] = str(root / "world")
    os.environ["INSTANCE_DIR"] = str(root / "instance")
    from app.core import paths
    paths.init(root / "world")
    from app.core import config, db, props, stat_rules, write_gate
    from app.models import inventory, rules, world
    db.init_schema()
    install()
    failed = []

    def check(name: str, ok: bool, got: object = "") -> None:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f" — {got}"))
        if not ok:
            failed.append(name)

    def seen(enter=write_gate.writing) -> list:
        findings.clear()
        with enter():
            pass
        return [text.split(":")[0] for text in findings]

    for name, lock in (("world_write_lock", world.world_write_lock), ("rules.layer_lock", rules.layer_lock()),
                       ("item_write_lock", inventory.item_write_lock()), ("props author mutex", props._author_mutex("a")),
                       ("config._LOCK", config._LOCK), ("stat_rules lock", stat_rules._snapshot_lock),
                       ("transaction", db.transaction())):
        with lock:
            got = seen()
            check(f"violation found: {name}", got == [name], got)
    check("nothing without a lock", seen() == [])
    with world.world_write_lock:
        check("try_writing() may hold one", seen(write_gate.try_writing) == [])
    with write_gate.writing(), world.world_write_lock:
        check("nor inside a stay the context has", seen() == [])
    return failed


def run(script: str, root: Path) -> tuple:
    report = root / (Path(script).stem + ".json")
    env = {k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}
    try:
        done = subprocess.run([sys.executable, __file__, "--probe", script, str(report)], cwd=REPO, env=env,
                              capture_output=True, text=True, timeout=280)
    except subprocess.TimeoutExpired:
        return script, "a timeout", 0, ["no report"]
    seen, bad = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else (0, ["no report"])
    return script, done.returncode, seen, bad


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="smoke-gate-locks-") as temp:
        root = Path(temp)
        print("A) the probe finds what it looks for")
        failed = self_test(root)
        print("B) the order at every entry")
        scripts = sys.argv[1:] or [f"scripts/smoke_{name}.py" for name in SCRIPTS]
        with ThreadPoolExecutor(6) as pool:
            for script, code, seen, bad in pool.map(lambda s: run(s, root), scripts):
                ok = seen > 0 and not bad
                print(f"  {'ok  ' if ok else 'FAIL'} {script}: {seen} entries, {len(bad)} with a lock in hand"
                      + (f" (the script itself ended with {code})" if code else ""))
                for text in bad:
                    print(f"         {text}")
                if not ok:
                    failed.append(script)
    print("all checks passed" if not failed else f"FAILED: {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        probe(sys.argv[2], sys.argv[3])
    else:
        sys.exit(main())
