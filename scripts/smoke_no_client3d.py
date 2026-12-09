#!/usr/bin/env python3
"""Smoke: no tracked file outside the history folders names the deleted browser client.

Usage:  ./.venv/bin/python scripts/smoke_no_client*.py
        (the glob, because this file never spells the deleted name out)

Why (K2 of the client-execution wrap-up, plan E7): the browser 3D client and
its workspace were deleted in plan E3; the native Godot client in `native/`
replaced it. Sources, package descriptions, the contract head, the CORS default
and even the built admin/HUD bundle maps kept naming the deleted workspace —
references into a directory that no longer exists (two kinds of tests even
resolved modules through its `package.json` and failed outright). This check
keeps the name from coming back.

What is checked: every file of `git ls-files` is read as bytes; a file whose
content contains the deleted workspace's name is reported. The name is built
at runtime from two parts, so this file never matches itself and needs no
exception by file name.

Exceptions (history, on purpose):
  * `docs/superpowers/`     — dated specs, plans and measurements record what
                               was true when they were written.
  * `development_instructions/` — the plan ledger, same reason (gitignored
                               today; excluded so a tracked straggler stays history).
  * `.superpowers/`         — the per-plan work folders of the agent runs.

Expected result: 0 files (hand count: the deletion of the workspace leaves no
legitimate present-tense reader of the name outside those three folders).
No server, no world DB, nothing from `app` is imported.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEEDLE = ("client" + "3d").encode()
EXCLUDED = ("docs/superpowers/", "development_instructions/", ".superpowers/")


def offenders() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                         capture_output=True).stdout
    hits = []
    for raw in out.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        if rel.startswith(EXCLUDED):
            continue
        path = ROOT / rel
        if path.is_symlink() or not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if NEEDLE in data:
            hits.append(rel)
    return hits


def main() -> int:
    hits = offenders()
    if hits:
        print(f"FAIL: {len(hits)} tracked file(s) still name the deleted browser client:")
        for h in hits:
            print("  " + h)
        return 1
    print("PASS: no tracked file outside the history folders names the deleted browser client")
    return 0


if __name__ == "__main__":
    sys.exit(main())
