#!/usr/bin/env python3
"""Smoke: no Vite dev server can answer a backend path itself.

Usage:  ./.venv/bin/python scripts/smoke_vite_proxy.py

Pure text work plus a few `node` calls: the FastAPI decorators under `app/`,
`packages/dev-proxy-rule/index.js` and the two per-app bindings (`frontend`,
`hud`) are read,
nothing is started, no world DB is touched, no dev server and no backend are
needed.

WHY THIS CHECK EXISTS

Both `frontend/vite.config.ts` and the browser 3D client's config (that
workspace was deleted in plan E3) used to forward an explicit LIST of backend
prefixes. A prefix missing from that list does not
404 — the dev server answers the API call with its own HTML and a 200,
`res.json()` fails, and the component blows up far from the cause. The
frontend's list had ten entries against the ~38 route prefixes the two pages
call, and two of them (`/activities`, `/scheduler`) had no route behind them
any more; the 3D client's had sixteen, one of them (`/state`) equally dead,
while ~14 prefixes its own code and the shared panels call were missing. The
rule is inverted now and it is ONE rule for every app (`frontend` :5173 and,
since the HUD page moved into its own workspace, `hud` :5184):
`packages/dev-proxy-rule/index.js` names the few paths VITE owns, everything
else goes to the backend. Each app binds it to its own pages in its own
`dev-proxy-rule.js` — which is the module this guard imports, so the guard
checks the very function the dev server uses. A list would rot again, an
inverted rule can only be broken on purpose.

WHAT IS CHECKED, and where every expected value comes from

A) Every route the backend serves is FORWARDED, by EVERY app. Expected value =
   the routes collected from the FastAPI decorators (the collector of
   `scripts/smoke_docs_readme.py` is imported, so both guards see the same
   routes): each `app/routes/*.py`'s `APIRouter(prefix=…)` plus its
   `@router.<verb>("…")`, plus `app/server.py`'s `@app.<verb>("…")` and
   `app.mount("…")`. A `{param}` segment is filled with a sample value.
   Hand-derived exceptions — the paths that are a PAGE in production and a
   Vite HTML entry in dev:

       frontend  /              the backend redirects it to /play; in dev it is
                                the Game-Admin entry (index.html), which is
                                what http://localhost:5173/ has always opened
       frontend  /game-admin    the admin shell; in dev it is index.html
       hud       (none)         its only entry is `hud.html` (`/hud.html` and
                                `/hud` are Vite's); `/` is not a page of this
                                app and goes to the backend like any route

   Both apps forward `/play` to the backend (the native-client hint page).
   hud also forwards `/game-admin` to the backend.

B) The paths VITE must keep, hand-derived from what a dev server serves:
   its own namespaces (`/@…`, `/__…`), the source tree (`/src/…`), the
   dependencies (`/node_modules/…`), the HTML entries and `public/`.

C) The page/API collision, the reason this is not a one-line prefix rule:
   `/play` is the PAGE and `/play/…` is the API. Hand-derived verdicts per app
   in `TABLE_FRONTEND` / `TABLE_HUD` below. For `hud` the
   entries are `/hud.html` → Vite (also `/hud` and `/hud?bridge=gdcef`, the
   shared rule's extension-less form), everything else — `/`, `/index.html`,
   `/play/…`, `/static/hud/hud.html` (the BUILT page) — goes to the backend.

D) Every backend prefix an app's code and the shared player panels CALL is
   forwarded by that app. The prefixes are the string literals starting with
   `/segment` (comment lines skipped) — the same sweep the old `proxied` list
   was kept by hand from. The hud dev server bundles `hud/src` +
   `packages/player-ui/src`. Expected sizes, counted by reading the call-site
   literals of each root:
     hud/src                6  /account /auth /characters /play /tts /world
     packages/player-ui/src 17 /account /auth /characters /chat /diary /events
                               /i18n /instagram /inventory /notifications /play
                               /queue /respond /static /templates /thumbs /world
     union hud app          18 = player-ui's 17 + /tts (hud); the other five of
                               hud/src are among the 17
   `/assets` is no called prefix any more: the clip, audio and texture lists were
   read by the deleted browser scene only. The verdict tables below keep it, it
   is still a backend path.
   Code that adds a call can only grow a set, so the check is a floor (>= 18).

E) No explicit prefix list remains in any config. `server.proxy` must have
   exactly one key, the catch-all `'^/'`. Any second key would be a list
   starting to grow back. Every config must use the SHARED rule — a private
   copy is how the two dev servers drifted apart in the first place.

F) The frontend's `base` must be conditional on the command. `/static/…` is a
   backend path (the HTML entry links the theme CSS and favicon there), so the
   dev server cannot also serve its own files under `/static/game_admin/`.

G) One environment-variable convention for the backend address:
   `frontend/vite.config.ts` and `hud/vite.config.ts` both read `ANIMA_API`.

H) Each app's rule knows exactly the HTML entries its build declares
   (`build.rollupOptions.input`) — an entry added to the build but not to the
   rule would be answered by the backend in dev.

Exit code 0 = every check passed.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FRONTEND = REPO / "frontend"
HUD = REPO / "hud"
SHARED_RULE = REPO / "packages" / "dev-proxy-rule" / "index.js"

sys.path.insert(0, str(REPO / "scripts"))
from smoke_docs_readme import real_routes  # noqa: E402  (same route collector)

# The production PAGE paths that are a Vite HTML entry in dev, per app (A).
PAGES_FRONTEND = {"/": "/index.html", "/game-admin": "/index.html"}
PAGES_HUD = {}

_failures = []
_checks = 0


def check(label, ok, detail=""):
    global _checks
    _checks += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        _failures.append(label)


# ---------------------------------------------------------------------------
# Evaluating the rule itself — node imports the very module Vite imports
# ---------------------------------------------------------------------------

_DRIVER = """
import { readFileSync } from 'node:fs'
const { viteDevTarget } = await import(process.env.RULE_URL)
const urls = JSON.parse(readFileSync(0, 'utf8'))
process.stdout.write(JSON.stringify(urls.map((u) => viteDevTarget(u))))
"""


class App:
    """One dev server: its directory, its rule module and its page paths."""

    def __init__(self, name, directory, pages):
        self.name = name
        self.dir = directory
        self.rule = directory / "dev-proxy-rule.js"
        self.config = directory / "vite.config.ts"
        self.pages = pages

    def targets(self, urls):
        """For each URL: the path Vite serves, or None when it is forwarded."""
        env = dict(os.environ, RULE_URL=self.rule.as_uri())
        p = subprocess.run(["node", "--input-type=module", "-e", _DRIVER],
                           cwd=str(self.dir), env=env, input=json.dumps(urls),
                           capture_output=True, text=True)
        if p.returncode != 0:
            print(p.stderr.strip())
            raise SystemExit(f"node could not evaluate {self.rule.relative_to(REPO)}")
        return json.loads(p.stdout)


APP_FRONTEND = App("frontend", FRONTEND, PAGES_FRONTEND)
APP_HUD = App("hud", HUD, PAGES_HUD)
APPS = [APP_FRONTEND, APP_HUD]


def concrete(route):
    """`/play/item/{item_id}` -> `/play/item/sample` — a real request path."""
    return re.sub(r"\{[^}]*\}", "sample", route)


# ---------------------------------------------------------------------------
# A) every backend route is forwarded
# ---------------------------------------------------------------------------

def check_routes_forwarded():
    routes = sorted(real_routes())
    check(f"routes collected from the decorators ({len(routes)})", len(routes) >= 100)

    for app in APPS:
        wanted = [r for r in routes if r not in app.pages]
        kept = [(r, t) for r, t in zip(wanted, app.targets([concrete(r) for r in wanted]))
                if t is not None]
        check(f"{app.name}: every backend route is forwarded ({len(wanted)} routes)",
              not kept, str(kept[:10]))

        pages = sorted(app.pages)
        got = app.targets(pages)
        bad = [(p, g) for p, g in zip(pages, got) if g != app.pages[p]]
        check(f"{app.name}: the page paths are served as their HTML entry ({len(pages)})",
              not bad, str(bad))


# ---------------------------------------------------------------------------
# B) + C) hand-derived verdict tables
# ---------------------------------------------------------------------------

# None = forwarded to the backend, a string = the path Vite serves.
TABLE_FRONTEND = [
    # B) what Vite owns
    ("/", "/index.html"),
    ("/index.html", "/index.html"),
    ("/play.html", None),
    ("/src/main.tsx", "/src/main.tsx"),
    ("/@vite/client", "/@vite/client"),
    ("/@react-refresh", "/@react-refresh"),
    ("/@fs/repo/packages/player-ui/src/api.ts", "/@fs/repo/packages/player-ui/src/api.ts"),
    ("/@id/vite/preload-helper", "/@id/vite/preload-helper"),
    ("/node_modules/.vite/deps/react.js", "/node_modules/.vite/deps/react.js"),
    ("/__open-in-editor", "/__open-in-editor"),
    ("/silhouette.svg", "/silhouette.svg"),          # frontend/public/
    # C) the page/API collision
    ("/play", None),
    ("/play/", None),
    ("/play?return=%2Fplay", None),
    ("/play/scene", None),
    ("/play/say", None),
    ("/play/locations/7/scene", None),
    ("/game-admin", "/index.html"),
    ("/game-admin/settings", None),
    ("/static/themes/base.css", None),
    ("/static/favicon.svg", None),
    ("/activities", None),
    ("/scheduler", None),
    # the prefixes the old list was missing
    ("/characters/sample", None),
    ("/events/image-stream", None),
    ("/queue/status", None),
    ("/api/sample", None),
    ("/improvements", None),
    ("/intents", None),
    ("/notifications", None),
    ("/npc/sample", None),
    ("/poses", None),
    ("/secrets", None),
    ("/chat/sample", None),
    ("/diary", None),
    ("/instagram", None),
    ("/tts/voices", None),
    ("/assets/sample", None),
    ("/thumbs/sample", None),
]

TABLE_HUD = [
    # B) what Vite owns — the one entry, namespaces, source tree, dependencies
    ("/hud.html", "/hud.html"),
    ("/hud", "/hud.html"),
    ("/hud?bridge=gdcef", "/hud.html?bridge=gdcef"),
    ("/hud.html?bridge=gdcef", "/hud.html?bridge=gdcef"),
    ("/src/hudPage.tsx", "/src/hudPage.tsx"),
    ("/src/hud/hud.css", "/src/hud/hud.css"),
    ("/@vite/client", "/@vite/client"),
    ("/@fs/repo/packages/player-ui/src/api.ts", "/@fs/repo/packages/player-ui/src/api.ts"),
    ("/node_modules/.vite/deps/react.js", "/node_modules/.vite/deps/react.js"),
    ("/__open-in-editor", "/__open-in-editor"),
    # not pages of this app: the backend's
    ("/", None),
    ("/index.html", None),
    ("/models/manifest.json", None),   # hud has no public/ of its own
    ("/static/hud/hud.html", None),    # the BUILT page is the backend's
    ("/play", None),
    ("/play/say", None),
    ("/game-admin", None),
    # prefixes the HUD calls
    ("/auth/status", None),
    ("/account", None),
    ("/characters/sample", None),
    ("/tts/speak", None),
    ("/world/game-time", None),
    # no call of the HUD, still the backend's
    ("/assets/audio", None),
]


def check_tables():
    for app, table in ((APP_FRONTEND, TABLE_FRONTEND), (APP_HUD, TABLE_HUD)):
        got = app.targets([u for u, _ in table])
        bad = [(u, want, g) for (u, want), g in zip(table, got) if g != want]
        check(f"{app.name}: the hand-derived verdict table holds ({len(table)} paths)",
              not bad, str(bad))


# ---------------------------------------------------------------------------
# D) the prefixes the client code really calls
# ---------------------------------------------------------------------------

# A string literal that starts a URL path: `'/play/…'`, "`/characters/${n}`".
_CALL_RE = re.compile(r"""['"`](/[a-z][a-zA-Z0-9_-]*)(?=[/?'"`$])""")
# Hand-derived: no called prefix is Vite's own.
CALL_EXCEPTIONS: set = set()


def called_prefixes(root):
    """Every `/prefix` a string literal under `root` addresses (comments out)."""
    out = set()
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".ts", ".tsx") or not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.lstrip()
            if stripped.startswith(("//", "*", "/*")):
                continue                      # a comment is not a call site
            out |= {m.group(1) for m in _CALL_RE.finditer(line)}
    return out


# Per app: the source roots its dev server bundles (D).
CALL_ROOTS = [
    (APP_HUD, ("hud/src", "packages/player-ui/src")),
]
# Hand-derived floor per app — see D) in the docstring.
CALL_MIN = {"hud": 18}


def check_called_prefixes():
    for app, roots in CALL_ROOTS:
        prefixes = set()
        for root in roots:
            prefixes |= called_prefixes(REPO / root)
        check(f"{app.name}: prefixes extracted from {' + '.join(roots)} ({len(prefixes)})",
              len(prefixes) >= CALL_MIN[app.name], str(sorted(prefixes)))
        wanted = sorted(prefixes - CALL_EXCEPTIONS)
        got = app.targets([p + "/sample" for p in wanted])
        kept = [(p, t) for p, t in zip(wanted, got) if t is not None]
        check(f"{app.name}: every called backend prefix is forwarded ({len(wanted)})",
              not kept, str(kept))


# ---------------------------------------------------------------------------
# E) + F) + G) + H) the configs
# ---------------------------------------------------------------------------

def proxy_keys(src):
    """The keys of the `server.proxy` object literal."""
    i = src.index("proxy: {")
    j = src.index("{", i)
    depth, k = 0, j
    while k < len(src):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                break
        k += 1
    block = src[j + 1:k]
    # Only the keys at depth 0 of the block are proxy contexts.
    keys, depth = [], 0
    for line in block.splitlines():
        if depth == 0:
            m = re.match(r"\s*'([^']+)'\s*:", line)
            if m:
                keys.append(m.group(1))
        depth += line.count("{") - line.count("}")
    return keys


def build_entries(src):
    """The HTML files of `build.rollupOptions.input`."""
    m = re.search(r"input:\s*\{(.*?)\}", src, re.S)
    return sorted(re.findall(r"'([^']+\.html)'", m.group(1))) if m else []


def rule_entries(app):
    """The HTML entries `dev-proxy-rule.js` binds the shared rule to."""
    src = app.rule.read_text(encoding="utf-8")
    m = re.search(r"ENTRIES\s*=\s*\[(.*?)\]", src, re.S)
    return sorted(re.findall(r"'([^']+\.html)'", m.group(1))) if m else []


def check_configs():
    check("the shared rule exists", SHARED_RULE.is_file(), str(SHARED_RULE))

    for app in APPS:
        src = app.config.read_text(encoding="utf-8")
        keys = proxy_keys(src)
        check(f"{app.name}: server.proxy has exactly the catch-all key '^/'",
              keys == ["^/"], str(keys))
        check(f"{app.name}: the config uses its dev-proxy-rule binding",
              "./dev-proxy-rule.js" in src)
        check(f"{app.name}: that binding uses the SHARED rule, not a copy",
              "packages/dev-proxy-rule/index.js" in app.rule.read_text(encoding="utf-8"))
        check(f"{app.name}: reads the backend address from ANIMA_API",
              "process.env.ANIMA_API" in src)

    src = APP_FRONTEND.config.read_text(encoding="utf-8")
    check("frontend: base is decided per command (dev '/' vs the built base)",
          re.search(r"base:\s*command === 'serve'", src) is not None)

    linked = set()
    for page in ("index.html",):
        linked |= set(re.findall(r'(?:href|src)="(/static/[^"]+)"',
                                 (FRONTEND / page).read_text(encoding="utf-8")))
    check(f"frontend: the HTML entries link backend /static files ({len(linked)})",
          len(linked) >= 2, str(sorted(linked)))

    # H) build entries == rule entries, per app
    for app in APPS:
        built = build_entries(app.config.read_text(encoding="utf-8"))
        ruled = rule_entries(app)
        check(f"{app.name}: the rule knows every HTML entry of the build ({len(built)})",
              built and built == ruled, f"build={built} rule={ruled}")
        for html in ruled:
            check(f"{app.name}: `{html}` exists", (app.dir / html).is_file())


def main():
    print("A) every backend route is forwarded")
    check_routes_forwarded()
    print("B/C) the hand-derived verdict tables")
    check_tables()
    print("D) the prefixes the client code calls")
    check_called_prefixes()
    print("E/F/G/H) the configs")
    check_configs()
    print()
    if _failures:
        print(f"FAILED {len(_failures)} of {_checks} checks:")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print(f"OK — {_checks} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
