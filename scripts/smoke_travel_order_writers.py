#!/usr/bin/env python3
"""Every remover and writer of a stored journey has a way to its travel order
(plan E6 Task 2, decision 8: "the one exit every remover takes").

Usage: ./.venv/bin/python scripts/smoke_travel_order_writers.py

An AST scan over app/ and plugins/ (os.walk with followlinks, so the private
packs behind the symlinks are read as well; neither git grep nor rglob follows
them). It finds every site that removes or writes the profile key "journey":

    X.pop("journey", ...)       X["journey"] = ...       del X["journey"]

and holds each against ALLOWED, which names the site's way to the travel
order. A site that is not listed fails (a new writer must publish, end or drop
its order — or say why it needs none), a listed site that no longer exists
fails too (a stale entry would let a new site of the same name slip through).
No server, no world, no storage: it only parses source files.

The inventory at the time of writing (hand-checked against the code):

  app/core/travel_engine.py   get_journey               pop x2     in-memory mirror; the
                                                                   remover (clear_movement_target
                                                                   -> set_movement_target, or
                                                                   cancel_journey) ran before it
  app/core/travel_engine.py   get_journey               assign x2  one-time normalization of
                                                                   execution_kind; the order is
                                                                   unchanged (same order_id)
  app/core/travel_engine.py   start_journey             assign     publish_start (and dropped
                                                                   for the replaced journey)
  app/core/travel_engine.py   cancel_journey            pop        dropped / ended
  app/core/travel_orders.py   _lift_and_publish         assign     publishes under the lock
  app/models/character.py     set_movement_target       pop        dropped after the lock
  app/models/character.py     save_character_current_location
                                                        pop x2     teleport -> dropped (snap);
                                                                   arrival -> ended by
                                                                   _settle_arrival

The self-check at the end runs the same scanner on a hand-written source with
one site of each form and expects three hits.
"""
import ast
import os
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

ALLOWED = {
    ("app/core/travel_engine.py", "get_journey", "pop"): (2, "in-memory mirror after the remover"),
    ("app/core/travel_engine.py", "get_journey", "assign"): (2, "normalization, same order_id"),
    ("app/core/travel_engine.py", "start_journey", "assign"): (1, "publish_start"),
    ("app/core/travel_engine.py", "cancel_journey", "pop"): (1, "dropped / ended"),
    ("app/core/travel_orders.py", "_lift_and_publish", "assign"): (1, "publishes"),
    ("app/models/character.py", "set_movement_target", "pop"): (1, "dropped"),
    ("app/models/character.py", "save_character_current_location", "pop"): (2, "teleport dropped; arrival ended"),
}


def _is_key(node) -> bool:
    return isinstance(node, ast.Constant) and node.value == "journey"


def sites(source: str):
    """(innermost function, kind) for every journey site of one source."""
    found = []

    def visit(node, func):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr == "pop" and child.args and _is_key(child.args[0])):
                found.append((func, "pop"))
            elif isinstance(child, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                if any(isinstance(t, ast.Subscript) and _is_key(t.slice) for t in targets):
                    found.append((func, "assign"))
            elif isinstance(child, ast.Delete):
                if any(isinstance(t, ast.Subscript) and _is_key(t.slice) for t in child.targets):
                    found.append((func, "del"))
            visit(child, inner)
    visit(ast.parse(source), "<module>")
    return found


def scan() -> Counter:
    counts: Counter = Counter()
    for base in ("app", "plugins"):
        for dirpath, _dirs, files in os.walk(REPO / base, followlinks=True):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = Path(dirpath) / name
                rel = path.relative_to(REPO).as_posix()
                for func, kind in sites(path.read_text(encoding="utf-8")):
                    counts[(rel, func, kind)] += 1
    return counts


def main() -> int:
    fails = []
    counts = scan()
    for key, n in sorted(counts.items()):
        want = ALLOWED.get(key)
        if want is None:
            fails.append(f"new journey site without a way to its order: {key} x{n}")
        elif want[0] != n:
            fails.append(f"{key}: {n} sites, the inventory says {want[0]}")
        else:
            print(f"  ok   {key[0]} {key[1]} {key[2]} x{n}: {want[1]}")
    for key in ALLOWED:
        if key not in counts:
            fails.append(f"stale inventory entry (no such site any more): {key}")
    probe = ("def f(p):\n    p.pop('journey', None)\n    p['journey'] = {}\n    del p['journey']\n"
             "    p.pop('other')\n    p['journey_id'] = 1\n")
    got = sites(probe)
    if got != [("f", "pop"), ("f", "assign"), ("f", "del")]:
        fails.append(f"self-check: {got!r}")
    else:
        print("  ok   self-check: three forms found, two look-alikes ignored")
    for f in fails:
        print("  FAIL", f)
    print(f"\n{'OK' if not fails else 'FAILED'}: {len(fails)} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
