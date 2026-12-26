#!/usr/bin/env python3
"""The core imports nothing from the routes (review 2026-12-25, server-structure #9).

Usage: ./.venv/bin/python scripts/smoke_core_imports.py
Reads source text only; no server, no world.

A route is an HTTP adapter around the core. A core function that reaches back into one loads the whole router stack for a
helper, and the helper cannot be changed without knowing who else calls it.

[1] Self-test on six lines: ``from app.routes.x import y``, ``from app.routes import x``, ``from app import routes``,
    ``import app.routes.x``, ``import_module("app.routes.x")`` and ``from ..routes import x`` count (6);
    ``from app.core import routes_of`` and the words in a comment or a docstring do not.
[2] No module of app/ outside app/routes/ and app/server.py (which mounts the routers) has one, on whatever line.
[3] No route module calls another one's private helper: ``from app.routes.a import _b`` in app/routes/ may only fall
    from the six imports that stood on 2026-12-25 in prop_variants.py; the ones left are named in ALLOWED."""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
#: (importing file, imported name) in app/routes/ that are left on purpose.
ALLOWED = {("app/routes/prop_actions.py", "_player_action_gate")}
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:600] + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def routes_imports(source: str, package: str = "app.core") -> list:
    """The lines of ``source`` (a module in ``package``) that import from app.routes."""
    out = []
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
            names = [base] + [f"{base}.{a.name}" for a in node.names]
        elif (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)
              and (getattr(node.func, "attr", "") or getattr(node.func, "id", "")) in ("import_module", "__import__")):
            names = [str(node.args[0].value)]
        if any(n == "app.routes" or n.startswith("app.routes.") for n in names):
            out.append(node.lineno)
    return sorted(out)


def main() -> int:
    sample = ("from app.routes.x import y\nfrom app.routes import x\nfrom app import routes\nimport app.routes.x\n"
              "import_module('app.routes.x')\nfrom ..routes import x\nfrom app.core import routes_of\n"
              "# from app.routes import x\n'''from app.routes import x'''\n")
    check("[1] self-test", routes_imports(sample), [1, 2, 3, 4, 5, 6])
    found, private = [], []
    for path in sorted((ROOT / "app").rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        if name == "app/server.py":
            continue
        if not name.startswith("app/routes/"):
            package = ".".join(path.relative_to(ROOT).with_suffix("").parts[:-1])
            found += [f"{name}:{line}" for line in routes_imports(source, package)]
            continue
        private += [(name, a.name) for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.routes.")
                    for a in node.names if a.name.startswith("_")]
    check("[2] nothing below the routes imports them", found, [])
    check("[3] no private helper of another route", sorted(set(private) - ALLOWED), [])
    print("\nALL GREEN" if not FAILS else "\nFAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
