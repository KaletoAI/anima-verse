#!/usr/bin/env python3
"""Smoke: World Dev free mode — roles (step 1 of the team mode).

Usage:  ./.venv/bin/python scripts/smoke_world_dev_roles.py

A temp world (paths.init BEFORE any world-DB import); no server, no real LLM:
the RunManager's llm_factory returns a FakeLLM that plays a script of replies
(the harness of scripts/smoke_world_dev_agent.py), the LLM-queue registration
is replaced by no-ops, ``llm_cost.resolve_pricing`` by a price table and
``llm_cost.estimate_cost`` by a fixed 100 tokens in / 10 tokens out per call
(the real cost formula, per 1M tokens, is kept).

WHAT IS CHECKED, and where every expected value comes from
----------------------------------------------------------

(a) Catalog vs registry (app/core/world_dev_roles.py vs world_dev.registry.TOOLS):
    ``general`` may call every tool of this world (wt.available()); every specialist names only
    registered tools and holds world_overview, list_catalog, check_run and
    delete_created; a fresh process that imports world_dev.registry alone gets the same tools from available(), in the
    same order; every WRITE tool (TOOLS[n].write) belongs to at least one
    specialist; the pinned manuals of the brief: terrain = map, borders,
    atmosphere; places = locations, layout, lights; characters = characters,
    homes, naming; systems = systems.
(b) Each specialist prompt (render_system(role)): the "## Tools" section lists
    EXACTLY role.tool_names() (one "- <name>{" line each); the read_manual line
    offers exactly the MANUAL_SECTIONS not pinned (10 sections minus the
    role's); every pinned manual's rendered text is in the prompt, the first
    line of every unpinned one ("# Manual: <section>") is not; with the tool
    lines, the manual texts and the one "left open" list removed, the prompt
    names no tool outside the role; that list names exactly the tools the tool
    lines and manuals mention that the role lacks.
(c) ``general`` is BYTE-IDENTICAL to the base commit 80e6ae8f3 (the commit this
    feature started from — pinned, never HEAD) apart from the generated tool
    catalog lines and the manual-section lists, which later tools and manuals
    (Paket 4 weather) change by design: system.md rendered with
    building_models hull and mesh in a subprocess on a ``git archive`` of that
    commit equals the same render of this tree, and equals render_system(
    general) in this process.
    Against bda97de25 (the commit before World Dev knew world variants) only the
    corrections listed in MEANT are set aside: in an ordinary world the system prompt of EVERY role (hull and
    mesh, tool lines included), the tool list, the role catalog of the route, and the answers
    to an unknown tool and an unknown manual section are byte-identical. Nor
    does any of it name one of the tools that only a variant has
    (scripts/smoke_world_dev_variant.py).
(d) Enforcement, role terrain: [create_location "Demo X", read_manual map,
    read_manual naming, "Done."] -> create_location is refused with
    "error: create_location is not a tool of the Terrain role (terrain)",
    read_manual map is refused (pinned: "already in your instructions"),
    read_manual naming runs (a read) -> journal kinds [refused, refused, read],
    no write row, no place "Demo X", the run's tool-call count is 3 (every call
    counted), the second LLM call carries "[result create_location] error:
    create_location is not a tool of the Terrain role".
(e) Fresh history + handoff, start general with max_tokens 1234:
    T1 general [create "Demo S1", "Built S1."]; T2 places "furnish it"
    [world_overview, "Places done."]: T2's first LLM call is exactly
    [system = places prompt, user = H2] with H2 (by hand from handoff_block):
      "[Handoff]\nOriginal task of this run:\nbuild something\n\nEarlier turns of
       this run (written by other team members; their writes stand unless marked
       rolled back):\n- Turn 1 — General, model fake-model:\n  Built S1.\n[/Handoff]
       \n\nfurnish it".
    T3 characters "people" [world_overview, RuntimeError("provider down")] ->
    rolled back, awaiting_review; its first call is [characters prompt, user]
    and the user message names Turn 1 and Turn 2.
    T4 general "finish" ["All done."]: its first call = [general system,
    "build something", T1's create reply, T1's create result, "Built S1.", H4]
    with H4 = "[Handoff]\nEarlier turns of this run (...):\n- Turn 2 — Places,
    model fake-model:\n  Places done.\n- Turn 3 — Characters, model fake-model —
    ROLLED BACK: every write of that turn was undone:\n  LLM error: provider down
    — turn 3 was rolled back\n[/Handoff]\n\nfinish" (no task: the general history
    has it); no message of that call is a "[result world_overview]" (the
    specialists' reads stay in their own histories).
    T5 general "more" ["ok"]: every turn is seen -> the last user message is
    exactly "more".
(f) Model per turn: the factory was called once at start ("fake-model", "fake",
    1234); T2–T5 send no model -> no further resolve. T6 systems with model
    "other-model", provider "p2" ["Systems done."] -> resolved with
    ("other-model", "p2", 1234) (the cap is inherited field by field); T7 with
    max_tokens 0 ["ok"] -> ("other-model", "p2", None). Turn rows:
    T1..T5 model fake-model/fake, T6/T7 other-model/p2; roles general, places,
    characters, general, general, systems, systems; max_tokens 1234 x6, None.
    An unknown role ("wizard") on a follow-up -> ValueError, status unchanged;
    at start -> ValueError and no run opened; the route helper refuses it with
    HTTP 400.
(g) Per-turn pricing: fake-model {input 3.0, output 15.0} and other-model
    {input 1.0, output 2.0} USD per 1M tokens; 100 in + 10 out per call ->
    0.00045 (= 100*3/1e6 + 10*15/1e6) per fake-model call, 0.00012 (= 100*1/1e6
    + 10*2/1e6) per other-model call. LLM calls that returned (a raising call
    reports no usage): T1 2, T2 2, T3 1, T4 1, T5 1, T6 1, T7 1 -> turn costs
    0.0009, 0.0009, 0.00045, 0.00045, 0.00045, 0.00012, 0.00012; tokens_in =
    100 x calls; the run total 0.00339 = their sum, tokens_in 900, tokens_out 90.
(h) Restart: a NEW RunManager + "again" without fields -> inherits T7: role
    systems, ("other-model", "p2", None) resolved once; its first LLM call is
    [systems prompt, user ending "again"]; the run detail route (with yet
    another new manager) shows role + model for all 8 turns.

The prompt sizes printed under (b) are the measurement of the feature: each
specialist prompt next to ``general`` plus the manual sections a general model
would read for the same job.
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
BASE_COMMIT = "80e6ae8f3"
#: The whole input of the model is compared with this one. A tool, a manual
#: section or a text that ordinary worlds are MEANT to get moves it.
ORDINARY_COMMIT = "bda97de25"
#: Corrections since then that every world is meant to get: (its text, the text now).
MEANT = [
    # A gate lies on one side of the boundary, and that side is what limits its width.
    ("up to the plot's width.", "up to the length of that side."),
]

os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="smoke_wd_roles_clips_")

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wd_roles_"))
paths.init(STORAGE)

from app.core import db  # noqa: E402

db.init_schema()

from app.core import llm_cost  # noqa: E402
from app.core import world_dev_agent as wa  # noqa: E402
from app.core import world_dev_roles as wroles  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core.llm_client import LLMChunk  # noqa: E402
from app.models.world import list_locations, set_world_frozen  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(tool, body):
    return f'<tool name="{tool}">{body}</tool>'


def create(name):
    return call("create_location", '{"data": {"name": "%s", "rooms": [{"name": "Main"}]}}' % name)


async def fake_active(llm_instance):
    return "t"


wa._chat_active = fake_active
wa._chat_done = lambda task_id: None

PRICES = {"fake-model": {"input": 3.0, "output": 15.0},
          "other-model": {"input": 1.0, "output": 2.0}}


async def fake_pricing(model, provider=""):
    return dict(PRICES.get(model) or {"input": 0.0, "output": 0.0})


_real_estimate = llm_cost.estimate_cost
llm_cost.resolve_pricing = fake_pricing
llm_cost.estimate_cost = lambda i, o, p=None, **k: _real_estimate(i, o, p, tokens_in=100,
                                                                  tokens_out=10)


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def astream(self, messages):
        self.calls.append([dict(m) for m in messages])
        reply = self.replies.pop(0) if self.replies else "Done."
        if isinstance(reply, BaseException):
            raise reply
        yield LLMChunk(content=reply)


FACTORY_CALLS = []


def manager(replies):
    rm = wa.RunManager()
    fake = FakeLLM(replies)

    def factory(model, provider, max_tokens):
        FACTORY_CALLS.append((model, provider, max_tokens))
        return fake, None

    rm.llm_factory = factory
    return rm, fake


async def settle(rm, run_id, timeout=20.0):
    for _ in range(int(timeout / 0.02)):
        run = wr.get_run(run_id)
        if run["status"] != "running" and not rm.is_busy(run_id):
            return run
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {run_id} still running")


def tool_section(prompt):
    body = prompt.split("\n## Tools\n\n", 1)[1].split("\n\n## Manual", 1)[0]
    return body.splitlines()


RENDER_SNIPPET = r'''
import json, tempfile
from app.core import paths
paths.init(tempfile.mkdtemp())
from app.core import db
db.init_schema()
from app.core import world_dev_agent as wa
print(json.dumps({bm: wa._render_system(bm) for bm in ("hull", "mesh")}))
'''


ORDINARY_SNIPPET = r'''
import json, tempfile
from app.core import paths
paths.init(tempfile.mkdtemp())
from app.core import db
db.init_schema()
from app.core import world_dev_agent as wa, world_dev_roles as roles, world_dev_runs as wr, world_dev_tools as wt
try:
    from app.core.world_dev import registry as wt
except ImportError:
    pass  # the base commit: one module held them all
said = {f"prompt of {name} ({bm})": wa.render_system(role, bm)
        for name, role in roles.ROLES.items() for bm in ("hull", "mesh")}
said["tool list"] = "\n".join(wt.tool_list())
said["role catalog"] = json.dumps(roles.catalog(), sort_keys=True)
run = wr.create_run("demo", "m", "p", "u", 60, 300000, media_enabled=False)
for what, tool, args in (("unknown tool", "zebra", {}), ("a tool of a variant", "variant_status", {}),
                         ("unknown section", "read_manual", {"section": "zebra"}),
                         ("the section of a variant", "read_manual", {"section": "variants"})):
    said[what] = wt.run_tool(wt.ToolCtx(run, 1), tool, args).line
print(json.dumps(said))
'''


REGISTRY_ALONE_SNIPPET = r'''
import json, tempfile
from app.core import paths
paths.init(tempfile.mkdtemp())
from app.core import db
db.init_schema()
from app.core.world_dev import registry
print(json.dumps(list(registry.available())))
'''


def tree_of(commit: str) -> Path:
    base = Path(tempfile.mkdtemp(prefix="smoke_wd_roles_base_"))
    subprocess.run(["git", "-C", str(REPO), "archive", "-o", str(base / "base.tar"), commit,
                    "app", "shared/templates", "shared/languages", "shared/config"],
                   check=True)
    with tarfile.open(base / "base.tar") as tar:
        tar.extractall(base / "tree")
    return base / "tree"


def render_in(tree: Path, snippet: str = RENDER_SNIPPET):
    env = dict(os.environ, PYTHONPATH=str(tree))
    env.pop("STORAGE_DIR", None)
    out = subprocess.run([sys.executable, "-c", snippet], cwd=str(tree), env=env,
                         capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError(out.stderr[-2000:])
    return json.loads(out.stdout.strip().splitlines()[-1])


def section_a():
    print("(a) role catalog vs the tool registry")
    general = wroles.get_role("general")
    check("(a) general may call every tool of this world",
          general.tool_names() == list(wt.available()) and len(wt.available()) > 80)
    check("(a) the registry imported alone has every tool, in order", render_in(REPO, REGISTRY_ALONE_SNIPPET) == list(wt.available()))
    specs = [r for r in wroles.ROLES.values() if r.specialist]
    check("(a) four specialists", [r.id for r in specs]
          == ["terrain", "places", "characters", "systems"], [r.id for r in specs])
    for r in specs:
        check(f"(a) {r.id}: only registered tools", set(r.tools) <= set(wt.TOOLS),
              sorted(set(r.tools) - set(wt.TOOLS)))
        need = {"world_overview", "list_catalog", "check_run", "delete_created"}
        check(f"(a) {r.id}: orientation + finish tools", need <= set(r.tool_names()),
              sorted(need - set(r.tool_names())))
    covered = {n for r in specs for n in r.tools}
    orphans = sorted(n for n, s in wt.TOOLS.items() if s.write and n not in covered)
    check("(a) every write tool belongs to a specialist", not orphans, orphans)
    pins = {r.id: r.manuals for r in specs}
    check("(a) pinned manuals as briefed", pins == {
        "terrain": ("map", "borders", "atmosphere"),
        "places": ("locations", "layout", "lights"),
        "characters": ("characters", "homes", "naming"),
        "systems": ("systems",)}, pins)


def section_b():
    print("(b) specialist prompts")
    sizes = []
    for r in wroles.ROLES.values():
        if not r.specialist:
            continue
        prompt = wa.render_system(r, "hull")
        lines = tool_section(prompt)
        listed = [ln[2:].split("{", 1)[0] for ln in lines]
        check(f"(b) {r.id}: lists exactly its tools", listed == r.tool_names(),
              (listed, r.tool_names()))
        rm_line = [ln for ln in lines if ln.startswith("- read_manual{")]
        expect = ("- read_manual{section} — one manual section: "
                  + ", ".join(s for s in wt.MANUAL_SECTIONS if s not in r.manuals))
        check(f"(b) {r.id}: read_manual offers only the unpinned sections",
              rm_line == [expect], rm_line)
        own = prompt
        for s in wt.MANUAL_SECTIONS:
            text = wt_read.render_manual(s).rstrip("\n")
            if s in r.manuals:
                check(f"(b) {r.id}: manual {s} inline", text in prompt)
                own = own.replace(text, "")
            else:
                check(f"(b) {r.id}: manual {s} not inline",
                      text.splitlines()[0] not in prompt, text.splitlines()[0])
        for ln in lines:
            own = own.replace(ln, "")
        marker = "name it under *left open*:\n"
        foreign_listed = set()
        if marker in own:
            head, tail = own.split(marker, 1)
            listed_line, rest = tail.split("\n", 1)
            foreign_listed = {x.strip().rstrip(".") for x in listed_line.split(",")}
            own = head + rest
        stray = sorted(wroles._names_in(own) - set(r.tool_names()))
        check(f"(b) {r.id}: its own text names no tool outside the role", not stray, stray)
        shared = "\n".join(lines) + "\n" + "\n".join(
            wt_read.render_manual(s) for s in r.manuals)
        foreign = wroles._names_in(shared) - set(r.tool_names())
        check(f"(b) {r.id}: the left-open list names exactly the foreign tools",
              foreign_listed == foreign, (sorted(foreign_listed), sorted(foreign)))
        sizes.append((r.id, len(prompt), len(r.tool_names()), r.manuals))
    general = wa.render_system(wroles.get_role("general"), "hull")
    print("\n    prompt sizes (characters, hull mode, empty world setup):")
    print(f"    general      {len(general):>6} chars, {len(wt.available())} tools, no manual")
    for rid, n, k, manuals in sizes:
        on_demand = len(general) + sum(len(wt_read.render_manual(s)) for s in manuals)
        print(f"    {rid:<12} {n:>6} chars, {k} tools, manuals inline: {', '.join(manuals)}"
              f"   | general + the same manuals read: {on_demand} chars")
    print()


#: A tool line of the rendered catalog: "- <tool>{…} — …".
_TOOL_LINE = re.compile(r"^- [a-z_]+\{")


def _without_catalog(text: str) -> str:
    """The prompt without the generated tool catalog and the manual-section
    lists. Tools and manual sections added AFTER the base commit (Paket 4:
    weather) change exactly those lines; every other byte stays the base's."""
    return "\n".join(line for line in text.splitlines()
                     if not _TOOL_LINE.match(line)
                     and "locations, layout, map, borders, atmosphere" not in line)


def section_c():
    print(f"(c) general is byte-identical to {BASE_COMMIT}")
    old = render_in(tree_of(BASE_COMMIT))
    new = render_in(REPO)
    for bm in ("hull", "mesh"):
        check(f"(c) system.md ({bm}) unchanged against {BASE_COMMIT} (tool catalog lines aside)",
              _without_catalog(old[bm]) == _without_catalog(new[bm]),
              (len(old[bm]), len(new[bm])))
    here = {bm: wa.render_system(wroles.get_role("general"), bm) for bm in ("hull", "mesh")}
    check("(c) render_system(general) is _render_system", here == {
        bm: wa._render_system(bm) for bm in ("hull", "mesh")})
    check("(c) and the same text as the subprocess render of this tree", here == new)
    old, new = (render_in(tree, ORDINARY_SNIPPET) for tree in (tree_of(ORDINARY_COMMIT), REPO))
    check("(c) the same things are compared", list(old) == list(new) and len(old) == 16, list(new))
    check("(c) every meant change is in the old text once at least",
          [a for a, _ in MEANT if not any(a in text for text in old.values())] == [])
    for what in old:
        for before, after in MEANT:
            old[what] = old[what].replace(before, after)
        check(f"(c) {what}: byte-identical to {ORDINARY_COMMIT}", old[what] == new.get(what),
              (len(old[what]), len(new.get(what) or "")))
    only = [n for n, s in wt.TOOLS.items() if s.only_in is not None]
    check("(c) none of the variant's tools is named", bool(only) and not [
        (what, n) for what, text in new.items() for n in only
        if n in text and what != "a tool of a variant"], only)


async def section_d():
    print("(d) a call outside the role is refused")
    rm, fake = manager([create("Demo X"), call("read_manual", '{"section": "map"}'),
                        call("read_manual", '{"section": "naming"}'), "Done."])
    run_id = await rm.start("terrain job", "fake-model", "fake", "u1", role="terrain")
    run = await settle(rm, run_id)
    steps = wr.steps(run_id)
    check("(d) awaiting_review", run["status"] == "awaiting_review", (run["status"], run["note"]))
    check("(d) journal kinds refused, refused, read",
          [s["kind"] for s in steps] == ["refused", "refused", "read"],
          [(s["kind"], s["line"][:80]) for s in steps])
    check("(d) the refusal names the role", bool(steps) and steps[0]["line"].startswith(
        "error: create_location is not a tool of the Terrain role (terrain)"),
          steps and steps[0]["line"])
    check("(d) pinned manual refused", len(steps) > 1
          and "already in your instructions" in steps[1]["line"], steps[1:2])
    check("(d) no write row", wr.entries(run_id) == [], wr.entries(run_id))
    check("(d) nothing built", not [x for x in list_locations() if x.get("name") == "Demo X"])
    check("(d) every call counted", int(run["steps"]) == 3, run["steps"])
    second = fake.calls[1] if len(fake.calls) > 1 else []
    check("(d) the model is told", any(m["content"].startswith(
        "[result create_location] error: create_location is not a tool of the Terrain role")
        for m in second), [m["content"][:80] for m in second])
    check("(d) a specialist's system prompt", fake.calls[0][0]["content"]
          == wa.render_system(wroles.get_role("terrain"), "hull"))
    await rm.discard(run_id)


async def section_efgh():
    print("(e)-(h) fresh history, handoff, model per turn, pricing, restart")
    from fastapi import HTTPException
    from app.routes import world_dev as route
    FACTORY_CALLS.clear()
    rm, fake = manager([create("Demo S1"), "Built S1."])
    run_id = await rm.start("build something", "fake-model", "fake", "u1", max_tokens=1234)
    await settle(rm, run_id)
    check("(f) resolved once at start", FACTORY_CALLS == [("fake-model", "fake", 1234)],
          FACTORY_CALLS)

    async def turn(text, replies, **kw):
        n = len(fake.calls)
        fake.replies += replies
        await rm.message(run_id, text, **kw)
        await settle(rm, run_id)
        return fake.calls[n:]

    t2 = await turn("furnish it", [call("world_overview", "{}"), "Places done."], role="places")
    h2 = ("[Handoff]\nOriginal task of this run:\nbuild something\n\n"
          "Earlier turns of this run (written by other team members; their writes stand "
          "unless marked rolled back):\n"
          "- Turn 1 — General, model fake-model:\n  Built S1.\n[/Handoff]\n\nfurnish it")
    places_prompt = wa.render_system(wroles.get_role("places"), "hull")
    check("(e) T2 starts fresh: system + one user message", bool(t2) and t2[0] == [
        {"role": "system", "content": places_prompt}, {"role": "user", "content": h2}],
          t2 and [m["content"][-160:] for m in t2[0]])

    t3 = await turn("people", [call("world_overview", "{}"), RuntimeError("provider down")],
                    role="characters")
    run = wr.get_run(run_id)
    check("(e) T3 rolled back, run back in review", run["status"] == "awaiting_review"
          and "turn 3 was rolled back" in run["note"], (run["status"], run["note"]))
    first3 = t3[0] if t3 else []
    check("(e) T3 starts fresh with the handoff of T1 and T2", len(first3) == 2
          and first3[0]["content"] == wa.render_system(wroles.get_role("characters"), "hull")
          and "- Turn 1 — General" in first3[1]["content"]
          and "- Turn 2 — Places" in first3[1]["content"]
          and first3[1]["content"].endswith("\n\npeople"),
          [m["content"][-200:] for m in first3])

    t4 = await turn("finish", ["All done."], role="general")
    h4 = ("[Handoff]\nEarlier turns of this run (written by other team members; their writes "
          "stand unless marked rolled back):\n"
          "- Turn 2 — Places, model fake-model:\n  Places done.\n"
          "- Turn 3 — Characters, model fake-model — ROLLED BACK: every write of that turn "
          "was undone:\n  LLM error: provider down — turn 3 was rolled back\n[/Handoff]"
          "\n\nfinish")
    first4 = t4[0] if t4 else []
    check("(e) T4 continues the general history", [m["role"] for m in first4]
          == ["system", "user", "assistant", "user", "assistant", "user"]
          and first4[0]["content"] == wa._render_system("hull")
          and first4[1]["content"] == "build something"
          and first4[2]["content"] == create("Demo S1")
          and first4[3]["content"].startswith("[result create_location]")
          and first4[4]["content"] == "Built S1.",
          [(m["role"], m["content"][:60]) for m in first4])
    check("(e) T4's user message = the unseen specialist turns + the text",
          bool(first4) and first4[-1]["content"] == h4, first4 and first4[-1]["content"])
    check("(e) no specialist read leaks into the general history",
          not any(m["content"].startswith("[result world_overview]") for m in first4))
    t5 = await turn("more", ["ok"])
    check("(e) T5: nothing unseen -> the text alone", bool(t5) and t5[0][-1]["content"] == "more",
          t5 and t5[0][-1]["content"])
    check("(f) T2-T5 without a model: no new resolve", len(FACTORY_CALLS) == 1, FACTORY_CALLS)

    await turn("rules", ["Systems done."], role="systems", model="other-model", provider="p2")
    check("(f) T6 resolves its own model, the cap inherited",
          FACTORY_CALLS[1:] == [("other-model", "p2", 1234)], FACTORY_CALLS)
    await turn("cap", ["ok"], max_tokens=0)
    check("(f) T7: model inherited, cap back to the default",
          FACTORY_CALLS[2:] == [("other-model", "p2", None)], FACTORY_CALLS)
    rows = wr.turns(run_id)
    got = [(r["turn"], r["role"], r["model"], r["provider"], r["max_tokens"]) for r in rows]
    check("(f) role + model per turn", got == [
        (1, "general", "fake-model", "fake", 1234), (2, "places", "fake-model", "fake", 1234),
        (3, "characters", "fake-model", "fake", 1234),
        (4, "general", "fake-model", "fake", 1234), (5, "general", "fake-model", "fake", 1234),
        (6, "systems", "other-model", "p2", 1234), (7, "systems", "other-model", "p2", None)],
          got)
    check("(f) outcomes per turn", [r["outcome"] for r in rows]
          == ["kept", "kept", "rolled_back", "kept", "kept", "kept", "kept"],
          [r["outcome"] for r in rows])

    try:
        await rm.message(run_id, "x", role="wizard")
        check("(f) unknown role refused", False)
    except ValueError:
        check("(f) unknown role refused", wr.get_run(run_id)["status"] == "awaiting_review")
    try:
        route._opt_role("wizard")
        check("(f) the route answers 400", False)
    except HTTPException as e:
        check("(f) the route answers 400", e.status_code == 400, e.status_code)

    print("(g) per-turn pricing")
    rows = wr.turns(run_id)
    per = [0.0009, 0.0009, 0.00045, 0.00045, 0.00045, 0.00012, 0.00012]
    calls = [2, 2, 1, 1, 1, 1, 1]
    check("(g) cost per turn with that turn's model", len(rows) == 7
          and all(abs(r["cost"] - c) < 1e-12 for r, c in zip(rows, per)),
          [r["cost"] for r in rows])
    check("(g) tokens per turn", [r["tokens_in"] for r in rows] == [100 * c for c in calls]
          and [r["tokens_out"] for r in rows] == [10 * c for c in calls],
          [(r["tokens_in"], r["tokens_out"]) for r in rows])
    run = wr.get_run(run_id)
    check("(g) run totals = the sum of the turns", abs(run["cost_total"] - 0.00339) < 1e-12
          and run["tokens_in"] == 900 and run["tokens_out"] == 90,
          (run["cost_total"], run["tokens_in"], run["tokens_out"]))

    print("(h) after a restart")
    FACTORY_CALLS.clear()
    rm2, fake2 = manager(["after restart"])
    await rm2.message(run_id, "again")
    await settle(rm2, run_id)
    check("(h) inherits role + model of the last turn",
          FACTORY_CALLS == [("other-model", "p2", None)], FACTORY_CALLS)
    first = fake2.calls[0] if fake2.calls else []
    check("(h) a fresh specialist history", len(first) == 2
          and first[0]["content"] == wa.render_system(wroles.get_role("systems"), "hull")
          and first[1]["content"].endswith("\n\nagain"), [m["content"][-80:] for m in first])
    wa._MANAGER = wa.RunManager()
    detail = await route.free_run_detail(run_id)
    got = [(t["turn"], t.get("role"), t.get("model")) for t in detail["turns"]]
    check("(h) the run detail shows role + model per turn", got == [
        (1, "general", "fake-model"), (2, "places", "fake-model"),
        (3, "characters", "fake-model"), (4, "general", "fake-model"),
        (5, "general", "fake-model"), (6, "systems", "other-model"),
        (7, "systems", "other-model"), (8, "systems", "other-model")], got)
    await rm2.discard(run_id)

    try:
        await manager([])[0].start("x", "fake-model", "fake", "u1", role="wizard")
        check("(f) unknown role at start refused", False)
    except ValueError:
        check("(f) unknown role at start refused, no run opened", wr.open_run() is None)


async def main():
    set_world_frozen(False)
    section_a()
    section_b()
    section_c()
    await section_d()
    await section_efgh()


asyncio.run(main())
print()
if failures:
    print(f"FAILED: {len(failures)} check(s)")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all checks passed")
