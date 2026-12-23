#!/usr/bin/env python3
"""Guard: every table, world_kv key and storage folder of a world has a side (app/core/world_partition.py).

Usage:  ./.venv/bin/python scripts/smoke_world_partition.py

No server and no real world is touched; the world is a temp folder. The private packs repo is read when it lies beside
this one, also from a git worktree, which lacks the symlinks to it.

EXPECTED VALUES, by hand from docs/superpowers/plans/2026-12-23-world-variants-stage1.md Task 1

  Build tables (18): locations rooms terrain_types terrain_areas height_areas world_props world_lights scenery
    building_styles_world rules prompt_filters llm_template_overrides items activities pose_catalog_world
    clip_transitions_world quest_templates image_metadata
  Partly build: quest_templates kept=1, image_metadata directory='world_gallery'
  Build keys (1): walk.bounds
  Build folders (9): props door_models locations world_gallery items footwear jewellery config.json world_setup.json
  Derived: world_heightfield world_height_tile_stats, folder .cache
  Play: status_modifiers room_furnish; transformation: definitions = character, active and cooldown = play

  Row filter, on 2 templates (kept 1 and 0) and 2 images (world_gallery and images): 1 of 2 rows each.

WHAT IS CHECKED

  a) The names in sqlite_master after init_schema(), plus every table a CREATE TABLE literal in app/ or a package names
     (a package creates its tables only when it is active, so they are stubbed here from the source).
  b) Every world_kv key in the code: the key argument of each execute() that names world_kv, and — where that key is a
     parameter — the argument of every caller, up to a constant or the constant start of an f-string.
  c) Every first path component joined to the storage folder.
  d) Counter-proofs: an added table, key and folder without a side are each reported by name.
  e) Nothing has two sides.

A key or folder the scan cannot resolve must stand in UNRESOLVED with the reason; an entry nobody needs any more fails too.
"""
import ast
import os
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PACKS = REPO.parent / "anima-verse-packs" / "packs"
sys.path.insert(0, str(REPO))

UNRESOLVED = {
    ("kv", "app/core/game_calendar_migration.py", "_migrate_sleep_start"):
        "writes back the keys its own SELECT ... LIKE 'sleep_start:%' found",
    ("kv", "app/core/character_reset.py", "_reset_day_cursor"):
        "loops over day_cursor, sleep_start and woke_main_sleep, all three assigned as prefixes",
    ("entry", "app/models/world.py", "_migrate_references_to_ids"):
        "<user name>.json, the user profile of a world from before the database",
    ("entry", "app/core/world_dev_media.py", "_abs"):
        "turns a stored storage-relative media path back into a file",
    ("entry", "app/imagegen/source_refs.py", "source_references"):
        "turns a stored storage-relative image path back into a file",
    ("entry", "app/routes/api_images.py", "_resolve_in_storage"):
        "serves an existing file by the storage-relative path of the request",
}

#: Not world.db: this module's tables live in task_queue.db.
OTHER_DATABASE = {"app/core/task_queue.py"}

FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  ok   " if ok else "  FAIL ") + (label if ok else f"{label}\n         got      {got!r}\n         expected {want!r}"))
    if not ok:
        FAILS.append(label)


# --- the source scan ---------------------------------------------------------------------------------------------------

class Module:
    def __init__(self, label, name, tree):
        self.label, self.name, self.tree = label, name, tree
        self.parent, self.nodes = {}, [tree]
        for node in self.nodes:                 # grows while it is read: every node once
            for child in ast.iter_child_nodes(node):
                self.parent[child] = node
                self.nodes.append(child)
        self.calls = [n for n in self.nodes if isinstance(n, ast.Call)]
        self.constants, self.imports, self.functions = {}, {}, {}
        for node in tree.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            for target in targets:
                if isinstance(target, ast.Name) and node.value is not None:
                    self.constants[target.id] = node.value
        for node in self.nodes:
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (node.module, alias.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions.setdefault(node.name, node)

    def function_of(self, node):
        while node in self.parent:
            node = self.parent[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node
        return None


def parameters(function):
    a = function.args
    return [p.arg for p in a.posonlyargs + a.args + a.kwonlyargs]


def called(node):
    return getattr(node.func, "id", None) or getattr(node.func, "attr", None)


class Scan:
    """Resolves the keys and folder names of a set of modules. A resolved name is ``(text, exact)``: with
    ``exact=False`` it is the constant start of an f-string."""

    def __init__(self, sources):
        self.locals = {}
        self.modules = {m.name: m for m in (Module(label, name, ast.parse(text)) for label, name, text in sources)}

    # names --------------------------------------------------------------------------------------------------------------

    def resolve(self, node, module, function, depth=0):
        """Every text ``node`` can be, None when one of them is unknown."""
        if node is None or depth > 8:
            return None
        again = lambda n, m=module, f=function: self.resolve(n, m, f, depth + 1)
        if isinstance(node, ast.Constant):
            return [(node.value, True)] if isinstance(node.value, str) else None
        if isinstance(node, (ast.Tuple, ast.List)):
            return self.union([again(e) for e in node.elts])
        if isinstance(node, ast.IfExp):
            return self.union([again(node.body), again(node.orelse)])
        if isinstance(node, ast.JoinedStr):
            return self.concat([again(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.concat([again(node.left), again(node.right)])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self.concat([again(node.left), [("/", True)], again(node.right)])
        if isinstance(node, ast.Call):
            if called(node) in ("Path", "str") and len(node.args) == 1:
                return again(node.args[0])
            target = self.function_named(node.func, module)
            if target:
                owner, body = target
                returns = [n.value for n in ast.walk(body) if isinstance(n, ast.Return)]
                return self.union([again(r, owner, body) for r in returns]) if returns else None
            return None
        if isinstance(node, ast.Name):
            values = self.local_values(node.id, function)
            if values is not None:
                return self.union([again(v) for v in values])
            if node.id in module.constants:
                return again(module.constants[node.id], module, None)
            source, name = module.imports.get(node.id, (None, None))
            return self.constant_of(source, name, depth)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            source, name = module.imports.get(node.value.id, (None, None))
            return self.constant_of(f"{source}.{name}", node.attr, depth) if source else None
        return None

    def constant_of(self, module_name, name, depth):
        owner = self.modules.get(module_name)
        value = owner.constants.get(name) if owner else None
        return self.resolve(value, owner, None, depth + 1) if value is not None else None

    @staticmethod
    def union(parts):
        if not parts or any(p is None for p in parts):
            return None
        return sorted({name for part in parts for name in part})

    @staticmethod
    def concat(parts):
        texts = [("", True)]
        for part in parts:
            texts = [(a + b, exact) if open_ else (a, False)
                     for a, open_ in texts for b, exact in (part if part is not None else [("", False)])]
        return None if any(not t for t, _ in texts) else sorted(set(texts))

    def local_values(self, name, function):
        """What a local name is bound to: its assignments and the sequences it loops over, ``None`` among them for a
        value from outside (parameter, unpacking). None: not a local."""
        if function is None:
            return None
        if function not in self.locals:
            self.locals[function] = bound = {p: [None] for p in parameters(function)}
            for node in ast.walk(function):
                if isinstance(node, ast.Assign):
                    pairs = [(target, node.value) for target in node.targets]
                elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                    pairs = [(node.target, node.value)]
                elif isinstance(node, (ast.For, ast.comprehension)):
                    pairs = [(node.target, node.iter)]
                else:
                    continue
                for target, value in pairs:
                    if isinstance(target, ast.Name):
                        bound.setdefault(target.id, []).append(value)
                    elif isinstance(target, ast.Tuple):
                        for element in target.elts:
                            if isinstance(element, ast.Name):
                                bound.setdefault(element.id, []).append(None)
        return self.locals[function].get(name)

    def function_named(self, func, module):
        if isinstance(func, ast.Name):
            if func.id in module.functions:
                return module, module.functions[func.id]
            source, name = module.imports.get(func.id, (None, None))
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in module.imports:
            source, name = ".".join(module.imports[func.value.id]), func.attr
        else:
            return None
        owner = self.modules.get(source)
        return (owner, owner.functions[name]) if owner and name in owner.functions else None

    # world_kv -----------------------------------------------------------------------------------------------------------

    def kv_keys(self):
        """``(site, names or None)`` per world_kv key expression in the code."""
        found, accessors, waiting = [], {}, []
        for module in self.modules.values():
            for node in module.calls:
                if called(node) in ("execute", "executemany") and node.args:
                    for key in self.sql_keys(node, module):
                        waiting.append((module, node, key))
        while waiting:
            for module, node, key in waiting:
                function = module.function_of(node)
                if isinstance(key, ast.Name) and function and key.id in parameters(function):
                    accessors.setdefault((function.name, key.id), parameters(function).index(key.id))
                    continue
                site = (module.label, function.name if function else "")
                found.append((site, [key] if isinstance(key, tuple) else self.resolve(key, module, function)))
            waiting = []
            for (name, parameter), index in list(accessors.items()):
                if index is None:
                    continue
                accessors[(name, parameter)] = None         # its callers are collected once
                for module in self.modules.values():
                    for node in module.calls:
                        if called(node) == name:
                            keyword = [k.value for k in node.keywords if k.arg == parameter]
                            key = node.args[index] if len(node.args) > index else keyword[0] if keyword else None
                            waiting.append((module, node, key))
        self.accessors = sorted({name for name, _ in accessors})
        return found

    @staticmethod
    def sql_keys(call, module):
        """The key expressions of one execute() on world_kv; a key written into the SQL comes back as a resolved name."""
        parts = [n.value for n in ast.walk(call.args[0]) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        sql = " ".join("".join(parts).split())
        if not re.search(r"\bworld_kv\b", sql):
            return []
        literal = [(m.group(1).split("%")[0], "%" not in m.group(1)) for m in re.finditer(r"\bkey\s*(?:=|LIKE)\s*'([^']+)'", sql)]
        if literal:
            return literal
        params = call.args[1] if len(call.args) > 1 else None
        if re.search(r"\bkey IN \(", sql):
            return [params]
        marker = re.search(r"\bkey\s*=\s*\?", sql)
        index = sql[:marker.start()].count("?") if marker and not sql.startswith("INSERT") else 0
        if isinstance(params, (ast.Tuple, ast.List)) and len(params.elts) > index:
            return [params.elts[index]]
        return [None]

    # storage folder -----------------------------------------------------------------------------------------------------

    def is_root(self, node, module, function, depth=0):
        """Whether an expression is the storage folder itself."""
        if node is None or depth > 6:
            return False
        if isinstance(node, ast.Call):
            if called(node) in ("Path", "str") and len(node.args) == 1:
                return self.is_root(node.args[0], module, function, depth + 1)
            if called(node) in ("resolve", "absolute") and isinstance(node.func, ast.Attribute):
                return self.is_root(node.func.value, module, function, depth + 1)
            name = module.imports.get(node.func.id, (None, node.func.id))[1] if isinstance(node.func, ast.Name) else called(node)
            if name == "get_storage_dir":
                return True
            target = self.function_named(node.func, module)
            if not target:
                return False
            returns = [n.value for n in ast.walk(target[1]) if isinstance(n, ast.Return)]
            return bool(returns) and all(self.is_root(r, *target, depth + 1) for r in returns)
        if isinstance(node, ast.Attribute) and node.attr == "parent":     # <storage>/characters → <storage>
            return isinstance(node.value, ast.Call) and called(node.value) == "get_user_characters_dir"
        if isinstance(node, ast.Name):
            if function and node.id in parameters(function) and node.id in ("storage", "storage_dir"):
                return True
            values = self.local_values(node.id, function)
            return bool(values) and any(v is not None and self.is_root(v, module, function, depth + 1) for v in values)
        return False

    def storage_entries(self):
        """``(site, names or None)`` per path joined to the storage folder; names are first path components."""
        found = []
        for module in self.modules.values():
            for node in module.nodes:
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                    base, child = node.left, node.right
                elif isinstance(node, ast.Call) and called(node) == "joinpath" and node.args and isinstance(node.func, ast.Attribute):
                    base, child = node.func.value, node.args[0]
                elif isinstance(node, ast.Call) and ast.unparse(node.func) == "os.path.join" and len(node.args) > 1:
                    base, child = node.args[0], node.args[1]
                else:
                    continue
                function = module.function_of(node)
                if self.is_root(base, module, function):
                    names = self.resolve(child, module, function)
                    found.append(((module.label, function.name if function else ""),
                                  names and [(text.split("/")[0], exact or "/" in text) for text, exact in names]))
        return found

    # tables -------------------------------------------------------------------------------------------------------------

    def created_tables(self):
        """``(site, table name or "" when it is no literal)`` per CREATE TABLE in the code, docstrings left out."""
        found = []
        for module in self.modules.values():
            if module.label in OTHER_DATABASE:
                continue
            for node in module.nodes:
                if isinstance(node, ast.JoinedStr):
                    text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and not isinstance(module.parent.get(node), (ast.Expr, ast.JoinedStr)):
                    text = node.value
                else:
                    continue
                for m in re.finditer(r"\bCREATE\s+(?:VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\{\}|\w+)", text, re.I):
                    found.append((module.label, "" if m.group(1) == "{}" else m.group(1)))
        return found


def python_sources(roots):
    """``(label, module name, text)`` of every .py below the roots; follows symlinks (the private packs)."""
    for root, label, package in roots:
        for folder, folders, files in os.walk(root, followlinks=True):
            folders[:] = sorted(f for f in folders if f != "__pycache__")
            for name in sorted(files):
                if name.endswith(".py"):
                    path = Path(folder) / name
                    rel = path.relative_to(root)
                    dotted = ".".join((package, *rel.with_suffix("").parts)).removesuffix(".__init__")
                    yield f"{label}/{rel.as_posix()}", dotted, path.read_text(encoding="utf-8")


def without_side(found, side_of, prefixes=()):
    """The names without a side, and the sites whose name could not be resolved."""
    missing, unresolved = set(), set()
    for site, names in found:
        if names is None:
            unresolved.add(site)
        for text, exact in names or ():
            if side_of(text) is None and (exact or not any(p.startswith(text) for p in prefixes)):
                missing.add(f"{text}{'' if exact else '…'} ({site[0]})")
    return sorted(missing), unresolved


COUNTER_PROOF = '''
from app.core.paths import get_storage_dir as _root
from app.core.db import get_connection

FLAG = "zz_flag"

def read(key):
    return get_connection().execute("SELECT value FROM world_kv WHERE key=?", (key,)).fetchone()

def wrapped(name):
    return read(name)

def use(who, row):
    read(FLAG)
    wrapped(f"zz_who:{who}")
    read(row[0])
    get_connection().execute("DELETE FROM world_kv WHERE key='zz_literal'")
    base = _root()
    return base / "zz_folder" / who, _root() / who
'''


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from app.core import world_partition as wp
        from app.core.db import get_connection, init_schema
        from app.plugins.loader import package_world_tables

        roots = [(REPO / "app", "app", "app"), (REPO / "plugins", "plugins", "plugins")]
        roots += [(pack, f"packs/{pack.name}", f"plugins.{pack.name}") for pack in sorted(PACKS.glob("*"))
                  if pack.is_dir() and not (REPO / "plugins" / pack.name).exists()]
        scan = Scan(python_sources(roots))

        print("The partition says what the plan says")
        tables = ("locations rooms terrain_types terrain_areas height_areas world_props world_lights scenery "
                  "building_styles_world rules prompt_filters llm_template_overrides items activities pose_catalog_world "
                  "clip_transitions_world quest_templates image_metadata").split()
        check("18 build tables, places before their rooms", wp.build_tables(), tables)
        check("1 build key", [k for k, s in {**wp.KV_KEYS, **wp.KV_PREFIXES}.items() if s == wp.BUILD], ["walk.bounds"])
        check("9 build folders", sorted(e for e, s in wp.STORAGE_ENTRIES.items() if s == wp.BUILD),
              sorted("props door_models locations world_gallery items footwear jewellery config.json world_setup.json".split()))
        check("sides named in the plan",
              [wp.side_of_table(t) for t in ("world_heightfield", "world_height_tile_stats", "status_modifiers", "room_furnish",
                                             "transformation_definitions", "transformation_active", "transformation_cooldown")]
              + [wp.side_of_entry(".cache"), wp.side_of_entry("secrets.json")],
              ["derived", "derived", "play", "play", "character", "play", "play", "derived", "play"])
        check("exact key, prefixed key, bare prefix text", [wp.side_of_kv(k) for k in ("walk.bounds", "day_cursor:Demo", "walk")],
              ["build", "play", None])

        print("a) Tables")
        init_schema()
        conn = get_connection()
        created = scan.created_tables()
        check("every CREATE TABLE names its table", [site for site, name in created if not name], [])
        for _site, name in created:
            conn.execute(f"CREATE TABLE IF NOT EXISTS {name} (x)")

        def tables_without_side():
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
            return sorted(r[0] for r in rows if wp.side_of_table(r[0]) is None)

        check("every table of a world has a side", tables_without_side(), [])
        declared = package_world_tables()
        check("the packages' declarations name tables that exist",
              sorted(set(declared) - {name for _site, name in created}), [])
        columns = {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in tables}
        check("every ignored field is a column of its table (prompt_changed lies in meta)",
              sorted(f"{t}.{f}" for t, fields in wp.IGNORED_FIELDS.items() for f in fields - {"prompt_changed"}
                     if f not in columns.get(t, ())), [])
        check("every stamp column of a build table is ignored",
              sorted(f"{t}.{c}" for t in tables for c in columns[t] & {"created_at", "updated_at"}
                     if c not in wp.IGNORED_FIELDS.get(t, ())), [])
        for name, kept in (("t1", 1), ("t2", 0)):
            conn.execute("INSERT INTO quest_templates (id, kept, created_at, updated_at) VALUES (?, ?, '', '')", (name, kept))
        for name, folder in (("a.png", "world_gallery"), ("b.png", "images")):
            conn.execute("INSERT INTO image_metadata (filename, directory, created_at) VALUES (?, ?, '')", (name, folder))
        check("row filters: the kept template, the gallery image",
              {t: [r[0] for r in conn.execute(f"SELECT * FROM {t} WHERE {where}")] for t, where in wp.ROW_FILTERS.items()},
              {"quest_templates": ["t1"], "image_metadata": ["a.png"]})

        print("b) world_kv keys, c) storage folders")
        keys, entries = scan.kv_keys(), scan.storage_entries()
        check("the readers and writers the plan names are followed",
              sorted({"get_world_setting", "set_world_setting", "_kv_get", "_kv_set"} - set(scan.accessors)), [])
        missing, open_keys = without_side(keys, wp.side_of_kv, wp.KV_PREFIXES)
        check(f"every key has a side ({len(keys)} places)", missing, [])
        missing, open_entries = without_side(entries, wp.side_of_entry)
        check(f"every folder has a side ({len(entries)} places)", missing, [])
        check("what cannot be resolved is explained, and nothing else is",
              sorted([("kv", *s) for s in open_keys] + [("entry", *s) for s in open_entries]), sorted(UNRESOLVED))

        print("d) Counter-proofs")
        conn.execute("CREATE TABLE zz_new (x)")
        check("a new table is reported by name", tables_without_side(), ["zz_new"])
        probe = Scan([("probe.py", "probe", COUNTER_PROOF)])
        check("new keys are reported by name, also through a wrapper", without_side(probe.kv_keys(), wp.side_of_kv, wp.KV_PREFIXES),
              (["zz_flag (probe.py)", "zz_literal (probe.py)", "zz_who:… (probe.py)"], {("probe.py", "use")}))
        check("a new folder is reported by name", without_side(probe.storage_entries(), wp.side_of_entry),
              (["zz_folder (probe.py)"], {("probe.py", "use")}))

        print("e) One side each")
        check("no package declares a table of the core", sorted(set(declared) & set(wp.TABLES)), [])
        try:
            wp.assign({wp.BUILD: ("twice",), wp.PLAY: ("twice",)})
            refused = False
        except ValueError:
            refused = True
        check("a name on two sides is refused when the module loads", refused, True)

        print("Manifest key world_tables")
        base = Path(tmp) / "plugins"
        for folder, text in (("one", "{own: play, bad: elsewhere}"), ("two", "{own: build, second: build}"),
                             ("three", "[own]"), ("installed/one", "{hidden: play}"), ("installed/four", "{fourth: derived}")):
            (base / folder).mkdir(parents=True)
            (base / folder / "plugin.yaml").write_text(f"name: x\nrequires: [ghost]\nworld_tables: {text}\n", encoding="utf-8")
        check("first package wins, a bad side and a list are dropped, repo hides installed",
              package_world_tables(base), {"own": "play", "second": "build", "fourth": "derived"})

    print(f"\n{len(FAILS)} failure(s)" if FAILS else "\nAll checks passed.")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
