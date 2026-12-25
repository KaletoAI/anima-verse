#!/usr/bin/env python3
"""AST guard: no profile, config or inventory read-modify-write without ``keyed_lock``.

Usage:
    ./.venv/bin/python scripts/smoke_profile_rmw_lock.py

Pure static check — no world DB, no server, no storage directory at all.

WHAT IT CHECKS AND WHY (DATA-3 of the 2026-09-20 review)

``save_character_profile`` writes the WHOLE ``profile_json`` blob from the
dict it is handed. So this shape

    profile = get_character_profile(name)      # read
    profile["x"] = 1                           # modify
    save_character_profile(name, profile)      # write

silently drops every change another thread made to ANY other field of that
character between the read and the write — not only to ``x``. Since the
routes moved into the threadpool (2026-08-24) nothing serializes those two
threads any more; the replacement is ``keyed_lock("character_profile", name)``
around read AND write (``app/core/keyed_lock.py``).

The rule this file enforces, derived by hand from that contract:

    In one function body, a call ``get_character_profile(X)`` followed by a
    call ``save_character_profile(X, …)`` with the SAME first-argument source
    text is a read-modify-write. BOTH calls must sit inside a ``with``
    statement whose context manager is ``keyed_lock("character_profile", …)``.

The CONFIG of a character is the same shape: ``save_character_config`` replaces
the whole ``config_json``, and the character sheet sends its stores in
parallel. So the rule holds for ``get_character_config(X)`` →
``save_character_config(X, …)`` too, under the SAME lock: a config writer on
any other namespace does not exclude the rest and is reported.

The INVENTORY is written row by row (``inventory._write_inventory_rows``), each
row from the entry read before. Every call of it must stand inside the lock.

Deliberate limits of the rule (so the result is honest rather than clever):

  * Same function body only. A read in one function and a write in another is
    not matched — the caller may well hold the lock (that is exactly how the
    equip routes work: the route locks, ``inventory.equip_piece`` writes).
  * Same first-argument SOURCE TEXT. ``get_character_profile(name)`` followed
    by ``save_character_profile(other, …)`` is two different characters and no
    pair.
  * A nested ``def`` is its own body and is checked separately.
  * The lock KEY is not compared — only the namespace ``"character_profile"``.
    A keyed lock on the wrong key would be a different (much rarer) bug and
    proving the key is the character would need type inference.
  * ``interaction_engine.pair_profile_locks(a, b)`` and
    ``interaction_engine.profile_locks(*names)`` count as the lock too.
    It IS that lock, twice: a pair write touches BOTH partners' blobs, and
    the helper takes ``keyed_lock("character_profile", …)`` for each of them
    in sorted-name order (the one fixed order that keeps two threads ending
    the same pair from opposite ends out of a deadlock). Spelling the two
    acquires out at every call site would be the same thing written worse.

EXPECTED RESULT: zero unexpected violations. Every site that is deliberately
left unlocked stands in ALLOWLIST below WITH ITS REASON. Packages that are
symlinks into the private pack repo are NOT scanned (``Path.rglob`` does not
follow them), although they call the same API: a pass says nothing about them.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("app", "plugins")

#: (what, reader, writer) of the stores that are written back whole.
STORES = (("profile", "get_character_profile", "save_character_profile"),
          ("config", "get_character_config", "save_character_config"))
#: The one writer of inventory rows; every call needs the lock.
ROW_WRITE = "_write_inventory_rows"
LOCK_NS = "character_profile"
#: Helpers that ARE ``keyed_lock(LOCK_NS, …)`` — see the docstring.
LOCK_HELPERS = ("pair_profile_locks", "profile_locks")

#: ``<path>::<function>`` sites this check accepts WITHOUT the lock, each with
#: the reason it is safe (or who owns the fix). Anything not listed fails.
ALLOWLIST = {
    # --- the lock lives one level up, in the HTTP route -------------------
    "app/models/inventory.py::equip_piece":
        "routes/inventory.py + routes/play.py take keyed_lock('character_profile') "
        "around the call — the route owns the whole equip span, which is wider "
        "than this function (the lock is re-entrant since 2026-09-21, so a "
        "second acquire here would be legal but would not widen anything)",
    "app/models/inventory.py::unequip_piece":
        "same: the equip/unequip routes hold the lock around this call",
    "app/models/inventory.py::apply_equipped_pieces":
        "same: /apply-equipped-pieces and /apply-outfit-set hold the lock",
    "app/models/inventory.py::equip_item":
        "same: POST /inventory/characters/{n}/equip holds the lock around it",
    "app/models/inventory.py::unequip_item":
        "same: POST /inventory/characters/{n}/unequip holds the lock around it",

    # --- creation paths: nobody else can hold this profile yet ------------
    "app/core/character_io.py::import_character_from_zip":
        "import CREATES the character row; there is no concurrent writer of a "
        "character that is not in the roster yet",

    # --- one-time boot migrations: single-threaded, before the routers ----
    "app/core/appearance_token_migration.py::migrate_dead_appearance_tokens_once":
        "boot migration (server.py lifespan, before the routers are reachable)",
    "app/core/game_calendar_migration.py::_migrate_profiles":
        "boot migration, same window",
    "app/core/height.py::migrate_height_to_profile_once":
        "boot migration, same window",
    "app/core/workflow_spec_migration.py::migrate_legacy_workflow_specs_once":
        "boot migration, same window",
    "app/models/character_template.py::normalize_character_template":
        "boot normalisation, same window (character_template.py is not part of "
        "the 2026-09-20 fix round either)",
    "app/models/character_template.py::migrate_prune_stale_stats_once":
        "boot migration, same window",

}
#: The same for the config. Empty: every config writer this check can see takes
#: the lock (not the symlinked private packs, see the docstring).
CONFIG_ALLOWLIST: dict = {}


def _is_call(node, name):
    return (isinstance(node, ast.Call)
            and ((isinstance(node.func, ast.Name) and node.func.id == name)
                 or (isinstance(node.func, ast.Attribute) and node.func.attr == name)))


def _is_profile_lock(node):
    """True for ``keyed_lock("character_profile", …)`` as a context manager —
    or for one of :data:`LOCK_HELPERS`, which are that lock by definition."""
    if any(_is_call(node, h) for h in LOCK_HELPERS):
        return True
    if not _is_call(node, "keyed_lock") or not node.args:
        return False
    first = node.args[0]
    return isinstance(first, ast.Constant) and first.value == LOCK_NS


def _src(node):
    try:
        return ast.unparse(node)
    except Exception:
        return "<?>"


def _walk_with_blocks(body, locked, out, names):
    """Statement walk that keeps the lock state across compound statements."""
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            inner = locked or any(_is_profile_lock(it.context_expr)
                                  for it in stmt.items)
            _walk_with_blocks(stmt.body, inner, out, names)
            continue
        _collect_calls_shallow(stmt, locked, out, names)
        for field in ("body", "orelse", "finalbody"):
            sub = getattr(stmt, field, None)
            if sub:
                _walk_with_blocks(sub, locked, out, names)
        for handler in getattr(stmt, "handlers", []) or []:
            _walk_with_blocks(handler.body, locked, out, names)


def _collect_calls_shallow(stmt, locked, out, names):
    """Calls of ``names`` (reader, writer) in ``stmt`` itself, not in its nested statement lists."""
    read, write = names
    skip = set()
    for field in ("body", "orelse", "finalbody"):
        for sub in getattr(stmt, field, []) or []:
            for n in ast.walk(sub):
                skip.add(id(n))
    for handler in getattr(stmt, "handlers", []) or []:
        for n in ast.walk(handler):
            skip.add(id(n))
    for node in ast.walk(stmt):
        if id(node) in skip:
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _is_call(node, read) and node.args:
            out.append(("read", _src(node.args[0]), locked, node.lineno))
        elif _is_call(node, write) and node.args:
            out.append(("write", _src(node.args[0]), locked, node.lineno))


def check_function(fn, names) -> list:
    """Unlocked read-modify-write pairs of one function body."""
    calls: list = []
    _walk_with_blocks(fn.body, False, calls, names)
    calls.sort(key=lambda c: c[3])
    bad = []
    for i, (kind_w, arg_w, locked_w, line_w) in enumerate(calls):
        if kind_w != "write":
            continue
        # The read that FEEDS this write is the last one of the same argument
        # before it. An earlier read of the same character does not make the
        # write unsafe — re-reading under the lock right before writing is the
        # correct fix, and the stale copy above it is only a decision read.
        read = None
        for cand in calls[:i]:
            if cand[0] == "read" and cand[1] == arg_w:
                read = cand
        if read is None:
            continue
        if not (read[2] and locked_w):
            bad.append((arg_w, read[3], line_w))
    return bad


def unlocked_row_writes(fn) -> list:
    """Lines of ``fn`` that write inventory rows outside the lock."""
    calls: list = []
    _walk_with_blocks(fn.body, False, calls, ("", ROW_WRITE))
    return [line for _kind, _arg, locked, line in calls if not locked]


def main() -> int:
    findings = []
    seen_allow = set()
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if "/node_modules/" in rel or "/__pycache__/" in rel:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except Exception as e:
                print(f"  ! could not parse {rel}: {e}")
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                key = f"{rel}::{node.name}"
                for (what, read, write), allow in zip(STORES, (ALLOWLIST, CONFIG_ALLOWLIST)):
                    bad = check_function(node, (read, write))
                    if bad and key in allow:
                        seen_allow.add(key)
                        continue
                    for arg, lr, lw in bad:
                        findings.append(f"{rel}:{lr}->{lw}  {node.name}({arg}) [{what}]")
                findings.extend(f"{rel}:{line}  {node.name} [inventory rows]"
                                for line in unlocked_row_writes(node))

    print("=" * 72)
    print("profile / config / inventory write without keyed_lock('character_profile')")
    print("=" * 72)
    stale = sorted((set(ALLOWLIST) | set(CONFIG_ALLOWLIST)) - seen_allow)
    for key in stale:
        print(f"  note: allowlist entry no longer matches a finding: {key}")
    if findings:
        print(f"\nFAIL — {len(findings)} unlocked write(s):")
        for f in findings:
            print(f"  {f}")
        print("\nFix: wrap read AND write in "
              "`with keyed_lock(\"character_profile\", <name>):`, or add the "
              "site to ALLOWLIST in this file WITH the reason.")
        return 1
    print(f"\nPASS — no unlocked writes "
          f"({len(seen_allow)} allowlisted site(s) skipped).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
