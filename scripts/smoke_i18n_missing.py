#!/usr/bin/env python3
"""Smoke: every English text that reaches t() has a German entry in shared/languages/de.json.

Usage:  ./.venv/bin/python scripts/smoke_i18n_missing.py        (needs node and the installed workspaces)

The other direction of scripts/smoke_i18n_orphans.py: there a key without a source fails, here a source without a key.
t() falls back to the English text without a word, so nobody sees a forgotten entry until a German page speaks English.

WHAT COUNTS AS A TEXT
---------------------
React (frontend/src, packages, hud/src), read by scripts/i18n_ts_texts.cjs with the TypeScript checker: the argument of
t(...) and of x.t(...). A literal, both sides of a ternary, of || and ??, "a" + "b"; a label table (t(LABELS[k]), the
field of a typed row, a prop another component puts through t()), what a function returns, what a useState setter gets.
LABELS[k] || k: the k is the id an unknown key falls back to, no text.
Python (app, plugins): the first argument of t imported from app.core.i18n (under any name) or i18n.t. Not read: the
English-only admin pages and the config schema, and packages that are symlinks (the private packs).
A text put together inside the call (t(`Hi ${name}`), t(f"..."), t("a" + b)) can never have an entry: it fails too.
Not seen: a text the server hands over (t(data.message)); smoke_i18n_orphans.py describes those sources.

EXPECTED NUMBERS (by hand)
--------------------------
[1] The React sample below holds nine texts: One, Two, Three (ternary), Four five (joined), Six and Seven (table),
    Eight (typed field), Nine (prop), Ten eleven (state setter) - and one built text, in line 13. "raw", the unused
    "Label of nobody" and the fallback id are none.
[2] The Python sample holds four: A, B, C (both sides of an if), D (i18n.t under another name) and one built text. The t()
    of another module and a docstring are none.
[3] Every text of the repository has an entry that is not empty. Floor of the scan, so that a broken reader cannot pass:
    at least 8000 React texts and 150 Python texts (8803 and 176 on 2026-12-25).
[4] The de.json of d2ceaea6e, before the texts were translated, lacks at least 900 of them (the review counted 918
    literal React texts), among them the tab "Observer" and the Python text "Your hands are full".
"""
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BEFORE = "d2ceaea6e"
ENGLISH_ONLY = {"app/routes/admin.py", "app/routes/admin_settings.py", "app/routes/dashboard.py", "app/routes/logs.py",
                "app/core/config_schema.py"}

TSX = """import { useState } from 'react'
declare function useI18n(): { t: (text: string) => string }
interface Row { id: string; label: string; other: string }
const LABELS: Record<string, string> = { a: 'Six', b: 'Seven' }
const ROWS: Row[] = [{ id: 'raw', label: 'Eight', other: 'Label of nobody' }]
function Head({ title }: { title: string }) { const { t } = useI18n(); return <b>{t(title)}</b> }
export function Page({ k, on }: { k: string; on: boolean }) {
  const { t } = useI18n()
  const [error, setError] = useState('')
  const row = ROWS[0]
  return <div onClick={() => setError('Ten eleven')}>
    {t('One')}{t(on ? 'Two' : 'Three')}{t('Four ' + 'five')}{t(LABELS[k] || k)}{t(row.label)}{t(error)}
    {t(`Hello ${k}`)}<Head title="Nine" />
  </div>
}
"""
TSX_TEXTS = {"One", "Two", "Three", "Four five", "Six", "Seven", "Eight", "Nine", "Ten eleven"}

PY = '''"""t("Docstring")"""
from app.core.i18n import t as tr
from app.core import i18n as words
from elsewhere import t
def f(on, name, lang):
    t("Foreign", lang)
    tr("A", lang); tr("B" if on else "C", lang); words.t("D", lang)
    return tr(f"Hello {name}", lang)
'''


def react_texts(*roots):
    run = subprocess.run(["node", str(ROOT / "scripts/i18n_ts_texts.cjs"), *map(str, roots)], cwd=ROOT,
                         capture_output=True, text=True)
    if run.returncode:
        sys.exit("FAIL: scripts/i18n_ts_texts.cjs\n" + run.stderr)
    said = json.loads(run.stdout)
    return said["texts"], said["built"]


def python_texts(source, name):
    tree = ast.parse(source)
    direct, modules = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "app.core.i18n":
            direct |= {a.asname or a.name for a in node.names if a.name == "t"}
        elif isinstance(node, ast.ImportFrom) and node.module == "app.core":
            modules |= {a.asname or a.name for a in node.names if a.name == "i18n"}
    texts, built = {}, []

    def use(value):
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if value.value.strip():
                texts.setdefault(value.value, []).append(f"{name}:{value.lineno}")
        elif isinstance(value, ast.IfExp):
            use(value.body), use(value.orelse)
        elif isinstance(value, ast.BoolOp):
            for one in value.values:
                use(one)
        elif isinstance(value, (ast.JoinedStr, ast.BinOp)):
            built.append(f"{name}:{value.lineno}")

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        to = node.func
        if (isinstance(to, ast.Name) and to.id in direct) or (
                isinstance(to, ast.Attribute) and to.attr == "t" and isinstance(to.value, ast.Name) and to.value.id in modules):
            use(node.args[0])
    return texts, built


failed = 0


def check(name, ok, detail=""):
    global failed
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok else "\n" + detail))
    failed += not ok


with tempfile.TemporaryDirectory(dir=ROOT / "scripts") as tmp:       # inside the repository: react resolves from there
    (Path(tmp) / "Sample.tsx").write_text(TSX)
    texts, built = react_texts(tmp)
check("[1] React sample", set(texts) == TSX_TEXTS, f"{sorted(set(texts) ^ TSX_TEXTS)}")
check("[1] built text in line 13", [one.rsplit(":", 1)[1] for one in built] == ["13"], str(built))
texts, built = python_texts(PY, "sample")
check("[2] Python sample", set(texts) == {"A", "B", "C", "D"} and len(built) == 1, f"{texts} {built}")

react, built = react_texts()
python = {}
for base in ("app", "plugins"):
    for path in sorted((ROOT / base).rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name in ENGLISH_ONLY:
            continue
        texts, more = python_texts(path.read_text(encoding="utf-8"), name)
        built += more
        for text, places in texts.items():
            python.setdefault(text, []).extend(places)
check(f"[3] {len(react)} React and {len(python)} Python texts read", len(react) >= 8000 and len(python) >= 150)
everywhere = {**python, **react}
german = json.loads((ROOT / "shared/languages/de.json").read_text(encoding="utf-8"))["translations"]
missing = sorted(text for text in everywhere if not str(german.get(text) or "").strip())
check("[3] every text has a German entry", not missing,
      "\n".join(f"        {everywhere[text][0]}  {text!r}" for text in missing) + f"\n        {len(missing)} without an entry in shared/languages/de.json")
check("[3] no text is put together inside t()", not built, "\n".join("        " + one for one in built))

old = json.loads(subprocess.run(["git", "show", f"{BEFORE}:shared/languages/de.json"], cwd=ROOT, capture_output=True,
                                text=True, check=True).stdout)["translations"]
gone = {text for text in everywhere if not old.get(text)}
check(f"[4] {BEFORE} lacks {len(gone)}", len(gone) >= 900 and {"Observer", "Your hands are full"} <= gone)

print("FAILED" if failed else "OK")
sys.exit(bool(failed))
