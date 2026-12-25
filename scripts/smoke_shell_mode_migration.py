"""Smoke: A168 — "Shell from the body" becomes its own mode (``app/core/shell_mode_migration.py``).

Usage:
    ./.venv/bin/python scripts/smoke_shell_mode_migration.py   (no server; a world in a temp folder)

Expected by hand from the rule (shell when a character stored ``mesh_shape: "shell"``, or close-fitting —
every slot in {underwear_top, underwear_bottom, legs}, no covers, not closable — and nobody stored
``"as_generated"``; only pieces in mode own_mesh are judged):

  briefs, own_mesh, no stored choice              -> shell   (the old Auto made shells of it)
  briefs, own_mesh, one wearer stored as_generated -> None   (stays own mesh)
  jeans (bottom), own_mesh, a wearer stored shell -> shell
  jeans (bottom), own_mesh, no stored choice      -> None
  briefs, mode in_body                            -> None   (only own-mesh pieces are judged)
  briefs, mode shell already                      -> None
  a hair garment (category garment)               -> None

A write that is refused (a trigger on the row of the item "jeans", and a shared file that cannot be written). World items:
briefs, jeans, own_mesh both. Kira stored shell for jeans and as_generated for the shared briefs s_briefs.
  start 1  jeans refused, shared refused: judged {briefs: shell}; Kira keeps both values; the flag names jeans only
  then     somebody picks own_mesh for briefs again
  start 2  nothing refused: judged {jeans: shell}; briefs stays own_mesh (a whole second run would make it shell); s_briefs
           stays own_mesh (without the kept value it would become shell); Kira's setting is gone; the flag is "1"
  start 3  None
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="smoke_shell_mode_")
os.environ["STORAGE_DIR"] = TMP
os.environ["INSTANCE_DIR"] = TMP
from app.core import paths  # noqa: E402

paths.init(TMP)
from app.core.shell_mode_migration import judge  # noqa: E402

FAILS = []


def piece(slots, mode, covers=()):
    return {"category": "outfit_piece", "outfit_piece": {"slots": list(slots), "covers": list(covers),
                                                         "mesh_mode": mode}}


cases = [
    ("briefs own_mesh, no choice", piece(["underwear_bottom"], "own_mesh"), [], "shell"),
    ("briefs own_mesh, as_generated stored", piece(["underwear_bottom"], "own_mesh"), ["auto", "as_generated"], None),
    ("jeans own_mesh, shell stored", piece(["bottom"], "own_mesh", ["underwear_bottom"]), ["shell"], "shell"),
    ("jeans own_mesh, no choice", piece(["bottom"], "own_mesh", ["underwear_bottom"]), [], None),
    ("briefs in_body", piece(["underwear_bottom"], "in_body"), ["shell"], None),
    ("briefs already shell", piece(["underwear_bottom"], "shell"), [], None),
    ("hair garment", {"category": "garment", "garment": {"kind": "hair"}}, [], None),
]
for name, item, choices, want in cases:
    got = judge(item, choices)
    print(("ok   " if got == want else "FAIL ") + f"{name}: {got!r}")
    if got != want:
        FAILS.append(name)


def check(label, got, want):
    print(("ok   " if got == want else "FAIL ") + label + ("" if got == want else f": {got!r}, expected {want!r}"))
    if got != want:
        FAILS.append(label)


def refused_write():
    from pathlib import Path
    from unittest.mock import patch
    from app.core import build_state, config, db, shell_mode_migration as shell
    from app.core.garment_fit_settings import SETTINGS_KEY
    from app.models import character, inventory
    from app.models.world import get_world_setting
    config.load()
    db.init_schema()
    shared = Path(TMP) / "shared-items.json"
    shared.write_text(json.dumps({"items": [{"id": "s_briefs", "name": "s_briefs", **piece(["underwear_bottom"], "own_mesh")}]}),
                      encoding="utf-8")

    def mode(item_id):
        return next(i for i in inventory._load_items() + inventory._load_shared_items()
                    if i["id"] == item_id)["outfit_piece"]["mesh_mode"]

    def refuse(*_args, **_kwargs):
        raise OSError("read-only")

    with patch.object(inventory, "_get_shared_items_file", return_value=shared):
        briefs = {"id": "briefs", "name": "briefs", **piece(["underwear_bottom"], "own_mesh")}
        assert inventory._save_items([briefs, {"id": "jeans", "name": "jeans", **piece(["bottom"], "own_mesh")}])
        stored = {"jeans": {"mesh_shape": "shell"}, "s_briefs": {"mesh_shape": "as_generated"}}
        assert character.save_character_profile("Kira", {"name": "Kira", SETTINGS_KEY: stored}, create_new=True)
        with db.transaction() as conn:
            conn.execute("CREATE TRIGGER refuse BEFORE INSERT ON items WHEN NEW.id='jeans' BEGIN SELECT RAISE(ABORT, 'refused'); END")
        with patch.object(inventory, "_save_shared_items", refuse):
            first = shell.migrate_shell_mode_once()
        check("start 1: only what was saved counts", first["items"], {"briefs": "shell"})
        check("start 1: Kira keeps both values", character.get_character_profile("Kira").get(SETTINGS_KEY), stored)
        check("start 1: the flag names the item", get_world_setting(shell.FLAG), 'retry:["jeans"]')
        with db.transaction() as conn:
            check("start 1: a build export carries the marker as finished",
                  build_state._read_markers(conn)["world_kv"].get(shell.FLAG), "done")
            conn.execute("DROP TRIGGER refuse")
        assert inventory._save_items([briefs])
        second = shell.migrate_shell_mode_once()
        check("start 2: the item is judged by the kept value", second["items"], {"jeans": "shell"})
        check("start 2: the modes", [mode(i) for i in ("jeans", "briefs", "s_briefs")], ["shell", "own_mesh", "own_mesh"])
        check("start 2: the setting is gone", character.get_character_profile("Kira").get(SETTINGS_KEY) or {}, {})
        check("start 2: the flag", get_world_setting(shell.FLAG), "1")
        check("start 3: nothing to do", shell.migrate_shell_mode_once(), None)


refused_write()
print("FAILED: " + ", ".join(FAILS) if FAILS else "all pass")
sys.exit(1 if FAILS else 0)
