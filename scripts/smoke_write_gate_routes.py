#!/usr/bin/env python3
"""Smoke: no gated request holds the write gate while it renders, asks an LLM, runs Blender or loads from another server.

Usage: PYTHONPATH=<repo> ./.venv/bin/python scripts/smoke_write_gate_routes.py      (no server)

A sync waits at most 15 s for the requests inside the gate; a render takes minutes. So a route below GATED_PREFIXES that
waits for such work must be listed in write_gate_middleware.SLOW_ROUTES (it then holds nothing and its writes go through
writing()) or NO_BUILD_ROUTES (it writes no build data).

A) From every gated route of app.server the static call graph is followed: imports, calls, functions handed to
   asyncio.to_thread and the like. Work that is only started (Thread(target=…), submit(…), create_task(…), background=True)
   is not waited for and not followed. Each route that reaches a call of SLOW must be listed.
B) Each listed route exists in the app and is gated by its prefix; none is listed twice.
   UPLOAD_ROUTES are exactly the gated routes outside both lists that take a file (an UploadFile or request.form()), and
   none is open to a player: whoever may call them can keep a sync out with a slow upload.
D) No function of app/ reaches a call of SLOW from inside writing() / writing_async(), or while it is decorated with it.
C) The finder itself, on a made-up module: it reports a direct call, one through a helper and one through to_thread, and
   not one in a started thread.
"""
import ast
import os
import sys
import tempfile
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
_TMP = tempfile.TemporaryDirectory(prefix="av-write-gate-routes-", ignore_cleanup_errors=True)
os.environ["STORAGE_DIR"] = str(Path(_TMP.name) / "world")
os.environ["INSTANCE_DIR"] = str(Path(_TMP.name) / "instance")

#: Calls that take longer than a sync may wait, by the name they are called with.
SLOW = {"llm_call", "llm_json", "run_on_backend_channel", "run_routed", "generate_mesh", "generate_mesh_variant",
        "fetch_mesh_job", "generate_video", "generate_image", "urlopen", "run_chat_turn", "list_models",
        "client"}      # CatalogRepo.client(): the marketplace
#: … and by module or object and name.
SLOW_ATTRS = {("runner", "run"), ("httpx", "Client"), ("httpx", "AsyncClient"), ("requests", "Session"), *((lib, verb) for lib in ("httpx", "requests", "client")
                                   for verb in ("get", "post", "put", "patch", "delete", "request", "stream", "send"))}
#: Not followed.
QUICK = {
    ("app.core.pose_catalog", "resolve_to_catalog"),      # embeds one sentence
    ("app.core.decision", "decide"),                      # answers within its limit of seconds or not at all
    ("app.core.garment_footwear", "body_fit"),            # fits only with build=True, which the figure's Build asks for
    ("app.core.garments", "body_fit"),                    # the same
}
#: Hands work to somebody else and does not wait for it.
STARTS = {"Thread", "submit", "create_task", "ensure_future", "add_task", "Timer", "run_coroutine_threadsafe", "start_new_thread"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
FAILED = []


def check(what: str, ok: bool, said: object = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f" — {said}"))
    if not ok:
        FAILED.append(what)


class Module:
    """The functions of one file and what its names stand for."""

    def __init__(self, name: str, source: str, is_package: bool = False):
        self.name, self.package = name, name if is_package else name.rpartition(".")[0]
        tree = ast.parse(source)
        self.functions, self.names = {}, {}
        for node in tree.body:
            if isinstance(node, FUNCTIONS):
                self.functions[node.name] = node
            elif isinstance(node, ast.ClassDef):
                for inner in node.body:
                    if isinstance(inner, FUNCTIONS):
                        self.functions.setdefault(inner.name, inner)
        self.names = self.imports(tree.body)

    def imports(self, body) -> dict:
        """name -> (module, function) or (module, None), of the import statements in body, nested functions included."""
        found = {}
        for top in body:
            if isinstance(top, FUNCTIONS + (ast.ClassDef,)):
                continue
            for node in ast.walk(top):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        found[alias.asname or alias.name] = (alias.name, None)
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if node.level:
                        base = self.package.split(".")
                        module = ".".join(base[:len(base) - node.level + 1] + ([module] if module else []))
                    for alias in node.names:
                        found[alias.asname or alias.name] = (module, alias.name)
        return found


class Graph:
    def __init__(self, load=None):
        self.load_source, self.modules, self.facts = load or self.from_disk, {}, {}

    @staticmethod
    def from_disk(name: str):
        path = REPO / Path(*name.split("."))
        for file, package in ((path.with_suffix(".py"), False), (path / "__init__.py", True)):
            if file.is_file():
                return file.read_text(encoding="utf-8"), package
        return None

    def module(self, name: str):
        if name not in self.modules:
            source = self.load_source(name) if name.split(".")[0] in ("app", "plugins") else None
            self.modules[name] = Module(name, *source) if source else None
        return self.modules[name]

    @staticmethod
    def target(module: Module, names: dict, node: ast.AST):
        """(module, function) a Name or module.function stands for, or None."""
        if isinstance(node, ast.Name):
            if node.id in names:
                return names[node.id] if names[node.id][1] else None
            return (module.name, node.id) if node.id in module.functions else None
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in ("self", "cls"):
                return (module.name, node.attr) if node.attr in module.functions else None
            if node.value.id in names:
                target, function = names[node.value.id]
                return (f"{target}.{function}" if function else target), node.attr
        return None

    def calls(self, key: tuple):
        """(the first slow call of the function or "", the functions it calls or hands on)."""
        if key not in self.facts:
            self.facts[key] = self.read(*key)
        return self.facts[key]

    def read(self, module_name: str, function: str):
        module = self.module(module_name)
        if module is None:
            return "", []
        top = module.functions.get(function)
        if top is None:
            passed_on = module.names.get(function)      # imported there under this name
            return "", [passed_on] if passed_on and passed_on[1] else []
        slow, targets = [], []
        entered = {top.name}

        def body(node, names, inner):
            names = {**names, **module.imports(node.body)}
            inner = {**inner, **{n.name: n for n in ast.walk(node) if isinstance(n, FUNCTIONS) and n is not node}}

            def visit(current):
                if isinstance(current, FUNCTIONS):
                    return
                if isinstance(current, ast.Call):
                    name = current.func.attr if isinstance(current.func, ast.Attribute) else getattr(current.func, "id", "")
                    owner = getattr(getattr(current.func, "value", None), "id", "")
                    if name in STARTS or any(k.arg == "background" and getattr(k.value, "value", None) is True
                                             for k in current.keywords):
                        return
                    if name in SLOW or (owner, name) in SLOW_ATTRS:
                        slow.append(f"{module.name}:{current.lineno} {name}()")
                    for part in [current.func, *current.args, *(k.value for k in current.keywords)]:
                        if isinstance(part, ast.Name) and part.id in inner:
                            if part.id not in entered:
                                entered.add(part.id)
                                body(inner[part.id], names, inner)
                        elif (target := self.target(module, names, part)) is not None:
                            targets.append(target)
                for child in ast.iter_child_nodes(current):
                    visit(child)
            for statement in node.body:
                visit(statement)
        body(top, module.names, {})
        return (slow[0] if slow else ""), list(dict.fromkeys(targets))

    def slow_path(self, module: str, function: str) -> list:
        """The shortest way from this function to a slow call, [] when there is none."""
        came_from, queue = {(module, function): None}, deque([(module, function)])
        while queue:
            key = queue.popleft()
            slow, targets = self.calls(key)
            if slow:
                way = [slow]
                while key is not None:
                    way.insert(0, f"{key[0]}.{key[1]}")
                    key = came_from[key]
                return way
            for target in targets:
                if target not in came_from and target not in QUICK:
                    came_from[target] = key
                    queue.append(target)
        return []


def gated_routes(app):
    """(method, path template, module, function) of every gated route of the app."""
    from app.core.write_gate_middleware import GATED_PREFIXES
    def walk(routes):
        for route in routes:
            if hasattr(route, "original_router"):       # an included router
                yield from walk(route.original_router.routes)
            elif hasattr(route, "endpoint"):
                yield route
    for route in walk(app.routes):
        for method in sorted(getattr(route, "methods", None) or ()):
            path = route.path
            if method in ("POST", "PUT", "PATCH", "DELETE") and any(
                    path == p or path.startswith(p + "/") for p in GATED_PREFIXES):
                yield method, path, route.endpoint.__module__, route.endpoint.__name__


#: Functions decorated with these run inside the gate.
GATES = {"writing", "writing_async", "_author_write"}


def called(node: ast.AST) -> str:
    node = node.func if isinstance(node, ast.Call) else node
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def inside_the_gate(graph: Graph, name: str) -> list:
    """The ways from inside the gate to a slow call, for the functions of one module."""
    module, ways = graph.module(name), []
    for function, node in list(module.functions.items()):
        if GATES & {called(d) for d in node.decorator_list}:
            ways.append(graph.slow_path(name, function))
            continue
        for block in ast.walk(node):
            if isinstance(block, (ast.With, ast.AsyncWith)) and GATES & {called(i.context_expr) for i in block.items}:
                # The block as a function of its own, with the names its function sees.
                made = f"{function} (line {block.lineno})"
                imports = [n for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom))]
                nested = [n for n in ast.walk(node) if isinstance(n, FUNCTIONS) and n is not node]
                module.functions[made] = ast.FunctionDef(
                    name=made, args=node.args, body=[*imports, *nested, *block.body], decorator_list=[])
                ways.append(graph.slow_path(name, made))
                del module.functions[made]
    return [" -> ".join(way) for way in ways if way]


def section_inside(graph: Graph) -> None:
    print("D) inside the gate")
    seen, ways = 0, []
    for path in sorted((REPO / "app").rglob("*.py")):
        if "write_gate" in path.stem or not ("write_gate" in (text := path.read_text(encoding="utf-8")) or "_author_write" in text):
            continue
        name = ".".join(path.relative_to(REPO).with_suffix("").parts)
        seen += 1
        ways += inside_the_gate(graph, name)
    check("the modules were found", seen > 20, seen)
    check("nothing slow is reached", not ways, "\n       " + "\n       ".join(ways))
    source = '''
from app.core import write_gate
from app import other
@write_gate.writing()
def decorated(): other.helper()
def block():
    with write_gate.writing(), other.lock():
        other.helper()
def before():
    other.helper()
    with write_gate.writing():
        other.quick()
'''
    made_up = Graph(lambda name: {"app.made_up": (source, False), "app": ("", True), "app.other": (
        "def helper(): return runner.run('lod')\ndef quick(): return 1\n", False)}.get(name))
    found = [way.split(" -> ")[0] for way in inside_the_gate(made_up, "app.made_up")]
    check("the finder sees a decorated function and a block, not what comes before the block",
          found == ["app.made_up.decorated", "app.made_up.block (line 7)"], found)


def section_finder() -> None:
    print("C) the finder")
    source = '''
import asyncio, threading
from app.other import helper, far as away
from app import other
def direct(): llm_call("x")
def through(): helper()
def renamed(): away()
def attribute(): other.helper()
async def threaded(): await asyncio.to_thread(helper, 1)
async def by_lambda(): await asyncio.to_thread(lambda: helper(1))
def nested():
    def work(): helper()
    return work()
def started():
    def work(): helper()
    threading.Thread(target=work).start()
async def tasked(): asyncio.create_task(helper())
def later(): other.helper(background=True)
def quick(): other.quick()
'''
    other = "def helper():\n    return deeper()\ndef deeper():\n    return runner.run('lod')\ndef far(): return deeper()\ndef quick(): return 1\n"
    graph = Graph(lambda name: {"app.made_up": (source, False), "app.other": (other, False), "app": ("", True)}.get(name))
    found = {f for f in graph.module("app.made_up").functions if graph.slow_path("app.made_up", f)}
    wanted = {"direct", "through", "renamed", "attribute", "threaded", "by_lambda", "nested"}
    check("what is waited for is found, what is started is not", found == wanted, found ^ wanted)


def main() -> int:
    from app.core import write_gate_middleware as gate
    from app.server import app
    listed = {**getattr(gate, "SLOW_ROUTES", {}), **getattr(gate, "NO_BUILD_ROUTES", {})}
    routes = list(gated_routes(app))
    print(f"A) {len(routes)} gated routes")
    check("the routes were found", len(routes) > 200, len(routes))
    graph = Graph()
    unlisted = []
    for method, path, module, function in routes:
        way = graph.slow_path(module, function)
        if way and (method, path) not in listed:
            unlisted.append(f"{method} {path}\n         " + " -> ".join(way))
    check("each route that waits for slow work is listed", not unlisted, f"{len(unlisted)}\n       " + "\n       ".join(unlisted))
    print("B) the lists")
    known = {(method, path) for method, path, _, _ in routes}
    check("each listed route exists", not set(listed) - known, set(listed) - known)
    both = set(getattr(gate, "SLOW_ROUTES", {})) & set(getattr(gate, "NO_BUILD_ROUTES", {}))
    check("none is in both lists", not both, both)
    import inspect
    from app.core.auth_dependency import is_admin_only_path
    takes_file = {(method, path) for method, path, module, function in routes if (method, path) not in listed
                  and any(mark in inspect.getsource(getattr(sys.modules[module], function)) for mark in ("UploadFile", ".form()"))}
    uploads = set(getattr(gate, "UPLOAD_ROUTES", ()))
    check("UPLOAD_ROUTES are the routes that take a file", takes_file == uploads, takes_file ^ uploads)
    check("none of them is open to a player", all(is_admin_only_path(path, method) for method, path in uploads),
          [path for method, path in uploads if not is_admin_only_path(path, method)])
    # The graph does not see it (the manager is found at run time): a discard that takes a sync back needs the gate alone.
    check("the discard of a World Dev run is not inside", gate.is_slow("POST", "/world-dev/free/wdr_1/discard"))
    section_inside(graph)
    section_finder()
    print(f"\n{'FAILED: ' + str(len(FAILED)) if FAILED else 'all checks passed'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)      # app.server leaves threads of native libraries behind
