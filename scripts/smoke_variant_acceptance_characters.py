#!/usr/bin/env python3
"""Smoke: acceptance 7 of the world variants, over the routes of the server: nobody comes without a release, nobody without an accepted age ever takes part.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_acceptance_characters.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4 and its acceptance 7. The whole server without its background services, behind its real
gate; base and variant are two worlds in temp folders. The base:
  demo-one 30 with 2 secrets and a coat; demo-twin, another body of it; "Demo O'Zoë Two" 40, called ODD here; demo-late 40; demo-far 20
  demo-young 17, demo-none without an age, demo-range "16-17", demo-broken whose profile is no JSON
  rule r7 names demo-one, the text of place P names demo-far
Expected:
a) NOBODY COMES. Two syncs, one of them the automatic one: no row of a character. The list names all nine: one, late, far and ODD can be released, the twin
   cannot before its leader, the other four are refused with "under 18", "no age", "age is not a plain number", "profile not readable". Four decisions wait.
b) WHO MAY. Every route: 401 without a login, 403 for a player, 404 for a name nobody knows, 422 in a world that is no variant.
c) REFUSED. The route says 422 for each of the four, in German too and never with an English reason in it; the function called directly refuses as well; a row
   "released" written past both brings nobody. demo-late, released at 40 and 17 in the base before the sync: does not come, and the sync says so.
d) RELEASED. demo-one and ODD: only their own names in the URL, encoded. After the sync both are active, the twin is not here and can be released now. Rule and coat
   are here. What somebody came without (written by hand here, smoke_variant_characters.py makes it happen) has its name, until "seen". No secret came.
e) 20 -> 16. demo-far comes and is active; the base says 16: retired, no takeover (409), in the list with "under 18", one call to the page counts it nowhere twice.
f) TAKE BACK, EXCLUDE, INCLUDE, RELEASE, DELETED THERE, OWN. Each counts at once: retired, retired, retired, active, retired with "gone", active and not
   the base's any more. "own" without an age, with 17, "16-17" or 20.5 is a 422 with a sentence, in German too, and nothing changes; demo-far, refused at 16 and then deleted there, goes on with 21. A chat of demo-one is there all the time. "own" while the base has it: 422. In an open World Dev run a release counts and the sync is 409.
g) MENTIONS. Before demo-far is released the text of P is listed; not while it is active, and again when it is retired. Left alone over the route: gone.
i) ITS OWN. demo-late is released, and an admin makes a demo-late of this world before a sync: nobody comes, and the list never says of the one here that it came
   or that the base deleted it: not released, taken back, excluded, nor after the base deleted its one. "own" is a 422, and it stays active.
h) NO OTHER WAY. No module of World Dev names a decision about a character: release, withdraw, exclude, include, continue_as_own; in the whole program nothing but the route calls release().
At no time is anybody active whose age is refused, and nothing starts a job.
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_gate as gate  # noqa: E402
import smoke_variant_sync as worlds  # noqa: E402

check, FAILURES = worlds.check, worlds.FAILURES
ONE, TWIN, ODD, LATE, FAR = "demo-one", "demo-twin", "Demo O'Zoë Two", "demo-late", "demo-far"
#: What an admin decides about a character (variant_release).
DECISIONS = ("release", "withdraw", "exclude", "include", "continue_as_own")
REFUSED = {"demo-young": "under 18", "demo-none": "no age", "demo-range": "age is not a plain number", "demo-broken": "profile not readable"}
STEPS = ("release", "withdraw", "exclude", "include", "own", "seen")
URL = "/admin/variant"


# --- the base, every role a process of its own -------------------------------------------------------------------------

def people(root):
    from app.core.db import get_connection, transaction
    from app.models import inventory, rules, world
    worlds.make_base(root)
    for name, age in ((ONE, 30), (ODD, 40), (LATE, 40), (FAR, 20), ("demo-young", 17), ("demo-none", None), ("demo-range", "16-17"), ("demo-broken", 30)):
        assert gate.make(name, age, "human-default")
    assert gate.make(TWIN, None, "human-default", linked_to=ONE)
    gate.underneath("demo-broken", "{broken")
    inventory.add_item("The coat", item_id="coat")
    assert inventory.add_to_inventory(ONE, "coat")
    columns = {row[1]: row[2] for row in get_connection().execute("PRAGMA table_info(secrets)") if row[3] or row[1] in ("character_name", "id", "content")}
    with transaction() as conn:
        for i in range(2):
            values = {name: (ONE if name == "character_name" else i + 1 if "INT" in kind.upper() else f"quiet {i}") for name, kind in columns.items()}
            conn.execute(f"INSERT INTO secrets ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
    rules.add_rule({"id": "r7", "type": "custom", "text": "be quiet", "category": "world", "character": ONE})
    assert worlds.save({**world.get_location_by_id("P"), "description": f"{FAR} was born here."})
    return worlds.write_export(root)


def aged(root, name, age):
    from app.models import character
    assert character.save_character_profile(name, {**character.get_character_profile(name), "age": int(age)})
    return worlds.write_export(root)


def leaves(root, name):
    from app.models import character
    assert character.delete_character(name)
    return worlds.write_export(root)


def ordinary(root):
    http = gate.client()["admin"][0]
    return [http.get(f"{URL}/characters").status_code] + [http.post(f"{URL}/characters/{ONE}/{step}").status_code for step in STEPS]


# --- the variant -------------------------------------------------------------------------------------------------------

def variant(root, base):
    from app.core import variant_release, variant_sync
    from app.core.db import get_connection, transaction
    from app.models import inventory, rules
    base, calls = Path(base), worlds.no_jobs()
    http = gate.client()
    (admin, _), (player, _) = http["admin"], http["player"]

    def post(name, step, lang="en", who=admin, **body):
        answer = who.post(f"{URL}/characters/{quote(name, safe='')}/{step}", params={"lang": lang}, json=body)
        safe()
        return answer.status_code, answer.json().get("detail", "")

    def listed(lang="en"):
        answer = admin.get(f"{URL}/characters", params={"lang": lang})
        assert answer.status_code == 200, answer.text
        return {one["name"]: one for one in answer.json()["characters"]}

    def state():
        return admin.get(URL).json()

    def sync(**decisions):
        answer = admin.post(f"{URL}/sync", json=decisions)
        safe()
        return answer.status_code, answer.json()

    def safe():
        if gate.active_refused():
            check("nobody without an accepted age is active", gate.active_refused(), [])

    def names():
        return [name for name, in get_connection().execute("SELECT name FROM characters ORDER BY name").fetchall()]

    def mentions():
        look = admin.post(f"{URL}/preview", json={}).json()
        return admin.get(f"{URL}/rows", params={"token": look["token"], "change": "mention"}).json()["rows"]

    print("a) nobody comes")
    check("a) a sync", sync()[0], 200)
    worlds.run(base, "aged", LATE, "41", script=__file__)
    check("a) the automatic one", (variant_sync.tick() is not None, state()["number"] == state()["base_number"], names()), (True, True, []))
    now = listed()
    check("a) all of them", {name: (one["state"], one["can_release"], one["refusal"]) for name, one in now.items()},
          {**{name: ("waiting", True, "") for name in (ONE, ODD, LATE, FAR)}, TWIN: ("waiting", False, ""), **{name: ("waiting", False, reason) for name, reason in REFUSED.items()}})
    check("a) the twin waits for its leader", (now[TWIN]["linked_to"], now[TWIN]["why_not"]), (ONE, f"{TWIN} is another body of {ONE}. Release {ONE} first."))
    check("a) its secrets", (now[ONE]["secrets"], now[ODD]["secrets"]), (2, 0))
    check("a) four to decide about", (state()["to_decide"], state()["arrived"], state()["blocked"], state()["missing"]), (4, [], [], {}))

    print("b) who may")
    from fastapi.testclient import TestClient
    nobody = TestClient(admin.app, raise_server_exceptions=False)
    check("b) without a login", {nobody.get(f"{URL}/characters").status_code, *(post(ONE, step, who=nobody)[0] for step in STEPS)}, {401})
    check("b) a player", {player.get(f"{URL}/characters").status_code, *(post(ONE, step, who=player)[0] for step in STEPS)}, {403})
    check("b) nobody of that name", {post("demo-nobody", step, "de") for step in STEPS}, {(404, "Es gibt keinen Charakter namens demo-nobody, weder in dieser Welt noch in der Basis.")})
    check("b) nothing was decided", get_connection().execute("SELECT COUNT(*) FROM variant_characters").fetchone()[0], 0)

    print("c) refused")
    check("c) with the reason", {name: post(name, "release") for name in REFUSED}, {name: (422, f"{name} cannot be released: {reason}.") for name, reason in REFUSED.items()})
    german = {"demo-young": "unter 18", "demo-none": "kein Alter", "demo-range": "Alter ist keine reine Zahl", "demo-broken": "Profil nicht lesbar"}
    check("c) in German", {name: post(name, "release", "de")[1] for name in REFUSED}, {name: f"{name} kann nicht freigegeben werden: {reason}." for name, reason in german.items()})
    check("c) a direct call", [refusal(variant_release.release, name) for name in REFUSED], ["NotReleasable"] * 4)
    with transaction() as conn:
        for name in REFUSED:
            conn.execute("INSERT INTO variant_characters (name, state, decided_at) VALUES (?, 'released', '')", (name,))
    check("c) a row past both", (sync()[0], names()), (200, []))
    with transaction() as conn:
        conn.execute("DELETE FROM variant_characters")
    check("c) demo-late at 41", post(LATE, "release")[0], 200)
    worlds.run(base, "aged", LATE, "17", script=__file__)
    status, said = sync()
    check("c) and 17 before it came", (status, said["arrived"], names(), listed()[LATE]["blocked"]), (200, [], [], "under 18"))
    check("c) the page says why", (listed()[LATE]["state"], listed()[LATE]["can_release"]), ("released", False))
    post(LATE, "withdraw")

    print("g) mentions, before")
    check("g) the text of P", [(row["id"], row["names"]) for row in mentions()], [("P", [FAR])])

    print("d) released")
    check("d) both", [post(name, "release") for name in (ONE, ODD)], [(200, "")] * 2)
    check("d) not here before a sync", (names(), listed()[ONE]["state"], listed()[TWIN]["can_release"]), ([], "released", True))
    status, said = sync()
    check("d) they came", (status, said["arrived"], names(), gate.status(ONE), gate.status(ODD)), (200, sorted((ODD, ONE)), sorted((ODD, ONE)), "", ""))
    check("d) rule and coat with them", (any(rule.get("id") == "r7" for rule in rules.load_rules()), inventory.get_item("coat") is not None), (True, True))
    check("d) no secret", get_connection().execute("SELECT COUNT(*) FROM secrets").fetchone()[0], 0)
    with transaction() as conn:
        conn.execute("UPDATE variant_characters SET missing=? WHERE name=?", (json.dumps([{"what": "item", "id": "coat"}]), ODD))
    check("d) came without", (listed()[ODD]["missing"], state()["missing"]), ([{"what": "item", "id": "coat", "name": "The coat"}], {ODD: [{"what": "item", "id": "coat", "name": "The coat"}]}))
    before = state()["to_decide"]
    check("d) seen", (post(ODD, "seen")[0], listed()[ODD]["missing"], before - state()["to_decide"]), (200, [], 1))
    check("d) nothing waits for demo-one any more", all(ONE not in row["characters"] for row in held(admin)), True)

    print("e) 20, and then 16")
    post(FAR, "release"), sync()
    check("e) here", (gate.status(FAR), mentions()), ("", []))
    worlds.run(base, "aged", FAR, "16", script=__file__)
    status, said = sync()
    check("e) the sync says it", (status, said["blocked"]), (200, [{"name": FAR, "reason": "under 18"}]))
    check("e) retired", (gate.status(FAR), listed()[FAR]["blocked"], state()["blocked"], state()["retired"]), ("retired", "under 18", [{"name": FAR, "reason": "under 18"}], []))
    check("e) released already, so nothing happens", post(FAR, "release")[0], 200)
    check("e) still retired", gate.status(FAR), "retired")
    check("g) its name is that of nobody here again", [(row["id"], row["names"]) for row in mentions()], [("P", [FAR])])
    row = mentions()[0]
    left = admin.post(f"{URL}/hints/dismiss", json={key: row[key] for key in ("kind", "id", "what", "mark")})
    check("g) left as it is", (left.status_code, mentions()), (200, []))

    print("f) taken back and the rest")
    with transaction() as conn:
        conn.execute("INSERT INTO chat_messages (character_name, partner, ts, role, content) VALUES (?, 'demo', '2026-01-01T00:00:00+00:00', 'user', 'hello')", (ONE,))

    def chats():
        return get_connection().execute("SELECT COUNT(*) FROM chat_messages WHERE character_name=?", (ONE,)).fetchone()[0]
    for step, status, reason in (("withdraw", "retired", "its release was taken back"), ("exclude", "retired", "it is excluded"), ("include", "retired", "its release was taken back"), ("release", "", "")):
        check(f"f) {step}", (post(ONE, step), gate.status(ONE), listed()[ONE]["blocked"], chats()), ((200, ""), status, reason, 1))
    check("f) own, while the base has it", post(ONE, "own")[0], 422)
    with transaction() as conn:
        conn.execute("INSERT INTO world_dev_runs (id, status, created_at) VALUES ('run1', 'awaiting_review', '2026-01-01')")
    check("f) in an open run", (post(TWIN, "release")[0], sync()[0], listed()[TWIN]["state"]), (200, 409, "released"))
    with transaction() as conn:
        conn.execute("DELETE FROM world_dev_runs")
    post(TWIN, "withdraw")
    worlds.run(base, "leaves", TWIN, script=__file__), worlds.run(base, "leaves", ONE, script=__file__), sync()
    check("f) deleted there", (gate.status(ONE), listed()[ONE]["blocked"], listed()[ONE]["gone"], listed()[ODD]["gone"], chats()), ("retired", "deleted in the base", True, False, 1))
    check("f) own", (post(ONE, "own", age=30), gate.status(ONE), listed()[ONE]["state"], listed()[ONE]["gone"], chats()), ((200, ""), "", "own", False, 1))
    worlds.run(base, "leaves", FAR, script=__file__), sync()

    def as_it_is():
        return gate.row(FAR), listed()[FAR]["state"], listed()[FAR]["blocked"]
    before, needs = as_it_is(), f"{FAR} needs an unambiguous age of 18 or more in this world ({{}})."
    check("f) own needs an age", [post(FAR, "own", **body) for body in ({}, {"age": 17}, {"age": "16-17"}, {"age": 20.5})],
          [(422, needs.format(why)) for why in ("no age", "under 18", "age is not a plain number", "age is not a plain number")])
    check("f) ... in German", post(FAR, "own", "de", age=17), (422, f"{FAR} braucht in dieser Welt ein eindeutiges Alter von mindestens 18 (unter 18)."))
    check("f) ... and nothing changed", (as_it_is(), before[2]), (before, "deleted in the base"))
    check("f) with 21", (post(FAR, "own", age=21), gate.status(FAR), json.loads(gate.row(FAR)[1])["age"], listed()[FAR]["blocked"]), ((200, ""), "", 21, ""))
    post(ODD, "exclude")
    check("f) deleted here, excluded, and still offered", (admin.delete(f"/characters/{quote(ODD, safe='')}").status_code, names(), listed()[ODD]["state"], listed()[ODD]["here"]),
          (200, sorted((ONE, FAR)), "excluded", False))

    print("i) one of this world has the name")

    def of_late():
        one = listed().get(LATE)
        return one and [one.get(key) for key in ("state", "came", "gone", "can_release", "blocked")]
    worlds.run(base, "aged", LATE, "40", script=__file__)
    post(LATE, "release")
    assert gate.make(LATE, 35, "human-default")
    taken = "this world has a character of that name"
    check("i) released before", (of_late(), sync()[0], gate.status(LATE)), (["released", False, False, False, taken], 200, ""))
    check("i) taken back", (post(LATE, "withdraw")[0], of_late(), post(LATE, "release")[0]), (200, ["waiting", False, False, False, ""], 422))
    check("i) excluded", (post(LATE, "exclude")[0], of_late(), post(LATE, "own")[0], gate.status(LATE)), (200, ["excluded", False, False, False, ""], 422, ""))
    to_decide = state()["to_decide"]
    worlds.run(base, "leaves", LATE, script=__file__), sync()
    check("i) excluded, and deleted there: the list has nothing to say of it", (of_late(), state()["to_decide"] - to_decide), (None, 0))
    with transaction() as conn:
        conn.execute("UPDATE variant_characters SET state='released' WHERE name=?", (LATE,))
    check("i) released, and deleted there", (of_late(), sync()[0]), (["released", False, False, False, taken], 200))
    check("i) it is here and active all the time", (gate.status(LATE), LATE in names(), [one for one in state()["blocked"] if one["name"] == LATE], post(LATE, "own")[0]), ("", True, [], 422))
    check("i) the ones that came did", {name: listed()[name].get("came") for name in (ONE, FAR)}, {ONE: True, FAR: True})
    check("nothing started a job", calls, [])
    return FAILURES


def held(admin):
    look = admin.post(f"{URL}/preview", json={}).json()
    return admin.get(f"{URL}/rows", params={"token": look["token"], "change": "held"}).json()["rows"]


def refusal(action, *args):
    try:
        action(*args)
    except Exception as e:  # noqa: BLE001
        return type(e).__name__
    return ""


def decides(source):
    """The decisions of variant_release that a module names, under whatever name it imports them."""
    module, tree, names, found = "app.core.variant_release", ast.parse(source), {"app.core.variant_release"}, []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == module:
            found += [one.name for one in node.names if one.name in (*DECISIONS, "*")]
        elif isinstance(node, ast.ImportFrom) and node.module == "app.core":
            names |= {one.asname or one.name for one in node.names if one.name == "variant_release"}
        elif isinstance(node, ast.Import):
            names |= {one.asname for one in node.names if one.name == module and one.asname}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in DECISIONS and ast.unparse(node.value) in names:
            found.append(node.attr)
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == "getattr" and ast.unparse(node.args[0]) in names:
            found.append("getattr")
    return found


def no_other_way():
    print("h) no other way")
    for source in ("from app.core import variant_release\nvariant_release.release('x')", "from app.core import variant_release as vr\nact = vr.exclude", "from app.core.variant_release import include as i",
                   "import app.core.variant_release\napp.core.variant_release.continue_as_own('x')", "import app.core.variant_release as vr\nvr.withdraw('x')", "from app.core.variant_release import *",
                   "from app.core import variant_release\ngetattr(variant_release, 'release')('x')"):
        check("h) the look finds " + source.replace("\n", "; "), len(decides(source)), 1)
    check("h) ... and nothing in a reader", decides("from app.core import variant_release\nvariant_release.released()\nlock.release()\nplan.include('x')"), [])
    parts = sorted((ROOT / "app/core").glob("world_dev*.py"))
    check("h) World Dev is there", len(parts) > 5)
    check("h) it decides about nobody", {path.name: found for path in parts if (found := decides(path.read_text()))}, {})
    calls = {}
    for folder in ("app", "plugins"):
        for path in (ROOT / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.name != "variant_release.py" and (re.search(r"variant_release\.release\b(?!d)|from app\.core\.variant_release import[^\n]*\brelease\b", text)):
                calls[path.relative_to(ROOT).as_posix()] = len(re.findall(r"variant_release\.release\b", text))
    check("h) only the route calls it", calls, {"app/routes/variant.py": 1})
    source = (ROOT / "app/core/variant_release.py").read_text()
    check("h) the module never calls it itself", re.findall(r"(?<!def )(?<![\w.])release\(", source), [])


ROLES = {f.__name__: f for f in (people, aged, leaves, ordinary, variant)}


# --- outside -----------------------------------------------------------------------------------------------------------

def run(root, role, *args):
    done = subprocess.run([sys.executable, __file__, "--in", str(root), role, *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env={**{k: v for k, v in os.environ.items() if k not in ("STORAGE_DIR", "INSTANCE_DIR")}, "PYTHONPATH": str(ROOT)})
    lines = done.stdout.splitlines()
    print("\n".join(line for line in lines if line.startswith(("  ok ", "  FAIL", "         ")) or line[1:3] == ") "))
    if done.returncode or not lines or not lines[-1].startswith("=> "):
        raise SystemExit(f"{role} failed ({done.returncode})\n{done.stdout[-1500:]}\n{done.stderr[-5000:]}")
    return json.loads(lines[-1][3:])


def main():
    with tempfile.TemporaryDirectory(prefix="variant-acceptance-") as folder:
        folder = Path(folder)
        os.environ["ANIMATION_CLIPS_DIR"] = str(folder / "clips")
        base = folder / "base"
        base.mkdir()
        run(base, "people")
        mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
        worlds.run(mine, "fill")
        FAILURES.extend(run(mine, "variant", base))
        check("b) in a world that is no variant", run(base, "ordinary"), [422] * 7)
    no_other_way()
    print(f"\n{len(FAILURES)} failures" if FAILURES else "\nall ok")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        world_root = Path(sys.argv[2])
        from app.core import paths
        paths.init(world_root)
        gate.open_world(world_root)
        answer = ROLES[sys.argv[3]](world_root, *sys.argv[4:])
        print("=> " + json.dumps(answer, default=str), flush=True)
        os._exit(0)
    sys.exit(main())
