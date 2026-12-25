#!/usr/bin/env python3
"""Guard: every table, world_kv key and storage folder of a world has a side (app/core/world_partition.py).

Usage:  ./.venv/bin/python scripts/smoke_world_partition.py

No server and no real world is touched; the world is a temp folder. An installed package (plugins/) says in its manifest
which side its tables (world_tables) and world_kv keys (world_kv) are on.

EXPECTED VALUES, by hand from docs/superpowers/plans/2026-12-23-world-variants-stage1.md Task 1 and the rulings on it
(what an admin authors for the world is build: stat_overrides, news.*, ui; image_metadata has no writer, so it is play)

  Build tables (18): locations rooms terrain_types terrain_areas height_areas world_props world_lights scenery
    building_styles_world rules prompt_filters llm_template_overrides items activities pose_catalog_world
    clip_transitions_world stat_overrides quest_templates
  Partly build: quest_templates kept=1
  Build keys (3): walk.bounds news.title news.style
  Build folders (10): props door_models locations world_gallery items footwear jewellery ui config.json world_setup.json
  Derived: world_heightfield world_height_tile_stats, folder .cache
  Play: status_modifiers room_furnish image_metadata, stories storyteller.json; transformation: definitions = character, active and cooldown = play

  Row filter, on 2 templates (kept 1 and 0): 1 of 2 rows.

WHAT IS CHECKED

  a) The names in sqlite_master after init_schema(), plus every table a CREATE TABLE literal in app/ or a package names
     (a package creates its tables only when it is active, so they are stubbed here from the source).
  b) Every world_kv key in the code: the key argument of each execute() that names world_kv, and — where that key is a
     parameter — the argument of every caller, up to a constant or the constant start of an f-string.
  c) Every first path component joined to the storage folder, also inside a function that a caller passes the folder to,
     and every top-level entry of the worlds tracked in git.
  d) Counter-proofs: an added table, key and folder without a side are each reported by name.
  e) Nothing has two sides.
  f) Every key of a character's profile and config has a class (follow, once, local): the fields and feature switches of
     shared/templates/character/*.json, the constant tuples of app/models/character.py that say where a key is stored, and every
     constant key the code reads from or writes into a profile or a config (a variable or parameter named ``profile``, and
     whatever get_character_profile / get_character_config returned). A key that is a variable is not followed. Every folder
     joined to a character's folder has a class, too. By hand from the plan of stage 4, decision 1: age, linked_to, body_slots
     follow; equipped_options, tts_voice, home_location arrive once; journey, known_locations, npc_home stay; model_refs
     follows, outfits arrives once, documents stays. Counter-proof: zz_key and zz_folder are reported by name.

A key or folder the scan cannot resolve, or an f-string key whose constant start does not reach a whole assigned prefix,
must stand in UNRESOLVED with the reason; an entry nobody needs any more fails too.
"""
import ast
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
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
    ("kv", "app/core/build_state.py", "read_settings"):
        "reads every key and asks side_of_kv about each",
    ("kv", "app/core/variant_apply.py", "write_settings"):
        "writes the keys of a build export, which are on the build side",
    ("entry", "app/core/build_export.py", "_store_blobs"):
        "copies the files of the collected state, which come from the build folders only",
    ("entry", "app/core/build_state.py", "read_small_file"):
        "reads a file the scan of the build folders or of a character's folder found",
    ("entry", "app/core/build_state.py", "_scan"):
        "looks into the folder of one record below a build folder, which read_part names",
    ("entry", "app/core/build_state.py", "sidecars"):
        "looks at props/<prop>/ and its sidecar, for the props one record shows",
    ("entry", "app/core/variant_plan.py", "read_world"):
        "reads the files the same scan found, config.json and world_setup.json",
    ("entry", "app/core/variant_sync.py", "_left_behind"):
        "walks the folder of a prop, place or item that goes",
    ("entry", "app/core/variant_sync.py", "read_export"):
        "build_export/blobs; it is this world's own folder where a variant is created from it",
    ("entry", "app/core/variant_sync.py", "_patched_file"):
        "reads config.json or world_setup.json",
    ("entry", "app/core/variant_refresh.py", "_thumbnails"):
        "names the files a sync put into place, touches none",
    ("entry", "app/core/variant_characters.py", "refresh"):
        "names the soul files a sync put into place, touches none",
    ("entry", "app/core/variant_apply.py", "place_files"):
        "renames the files of a sync, each asked is_safe() first",
    ("entry", "app/core/variant_apply.py", "lies"):
        "looks at such a file",
    ("entry", "app/core/variant_apply.py", "move"):
        "moves such a file between its place and .variant",
    ("entry", "app/core/variant_paths.py", "make_way"):
        "makes the folders above such a file",
    ("entry", "app/core/variant_paths.py", "way_is_open"):
        "asks whether the folders above a file are real ones; is_safe() has asked side_of_entry about the path",
    ("entry", "app/core/variant_paths.py", "remove_tree"):
        "removes folders below .variant, which its callers name",
}

#: Variables named ``profile`` that are no character's stored profile: file -> (keys, what they are).
OTHER_PROFILES = {
    "app/models/account.py": ("active_character current_character default_character password_hash system_language theme "
                              "translation_mode user_name", "the account of a user"),
    "app/core/character_ops.py": ("age_resolved character_appearance_resolved face_appearance_resolved gender_resolved",
                                  "texts added to the answer of a route, never stored"),
    "app/core/improvements/types/image_rerender.py": ("backend filename prompt", "a profile IMAGE and how it was made"),
    "app/core/improvements/types/fallback_rerender.py": ("fallback_from source_file", "the same"),
    "app/core/world_dev/characters.py": ("item_id", "the clothing profile of an item"),
    "app/models/world.py": ("outfits", "a profile file from before the database"),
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
        self.locals, self.returns, self.root_parameters = {}, {}, set()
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
            if target[1] not in self.returns:
                self.returns[target[1]] = [n.value for n in ast.walk(target[1]) if isinstance(n, ast.Return)]
            returns = self.returns[target[1]]
            return bool(returns) and all(self.is_root(r, *target, depth + 1) for r in returns)
        if isinstance(node, ast.BoolOp):
            return any(self.is_root(v, module, function, depth + 1) for v in node.values)
        if isinstance(node, ast.IfExp):
            return any(self.is_root(v, module, function, depth + 1) for v in (node.body, node.orelse))
        if isinstance(node, ast.Attribute) and node.attr == "parent":     # <storage>/characters → <storage>
            return isinstance(node.value, ast.Call) and called(node.value) == "get_user_characters_dir"
        if isinstance(node, ast.Name):
            values = self.local_values(node.id, function)
            if values is None:                      # the variable of an enclosing function, or of the module
                if function:
                    return self.is_root(node, module, module.function_of(function), depth + 1)
                return self.is_root(module.constants.get(node.id), module, None, depth + 1)
            if node.id in parameters(function) and (node.id in ("storage", "storage_dir")
                                                    or (function, node.id) in self.root_parameters):
                return True
            return any(v is not None and self.is_root(v, module, function, depth + 1) for v in values)
        return False

    def find_root_parameters(self):
        """Collect the parameters some caller passes the storage folder for, until no pass finds another one."""
        by_name = {}
        for module in self.modules.values():
            for node in module.nodes:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    by_name.setdefault(node.name, []).append(node)
        calls = []
        for module in self.modules.values():
            for node in module.calls:
                target = self.function_named(node.func, module)
                # a method or an unknown object: every function of that name may be meant
                targets = [target[1]] if target else by_name.get(called(node), ())
                if targets:
                    calls.append((module, module.function_of(node), node, targets))
        known = -1
        while known != len(self.root_parameters):
            known = len(self.root_parameters)
            for module, function, node, targets in calls:
                for position, value in [*enumerate(node.args), *((k.arg, k.value) for k in node.keywords)]:
                    if isinstance(value, ast.Constant) or not self.is_root(value, module, function):
                        continue
                    for target in targets:
                        names = parameters(target)
                        if isinstance(node.func, ast.Attribute) and names[:1] in (["self"], ["cls"]):
                            names = names[1:]
                        name = position if isinstance(position, str) else names[position] if position < len(names) else None
                        if name in names:
                            self.root_parameters.add((target, name))

    def storage_entries(self):
        """``(site, names or None)`` per path joined to the storage folder; names are first path components."""
        self.find_root_parameters()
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

    # characters ---------------------------------------------------------------------------------------------------------

    def is_from(self, node, readers, module):
        """Whether an expression is what one of these functions returned, as it is or copied."""
        if isinstance(node, ast.BoolOp):
            return any(self.is_from(v, readers, module) for v in node.values)
        if isinstance(node, ast.IfExp):
            return self.is_from(node.body, readers, module) or self.is_from(node.orelse, readers, module)
        if not isinstance(node, ast.Call):
            return False
        if called(node) == "dict" and node.args:
            return self.is_from(node.args[0], readers, module)
        # a method of an object is another function of that name (tts_service.get_character_config)
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        return called(node) in readers and (owner is None or isinstance(owner, ast.Name) and owner.id in module.imports)

    def document_keys(self, readers, names=()):
        """``(file, key)`` per constant key of a document: of what ``readers`` return, and of any variable named in ``names``."""
        found = set()
        for module in self.modules.values():
            for node in module.nodes:
                if isinstance(node, ast.Subscript):
                    base, key = node.value, node.slice
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args \
                        and node.func.attr in ("get", "pop", "setdefault"):
                    base, key = node.func.value, node.args[0]
                elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                    base, key = node.comparators[0], node.left
                else:
                    continue
                function = module.function_of(node)
                if isinstance(base, ast.Name):
                    values = self.local_values(base.id, function) or ()
                    if base.id not in names and not any(v is not None and self.is_from(v, readers, module) for v in values):
                        continue
                elif not self.is_from(base, readers, module):
                    continue
                found |= {(module.label, text) for text, exact in self.resolve(key, module, function) or () if exact}
        return found

    def character_entries(self):
        """``(file, name)`` per constant path joined to what get_character_dir returned: its first component."""
        found = set()
        for module in self.modules.values():
            for node in module.nodes:
                if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)):
                    continue
                function = module.function_of(node)
                values = (self.local_values(node.left.id, function) or ()) if isinstance(node.left, ast.Name) else (node.left,)
                if any(v is not None and self.is_from(v, ("get_character_dir",), module) for v in values):
                    found |= {(module.label, text.split("/")[0]) for text, exact in self.resolve(node.right, module, function) or ()
                              if exact or "/" in text}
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


def without_side(kind, found, side_of, prefixes=()):
    """The names without a side, and the ``(kind, file, function)`` whose name is not known well enough: unresolvable,
    or listed in UNRESOLVED with a start that reaches no whole prefix."""
    missing, unresolved = set(), set()
    for site, names in found:
        place = (kind, *site)
        if names is None:
            unresolved.add(place)
        for text, exact in names or ():
            if side_of(text) is not None if exact else any(text.startswith(p) for p in prefixes):
                continue
            if not exact and place in UNRESOLVED:
                unresolved.add(place)
            else:
                missing.add(f"{text}{'' if exact else '…'} ({site[0]})")
    return sorted(missing), unresolved


class Warnings(logging.Handler):
    """Collects what a logger says instead of printing it."""

    def __init__(self, name):
        super().__init__(logging.WARNING)
        self.logger, self.messages = logging.getLogger(name), []

    def emit(self, record):
        self.messages.append(record.getMessage())

    def __enter__(self):
        self.logger.addHandler(self)
        self.logger.propagate = False
        return self.messages

    def __exit__(self, *_exc):
        self.logger.removeHandler(self)
        self.logger.propagate = True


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
    wrapped(f"m{who}")
    read(row[0])
    get_connection().execute("DELETE FROM world_kv WHERE key='zz_literal'")
    base = _root()
    passed_on(base)
    Keeper().keep(1, folder=_root())
    return base / "zz_folder" / who, _root() / who

def passed_on(user_dir):
    def inner():
        return user_dir / "zz_closure"
    return hidden(user_dir), hidden("elsewhere")

def hidden(folder):
    return folder / "zz_hidden"

def not_the_root(folder):
    return folder / "zz_unrelated"

class Keeper:
    def keep(self, count, folder=None):
        return (folder or None) / "zz_method"
'''

COUNTER_PROOF_CHARACTER = '''
from app.models.character import get_character_config, get_character_dir, get_character_profile

KEY = "zz_key"

def use(name, service, profile):
    mine = dict(get_character_profile(name) or {})
    mine[KEY] = 1
    config = get_character_config(name)
    service.get_character_config(name).get("zz_other")
    folder = get_character_dir(name)
    return mine.get("age"), profile.get("zz_named"), "zz_conf" in config, folder / "zz_folder" / "a.txt"
'''


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from app.core import world_partition as wp
        from app.core.db import get_connection, init_schema
        from app.plugins.loader import package_world_kv, package_world_tables

        # An installed package (plugins/) declares what is its own; one that is not installed is nobody's business here.
        roots = [(REPO / "app", "app", "app"), (REPO / "plugins", "plugins", "plugins")]
        scan = Scan(python_sources(roots))

        print("The partition says what the plan says")
        tables = ("locations rooms terrain_types terrain_areas height_areas world_props world_lights scenery "
                  "building_styles_world rules prompt_filters llm_template_overrides items activities pose_catalog_world "
                  "clip_transitions_world stat_overrides quest_templates").split()
        check("18 build tables, places before their rooms", wp.build_tables(), tables)
        check("3 build keys", [k for k, s in {**wp.KV_KEYS, **wp.KV_PREFIXES}.items() if s == wp.BUILD],
              ["walk.bounds", "news.title", "news.style"])
        check("10 build folders", sorted(e for e, s in wp.STORAGE_ENTRIES.items() if s == wp.BUILD),
              sorted("props door_models locations world_gallery items footwear jewellery ui config.json world_setup.json".split()))
        check("sides named in the plan",
              [wp.side_of_table(t) for t in ("world_heightfield", "world_height_tile_stats", "status_modifiers", "room_furnish", "image_metadata",
                                             "transformation_definitions", "transformation_active", "transformation_cooldown")]
              + [wp.side_of_entry(e) for e in (".cache", "secrets.json", "stories", "storyteller.json")],
              ["derived", "derived", "play", "play", "play", "character", "play", "play", "derived", "play", "play", "play"])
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
        check("row filter: the kept template only",
              {t: [r[0] for r in conn.execute(f"SELECT * FROM {t} WHERE {where}")] for t, where in wp.ROW_FILTERS.items()},
              {"quest_templates": ["t1"]})

        print("b) world_kv keys, c) storage folders")
        keys, entries = scan.kv_keys(), scan.storage_entries()
        check("the readers and writers the plan names are followed",
              sorted({"get_world_setting", "set_world_setting", "_kv_get", "_kv_set"} - set(scan.accessors)), [])
        missing, open_keys = without_side("kv", keys, wp.side_of_kv, {**package_world_kv(), **wp.KV_PREFIXES})
        check(f"every key has a side ({len(keys)} places)", missing, [])
        missing, open_entries = without_side("entry", entries, wp.side_of_entry)
        check(f"every folder has a side ({len(entries)} places)", missing, [])
        check("what cannot be resolved is explained, and nothing else is", sorted(open_keys | open_entries), sorted(UNRESOLVED))
        tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "worlds"], capture_output=True, text=True, check=True)
        shipped = {path.split("/")[2] for path in tracked.stdout.split("\0") if path.count("/") >= 2}
        check(f"every entry of a tracked world has a side ({len(shipped)} entries)",
              sorted(e for e in shipped if wp.side_of_entry(e) is None), [])

        print("d) Counter-proofs")
        conn.execute("CREATE TABLE zz_new (x)")
        check("a new table is reported by name", tables_without_side(), ["zz_new"])
        probe = Scan([("probe.py", "probe", COUNTER_PROOF)])
        check("new keys are reported by name, also through a wrapper and with a start shorter than a prefix (m… / migration.)",
              without_side("kv", probe.kv_keys(), wp.side_of_kv, wp.KV_PREFIXES),
              (["m… (probe.py)", "zz_flag (probe.py)", "zz_literal (probe.py)", "zz_who:… (probe.py)"], {("kv", "probe.py", "use")}))
        check("new folders are reported by name, also where the storage folder arrives as a parameter",
              without_side("entry", probe.storage_entries(), wp.side_of_entry),
              ([f"zz_{n} (probe.py)" for n in ("closure", "folder", "hidden", "method")], {("entry", "probe.py", "use")}))

        print("e) One side each")
        check("no package declares a table of the core", sorted(set(declared) & set(wp.TABLES)), [])
        try:
            wp.assign({wp.BUILD: ("twice",), wp.PLAY: ("twice",)})
            refused = False
        except ValueError:
            refused = True
        check("a name on two sides is refused when the module loads", refused, True)

        print("f) Characters")
        from app.models import character, character_template
        names = sorted(p.stem for p in (REPO / "shared/templates/character").glob("*.json"))
        templates = {name: character_template.get_template(name) for name in names}
        check("the classes named in the plan",
              [wp.side_of_profile_key(k) for k in ("age", "linked_to", "body_slots", "equipped_options", "journey", "npc_home")]
              + [wp.side_of_config_key(k) for k in ("tts_voice", "home_location", "known_locations")]
              + [wp.side_of_character_entry(k) for k in ("model_refs", "outfits", "documents")],
              ["follow"] * 3 + ["once", "local", "local"] + ["once"] * 2 + ["local", "follow", "once", "local"])
        fields = {(name, f["key"], f.get("store") or "") for name, template in templates.items()
                  for f in character_template.get_all_template_fields(template)}
        check(f"every field of a shipped template is listed ({len(fields)} fields)",
              sorted({key for _name, key, store in fields if store != "status_effects"
                      and key not in (wp.CHARACTER_CONFIG if store == "config" else wp.CHARACTER_PROFILE)
                      and not key.startswith("memory_")}), [])
        check("every feature switch of a template arrives once",
              sorted({key for template in templates.values() for key in template.get("features") or {}
                      if wp.side_of_config_key(key, template) != wp.ONCE}), [])
        state = [*character._STATE_COLS, *(c[0] for c in character._STATE_TYPED_COLS), *character._STATE_META_KEYS]
        check("what character.py stores as state stays", sorted({k for k in state if wp.side_of_profile_key(k) != wp.LOCAL}), [])
        check("what character.py stores in the config is listed there",
              sorted(k for k in (*character._CONFIG_KEYS_IN_PROFILE, *character._get_character_defaults()) if k not in wp.CHARACTER_CONFIG), [])

        def without_class(found, side_of, exempt=()):
            exempt = dict(exempt)
            return sorted(f"{key} ({label})" for label, key in found if key not in exempt.get(label, ("",))[0].split()
                          and all(side_of(key, template) is None for template in templates.values()))

        in_profiles = scan.document_keys(("get_character_profile", "_load_character_profile"), ("profile",))
        in_configs = scan.document_keys(("get_character_config",))
        folders = scan.character_entries()
        check(f"every key of a profile in the code has a class ({len({k for _, k in in_profiles})} keys)",
              without_class(in_profiles, wp.side_of_profile_key, OTHER_PROFILES), [])
        check("what is explained as another profile is still there",
              sorted(f"{key} ({label})" for label, (keys, _why) in OTHER_PROFILES.items() for key in keys.split()
                     if (label, key) not in in_profiles), [])
        check(f"every key of a config in the code has a class ({len({k for _, k in in_configs})} keys)",
              without_class(in_configs, wp.side_of_config_key), [])
        check(f"every folder of a character has a class ({len({f for _, f in folders})} folders)",
              sorted(f"{name} ({label})" for label, name in folders if wp.side_of_character_entry(name) is None), [])
        groups = {folder for allowed in wp.CHARACTER_FILE_GROUPS.values() for folder in allowed}
        check("the groups name the folders that leave, but for the soul", sorted(groups),
              sorted(f for f, side in wp.CHARACTER_FILES.items() if side != wp.LOCAL and f != "soul"))
        probe = Scan([("probe.py", "probe", COUNTER_PROOF_CHARACTER)])
        check("a new key and a new folder are reported by name",
              (without_class(probe.document_keys(("get_character_profile",), ("profile",)), wp.side_of_profile_key),
               without_class(probe.document_keys(("get_character_config",)), wp.side_of_config_key), sorted(probe.character_entries())),
              (["zz_key (probe.py)", "zz_named (probe.py)"], ["zz_conf (probe.py)"], [("probe.py", "zz_folder")]))

        print("Manifest key world_kv")
        base = Path(tmp) / "plugins-kv"
        (base / "one").mkdir(parents=True)
        (base / "one" / "plugin.yaml").write_text('name: x\nworld_kv: {"own.key:": play, "own.": derived}\n', encoding="utf-8")
        check("a package names its key prefixes", package_world_kv(base), {"own.key:": "play", "own.": "derived"})
        from app.plugins import loader
        with mock.patch.object(loader, "package_world_kv", lambda: package_world_kv(base)):
            check("the longest prefix decides, a core prefix stays the core's",
                  [wp.side_of_kv(k) for k in ("own.key:Demo", "own.else", "migration.x", "foreign.key")],
                  ["play", "derived", "play", None])

        print("Manifest key world_tables")
        base = Path(tmp) / "plugins"
        for folder, text in (("one", "{own: play, bad: elsewhere}"), ("two", "{own: build, second: build}"),
                             ("three", "[own]"), ("installed/one", "{hidden: play}"), ("installed/four", "{fourth: derived}")):
            (base / folder).mkdir(parents=True)
            (base / folder / "plugin.yaml").write_text(f"name: x\nrequires: [ghost]\nworld_tables: {text}\n", encoding="utf-8")
        with Warnings("plugin_loader") as warnings:
            read = package_world_tables(base)
        check("first package wins, a bad side and a list are dropped, repo hides installed",
              read, {"own": "play", "second": "build", "fourth": "derived"})
        check("each of the three mistakes is warned about", warnings,
              ["Package one: world_tables.bad: 'elsewhere' is none of build, character, play, derived",
               "Package three: world_tables must be a mapping",
               "Package two: world_tables.own is declared by another package already"])

    print(f"\n{len(FAILS)} failure(s)" if FAILS else "\nAll checks passed.")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
