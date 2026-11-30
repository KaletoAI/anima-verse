#!/usr/bin/env python3
"""Checks the cache order of the chat prompt: system prompt vs. scene state.

Usage:
    ./.venv/bin/python scripts/smoke_chat_prompt_order.py

No server or LLM; stat rules use an isolated temporary world. It renders both reply templates and the
scene state, checks the thought prompt's cache boundary, and runs pure helpers.

THE CONTRACT (header of shared/templates/llm/chat/reply_base.md)

A backend caches a prompt by its prefix; one changed byte makes everything
behind it expensive, the history included. So the chat prompt is split:
chat/chat_stream.md is the system prompt and holds only what stays put
between turns; chat/chat_moment.md is the scene state of this turn and goes
on the last user turn, BEHIND the history. Derived expectations:

[1] The per-turn blocks, as decided with the user on 2026-09-17 (plan
    analyse-prompt-caching-gespraeche.md § 8, relationships included):
        situation_block, self_state_lines, condition_reminder, moment_notes,
        self_wearing, partner_wearing, partner_state_lines, partner_address,
        present_characters, present_details, inventory_carrying_section,
        inventory_room_section, focused_items, known_activities,
        events_section, assignment_section, quest_section,
        recent_activity_section,
        memory_section, relationships_section, away_block, reply_shape_section,
        addressed_to_me, addressed_names, winding_down, respond_opportunity
    Changing these facts must not change either stable system prompt.


[3] Order inside the system prompt, rarest change first. With every block
    filled by a sentinel, the sentinels appear in exactly this order:
        WORLD_SETUP < CONTEXT: < === SCENE STATE === < === GROUP SCENE ===
        < === REPLY LENGTH === < Going somewhere < Activity change
        < Plans & tasks < LANG < === YOUR IDENTITY === < TOOLS < SECRETS
        < LONGTERM < DAILY < HISTSUM < SCENES

[4] The world part is character-independent. Render twice with every
    character-bound block different (name, language, identity, tools,
    secrets, summaries) and every world block equal: the two renders share
    a common prefix that reaches at least up to the start of render A's
    language sentinel — everything before the language line is the part
    all characters of a world share in the cache.

[5] Order inside the scene state, the moment's most binding facts last:
        [SCENE STATE < SITUATION < SELFSTATE < NOTE < PRESENT < PLACES
        < ASSIGNLINE < QUESTLINE < RECENTLINE < MEMORY < RELATIONS < AWAYLINE
        < "spoke to YOU directly" < This moment: < SKIP < [END OF SCENE STATE]
    (winding_down on: its SKIP line is the last rule before the end marker.)

[6] attach_moment(messages, moment):
    a) last message is a user turn "Kai: Hallo", moment "M"
       -> last content "Kai: Hallo\\n\\nM"; the input dict is NOT modified
    b) last message is an assistant turn -> a new user turn "M" is appended
    c) empty list -> [{"role": "user", "content": "M"}]
    d) empty moment -> an equal copy, not the same list object

[8] The thought caller renders exactly the shared tool-step system and user
    parts for the same facts; its inline tool-system construction is gone.

[9] The chat path never names a place the character may not know. Both files
    that build a chat prompt (app/routes/chat.py, app/core/chat_engine.py) use
    ``list_locations_for_character`` only — a bare ``list_locations(`` there
    would put the whole world into "Known locations", while the movement
    package's "Places you can go" (plugins/movement/blocks.py) stays gated by
    the character's knowledge items. Two lists, one prompt, is how a character
    ends up naming a destination the travel gate then refuses.

[10] The place marker promises only what the server does. Since 2026-09-18 a
    marker names a room here or a place the character KNOWS, and a place
    starts a journey (routes/chat._extract_location). So the system prompt
    must not carry the old sentence "You may also use other locations not in
    this list" — it invited exactly the markers the server then threw away.

[11] A linked body's one-mind line (linked characters, task 5) is part of the
    STABLE identity: with linked_leader="LEADER_X" the line "You are also
    LEADER_X — one mind in another body" appears once, after "=== YOUR
    IDENTITY ===" and before TOOLS_A, in both reply templates; per-turn
    changes still leave the system prompt untouched; without the variable
    (or with "") no such line.

[12] Quest block in chat_moment.md (quest stage 2, D15):
    - _moment(quest_section="") omits "Quests you are part of:";
    - _moment() (with quest_section="- QUESTLINE") contains "Quests you are part of:"
      exactly once;
    - rendering chat/chat_moment.md without the key quest_section at all does
      not raise under StrictUndefined and omits "Quests you are part of:".

[7] build_prompt_section(volatile=...) with four fields in template order
        a: plain                                   -> stable
        b: prompt_volatile true                    -> volatile
        c: store status_effects                    -> volatile (default rule)
        d: store status_effects, prompt_volatile false -> stable (flag wins)
    volatile=False -> ["A: 1", "D: 4/100"]; volatile=True -> ["B: 2", "C: 3/100"];
    volatile=None  -> all four, in template order.
"""
import ast
import sys
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TEMP = tempfile.TemporaryDirectory(prefix="chat-prompt-order-")
os.environ.update(STORAGE_DIR=_TEMP.name, INSTANCE_DIR=_TEMP.name)
from app.core import paths
paths.init(Path(_TEMP.name))
paths.init_instance(Path(_TEMP.name))
from app.core.db import init_schema
init_schema()
from app.core.prompt_templates import render  # noqa: E402

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


PER_TURN = {
    "situation_block", "self_state_lines", "condition_reminder", "moment_notes",
    "self_wearing", "partner_wearing", "partner_state_lines",
    "present_characters", "present_details", "inventory_carrying_section",
    "inventory_room_section", "focused_items", "known_activities",
    "events_section", "assignment_section", "quest_section",
    "recent_activity_section",
    "memory_section", "relationships_section", "away_block", "reply_shape_section",
    "addressed_to_me", "addressed_names", "winding_down", "respond_opportunity",
    "partner_address",
}





# [3] / [4]
def _stream(template="chat/chat_stream.md", **over):
    ctx = dict(
        world_setup="WORLD_SETUP", medium="in_person", partner_mode="room",
        tools_enabled=False, mood_tracking_enabled=False,
        known_locations="LOCS", activity_marker_enabled=True,
        intent_tracking_enabled=True, lang_instruction="LANG_A",
        character_name="Rosi", char_lines=["IDENT_A"], partner_name="",
        partner_lines=[], tool_instructions="TOOLS_A", secrets_section="SECRETS_A",
        longterm_section="LONGTERM_A", daily_summary_section="DAILY_A",
        history_summary_block="HISTSUM_A", scenes_block="SCENES_A")
    ctx.update(over)
    return render(template, **ctx)

# [1] Exercise the effective rendered prompts, including inherited templates.
for template in ("chat/chat_stream.md", "chat/npc_talk.md"):
    check(f"[1] {template}: per-turn changes preserve the system prompt",
          _stream(template) == _stream(
              template, **{name: f"CHANGED_{name}" for name in PER_TURN}), True)


a = _stream()
order = ["WORLD_SETUP", "CONTEXT:", "=== SCENE STATE ===", "=== GROUP SCENE ===",
         "=== REPLY LENGTH ===", "Going somewhere", "Activity change",
         "Plans & tasks", "LANG_A", "=== YOUR IDENTITY ===", "TOOLS_A",
         "SECRETS_A", "LONGTERM_A", "DAILY_A", "HISTSUM_A", "SCENES_A"]
pos = [a.find(s) for s in order]
check("[3] every system sentinel present", [s for s, p in zip(order, pos) if p < 0], [])
check("[3] system order", pos == sorted(pos), True)

b = _stream(character_name="Karl", lang_instruction="LANG_B", char_lines=["IDENT_B"],
            tool_instructions="TOOLS_B", secrets_section="SECRETS_B",
            longterm_section="LONGTERM_B", daily_summary_section="DAILY_B",
            history_summary_block="HISTSUM_B", scenes_block="SCENES_B")
common = 0
while common < min(len(a), len(b)) and a[common] == b[common]:
    common += 1
check("[4] world part shared up to the language line",
      common >= a.find("LANG_A"), True)


# [5]
def _moment_ctx(**over):
    ctx = dict(
        character_name="Rosi", partner_mode="room", partner_name="Kai",
        partner_state_lines=[], partner_address="", present_characters="Kai, Liesa",
        present_details="PRESENT", situation_block="SITUATION",
        self_state_lines=["SELFSTATE"], condition_reminder="", moment_notes=["NOTE"],
        self_wearing="", partner_wearing="", inventory_carrying_section="",
        inventory_room_section="", focused_items="", known_activities="PLACES",
        events_section="", assignment_section="ASSIGNLINE",
        quest_section="- QUESTLINE", recent_activity_section="RECENTLINE",
        memory_section="MEMORY", relationships_section="RELATIONS", away_block="- AWAYLINE",
        reply_shape_section="- brief", moment_facts=[], addressed_to_me=True, addressed_names="",
        respond_opportunity=False, winding_down=True)
    ctx.update(over)
    return ctx


def _moment(**over):
    return render("chat/chat_moment.md", **_moment_ctx(**over))


m = _moment()
morder = ["[SCENE STATE", "SITUATION", "SELFSTATE", "NOTE", "PRESENT", "PLACES",
          "ASSIGNLINE", "QUESTLINE", "RECENTLINE",
          "MEMORY", "RELATIONS", "AWAYLINE", "spoke to YOU directly", "This moment:",
          "reply with exactly: SKIP", "[END OF SCENE STATE]"]
mpos = [m.find(s) for s in morder]
check("[5] every scene-state sentinel present", [s for s, p in zip(morder, mpos) if p < 0], [])
check("[5] scene-state order", mpos == sorted(mpos), True)

# [6]
from app.core.chat_engine import attach_moment  # noqa: E402

hist = [{"role": "assistant", "content": "Hallo"}, {"role": "user", "content": "Kai: Hallo"}]
out = attach_moment(hist, "M")
check("[6a] appended to last user turn", out[-1]["content"], "Kai: Hallo\n\nM")
check("[6a] input dict untouched", hist[-1]["content"], "Kai: Hallo")
check("[6b] after assistant -> own user turn",
      attach_moment([{"role": "assistant", "content": "x"}], "M")[-1],
      {"role": "user", "content": "M"})
check("[6c] empty list", attach_moment([], "M"), [{"role": "user", "content": "M"}])
same = attach_moment(hist, "")
check("[6d] empty moment -> equal copy", (same == hist, same is hist), (True, False))

# [7]
from app.models.character_template import build_prompt_section  # noqa: E402

tpl = {"sections": [{"fields": [
    {"key": "a", "prompt_label": "A", "in_prompt": True},
    {"key": "b", "prompt_label": "B", "in_prompt": True, "prompt_volatile": True},
    {"key": "c", "prompt_label": "C", "in_prompt": True, "store": "status_effects"},
    {"key": "d", "prompt_label": "D", "in_prompt": True, "store": "status_effects",
     "prompt_volatile": False},
]}]}
data = {"a": "1", "b": "2", "status_effects": {"c": 3, "d": 4}}
check("[7] stable", build_prompt_section(tpl, data, volatile=False), ["A: 1", "D: 4/100"])
check("[7] volatile", build_prompt_section(tpl, data, volatile=True), ["B: 2", "C: 3/100"])
check("[7] all", build_prompt_section(tpl, data), ["A: 1", "B: 2", "C: 3/100", "D: 4/100"])

# [8]
# Execute the actual caller's builder setup with synthetic room participants.
import asyncio
import textwrap
from unittest.mock import patch, Mock
from app.core.tool_step_prompt import build_tool_step_prompt
from app.skills.base import TurnFacts
thought_src = (ROOT / "app/core/thoughts.py").read_text()
tree = ast.parse(thought_src)
setup = next(n for n in ast.walk(tree) if isinstance(n, ast.If)
             and ast.unparse(n.test) == "mode == 'rp_first'"
             and "tool_step_builder = partial" in ast.get_source_segment(thought_src, n))
body = textwrap.dedent(ast.get_source_segment(thought_src, setup))
exec("async def thought_setup():\n" + textwrap.indent(body, "    ")
     + "\n    return tool_step_builder\n", globals())
async def inline_thread(fn, *args, **kwargs):
    return fn(*args, **kwargs)

with patch('asyncio.to_thread', new=inline_thread), \
     patch('app.core.flag_lifecycle.inactive_clearing_tools', return_value=set()), \
     patch('app.core.streaming.tool_step_presence',
           return_value=('Mira Example',)), \
     patch('app.core.dependencies.get_skill_manager',
           return_value=Mock(tool_names_with_flag=lambda flag: frozenset())), \
     patch('app.routes.chat._marker_travel_refusal', return_value='has_movement_verb'):
    mode, character_name, location_id = 'rp_first', 'Ada Example', 'home'
    profile, agent_tools, tool_whitelist = {'current_room': 'kitchen'}, [], None
    tool_format, tool_model_name = 'tag', ''
    factory = asyncio.run(thought_setup())
    actual = factory(rp_response='She waits.', user_input='')
    expected = build_tool_step_prompt(character_name, mode='thought', rp_response='She waits.',
        user_input='', tools=[], facts=TurnFacts(character_name, 'thought', ('Mira Example',)),
        tool_format='tag')
    check("[8] thought system equals shared builder", actual.system, expected.system)
    check("[8] thought user uses exact room names", actual.user, expected.user)
check("[8] inline thought tool system removed", "_ctx_parts" in thought_src, False)

# [9]
import re  # noqa: E402

for path in ("app/core/chat_prompt.py", "app/core/tool_step_prompt.py"):
    src = (ROOT / path).read_text()
    check(f"[9] {path} asks only for the character's places",
          len(re.findall(r"\blist_locations\(", src)), 0)
    check(f"[9] {path} uses the gated list",
          "list_locations_for_character(" in src, True)


# [11]
for template in ("chat/chat_stream.md", "chat/npc_talk.md"):
    linked = _stream(template, linked_leader="LEADER_X")
    line = "You are also LEADER_X — one mind in another body"
    check(f"[11] {template}: one-mind line once", linked.count(line), 1)
    check(f"[11] {template}: inside the identity block, before the tools",
          linked.find("=== YOUR IDENTITY ===") < linked.find(line) < linked.find("TOOLS_A"),
          True)
    check(f"[11] {template}: per-turn changes keep the linked system prompt",
          linked == _stream(template, linked_leader="LEADER_X",
                            **{name: f"CHANGED_{name}" for name in PER_TURN}), True)
    check(f"[11] {template}: no line when unlinked",
          "You are also" in _stream(template, linked_leader=""), False)


# [12]
check("[12] empty quest_section omits header",
      "Quests you are part of:" in _moment(quest_section=""), False)
check("[12] non-empty quest_section renders header once",
      _moment().count("Quests you are part of:"), 1)
_ctx_no_quest = _moment_ctx()
del _ctx_no_quest["quest_section"]
_rendered_no_quest = render("chat/chat_moment.md", **_ctx_no_quest)
check("[12] missing quest_section key renders without header",
      "Quests you are part of:" in _rendered_no_quest, False)


print(f"\n{'FAILED: ' + str(len(FAILURES)) if FAILURES else 'all checks passed'}")
sys.exit(1 if FAILURES else 0)
