# LLM Prompt Templates

All prompts that go to an LLM live as Markdown files under
`shared/templates/llm/` and are rendered at runtime via Jinja2
([app/core/prompt_templates.py](../app/core/prompt_templates.py)).

This document catalogs every template under `shared/templates/llm/tasks/`
and `shared/templates/llm/chat/` — its purpose, where it is called from, and
which `task` (in `llm_routing`) it uses for model selection. Completeness is
not a promise, it is checked: `scripts/smoke_docs_llm_templates.py` fails when
a file exists that no row here names (that guard was written because the list
had quietly fallen 17 templates behind).

The `task` column is the routing key handed to `llm_call`, which is often NOT
the template name — `consolidation_scene` routes as `consolidation`,
`scene_photo` as `image_prompt`. Unrouted tasks fall back through
`llm_router.fallback_parent`.

## Layout

```
shared/templates/llm/
├── chat/      # chat + thought composites, rendered with render()
├── skills/    # name + description metadata per skill (load_skill_meta)
├── tasks/     # one per llm_call() task, split into "## system" / "## user"
└── world_dev_free/  # World Dev free mode: agent system prompt + manual sections
```

A skill package brings its own templates along. The search order is **shared tree
first, then the package dirs** (`prompt_templates.template_search_dirs`) — a package
can add a template, not override one. That is where
`plugins/instagram/templates/llm/tasks/instagram_caption.md` and every
`skills/<verb>.md` of a migrated package live.

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `extraction_memory.md` | `extraction` | `memory_service.extract_memories_from_exchange` | After each chat turn: extract semantic facts + commitments |
| `extraction_chat_state.md` | `extraction_chat_state` | `routes/chat._extract_context_from_last_chat` (preview: `template_preview`) | Removed outfit pieces and pose/detail from new prose, plus one shared `stat_results` round over canonical event/target pairs |
| `consolidation_daily.md` | `consolidation` | `memory_service._consolidate_episodics_to_daily` | Compress one day's episodic memories into a 3-5 sentence summary |
| `consolidation_weekly.md` | `consolidation` | `memory_service._consolidate_daily_to_weekly` | Compress a week's daily summaries (5-8 sentences) |
| `consolidation_monthly.md` | `consolidation` | `memory_service._consolidate_weekly_to_monthly` | Compress a month's weekly summaries (5-10 sentences) |
| `consolidation_today.md` | `consolidation` | `history_manager._create_daily_summary` | Roleplay summary of today's chat (5-8 sentences, past tense) |
| `consolidation_history_summary.md` | `consolidation` | `history_manager.create_summary` | Sliding-window summary of older chat history (2-3 sentences) |
| `consolidation_daily_diary.md` | `consolidation` | `core/day_consolidation.write_diary_page` | First-person diary entry from a day's events |
| `perceive_action.md` | `thought` | `act_engine` (passed as `perception_template="tasks/perceive_action.md"`) | Perception prompt of an AgentLoop bump: a character notices someone else's action and may react |
| `spell_detect.md` | `spell_detect` | `spell_engine` | Detect whether the avatar's chat message contains a magical/ritual cast that matches one of the spells in their inventory |
| `extraction_thought.md` | `extraction` | `memory_service.extract_memories_from_exchange` (the monologue branch) | Same extraction as `extraction_memory.md`, but for a turn without a partner |
| `consolidation_scene.md` | `consolidation` | `scene_manager` (scene summary) | Summarize one finished room scene from its transcript |
| `intro_memory.md` | `intro_memory` | `routes/content_packs.py` | First memories for a character that arrives through a content pack |
| `stat_effects.md` | `extraction_chat_state` | `stat_effects.evaluate` | Generic activity/nonchat effects; retains flat `{"stats": {"<key>": delta}}`, not the chat event/target schema |
| `speech_retry.md` | the tool decision's own task | `streaming.StreamingAgent._render_speech_retry` | B-lite: the RP contained spoken lines but no speech verb — a targeted retry that offers only the speech tools |
| `storyteller_react.md` | `storyteller` | `act_engine` | The storyteller narrates what happens around an action |
| `translate_text.md` | `translation` | `routes/assist.py` (`POST /assist/translate`) | Admin-UI translation helper |
| `prompt_helper.md` | `image_prompt` | `routes/assist.py` (`POST /assist/prompt-help`) | Improve an image/surface prompt from the field it was typed in |


### Relationships

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `relationship_summary.md` | `relationship_summary` | `chat_engine.post_process_response` | Sentiment + romantic-delta after a user-chat exchange |
| `relationship_summary_romantic_interests.md` (in `plugins/attraction/templates/`) | `relationship_summary` | `plugins/attraction/extraction.py` (`extract_romantic_interests`) | One-time extraction of romantic preferences from personality text; without the package the field stays unset |

### Random World Events

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `random_event_general.md` | `random_event` | `random_events._generate_event` | Atmospheric event for a location |
| `random_event_escalation.md` | `random_event` | `random_events._escalate_event` | Escalate an unanswered disruption/danger event |
| `random_event_secret_hint.md` | `random_event` | `random_events._try_generate_secret_hint_event` | Subtle event hint about a hidden secret |
| `random_event_validate_solution.md` | `random_event` | `random_events.validate_solution` | Check whether an action plausibly resolves an event |
| `random_event_solution_rp.md` | `thought` | `random_events._generate_solution_rp` | Character RP-describes how they resolve the event |
| `random_event_resolved_image.md` | `random_event` | `event_images` | Rewrite the event's image prompt for the resolved state |

### Image / Vision

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `image_prompt_scene.md` | `image_prompt` | `routes/chat._generate_image_prompt` | Extract a visual scene from chat narrative |
| `image_prompt_improver.md` | `image_prompt` | `skills/image_regenerate.py` | Modify an existing image prompt as the user's change wish asks (dialogs' "Improve prompt"); an empty wish never reaches the LLM — tidying a prompt for the image model is Magic Prompt's job on the hub. An answer that refuses, keeps too little of the prompt or drops a person it names is not taken (`rewrite_rejection`; the dialog route answers 422 and the field keeps its prompt) |
| `video_prompt_improver.md` | `image_prompt` | `skills/image_regenerate.py` (`enhance_prompt(media="video")`) | The same for an image-to-video motion prompt (animate dialog's "Improve prompt"): keeps subject motion, camera movement and pacing, stays faithful to the still |
| `image_pose_check.md` | `image_pose_check` | `imagegen/pose_check.check_pose` | Make the body logic of an image prompt physically possible (limbs, framing, arrangement) without changing what it shows |
| `image_prompt_shorten.md` | `image_prompt_shorten` | `imagegen/prompt_limit.shorten` | Condense a prompt over the backend's prompt character limit: keep reference wording, appearance and clothing, condense style prefix and filler first, add nothing |
| `piece_back_text.md` | `piece_back_text` | `core/piece_back_text.derive` | Say whether an outfit piece's front description has front-only or scene words and, if so, write the back / side description |
| `image_prompt_enhance.md` | `image_prompt` | `prompt_adapters._llm_enhance` | Workflow-specific stylistic rewrite of an image prompt |
| `image_prompt_compose.md` | `image_prompt` | `prompt_compose_llm` (`TEMPLATE`) | Compose the facts of a render occasion into one image prompt |
| `scene_photo.md` | `image_prompt` | `scene_photo` | Distill a photo prompt out of a room transcript; with `simple` (Magic Prompt renders the photo) only the moment in one or two sentences — the hub writes the rest |
| `image_analysis.md` | `image_recognition` | `plugins/instagram/skill_post.py` (`_analyze_image`) | Vision-LLM objective image description (every vision call resolves `image_recognition`; `image_analysis` is the queue label) |
| `haar_hair_prompt.md` | `haar_hair_prompt` | `core/garment_hair.suggest_haar_prompt` | Vision: the hairstyle in the profile picture as HAAR's one-line hair-only prompt (Ruling A105) |
| `profile_hair_text.md` | `profile_hair_text` | `core/npc_hair.describe_from_picture` | Vision: a temporary NPC's hair in its profile picture as the short English text of its `hair_appearance` field, or `bald` |
| `garment_template_params.md` | `garment_template_params` | `core/garment_template.suggest_params` | Vision + JSON: the sewing-pattern parameters of an outfit piece in mode `template` read off its item picture (Ruling A138) |
| `instagram_caption.md` (in `plugins/instagram/templates/`) | `instagram_caption` | `plugins/instagram/skill_post.py` | Vision-LLM Instagram post caption |
| `tasks/pose_animation_prompt.md` | `pose_animation_prompt` | `pose_animation_prompt.prepare_motion` | Turn a catalog pose or activity into English motion captions in the backend's caption style, a loop flag and an optional catalog proposal |
| `animation_prompt.md` | `instagram_caption` | `routes/instagram`, `character_ops` (suggest-animate) | Image-to-video motion prompt |

### Skills (agent-callable)

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `outfit_generation.md` | `outfit_generation` | `skills/outfit_creation_skill.py` | Generate a coherent outfit as a list of pieces |
| `secret_generation.md` | `secret_generation` | `secret_engine.generate_secrets` | Generate plausible secrets for a character |
| `retrospect.md` | `consolidation` | `plugins/retrospect/skill.py` | Self-reflection — extract beliefs + improvement intentions |

### Room furnishing / props (world building)

Furnish v2 (`development_instructions/plan-furnish-v2.md`) — stage 1 is split
into "what does the room need" and "what does the library already have";
`furnish_select` / `furnish_new` are gone.

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `building_layout.md` | `building_layout` | `building_assistant.propose` | One-shot floor plan and hull proposal, with optional revision of the normalized draft |
| `furnish_needs.md` | `furnish` (label `needs`) | `room_furnish._phase_needs` | Stage 1a: the room's complete need list (kind, category, count, mount, size, style, marker) invented from its purpose alone — the library is not in the prompt |
| `furnish_match.md` | `furnish` (label `match`) | `room_furnish._phase_needs` | Stage 1b: map the setting-filtered prop catalog (short ids `#n`) onto that need list; every unmatched need is built as a new prop |
| `furnish_place.md` | `furnish` (label `place`) | `furnish_place.run` (via `room_furnish._phase_place`) | Stage 2: relational placement plan per mount pass (anchors `around` / `under` / `wall_above` / `at_opening` / `above` / `on`), with one repair round per failing pass; `furnish_solver` turns it into metres |
| `room_description_sync.md` | `room_description_sync` | `room_description_sync.propose` | Rewrite a room's description so it names the props that now stand in it — preview in the Furnish dialog, the admin decides |
| `prop_mount_classify.md` | `prop_mount_classify` | `props_mount.classify_mounts` | Classify library props into `floor` / `wall` / `ceiling` / `surface` (batched); the guess lands as `mount_suggested` and the admin confirms it in the Props tab |
| `hull_design.md` | `hull_design` | `hull_model` | Choose a building hull style and bounded overrides from floor plan facts |
| `world_dev_validate.md` | `npc_generate` | `npc_ops` (the validate stage of a temporary NPC) | Check a generated NPC draft against its schema and list what is wrong |

### Temporary NPCs

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `npc_generate.md` | `npc_generate` | `npc_ops.generate_npc_blocking` | Write the sheet of a temporary NPC from a briefing |
| `npc_repair.md` | `npc_generate` | `npc_ops` (the repair turn) | Hand a rejected NPC sheet back with what has to change |
| `npc_action.md` | `npc_action` | `npc_actions` (`TASK`) | One NPC action turn |
| `npc_scene.md` | `npc_scene` | `npc_scenes` (`TASK`) | The director picks who talks to whom in a room |

### Quests

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `quest_judgement.md` | `quest_judgement` | `quest_judgement.handle` | Judge from the avatar's subjective transcript whether a quest step's criterion is met (one `json:verdict` block) |
| `quest_draft.md` | `quest_draft` | `quest_authoring.generate` | Write a short creative prose quest draft from a brief and world context |
| `quest_structure.md` | `quest_structure` | `quest_authoring.generate` | Convert a prose quest draft into one `json:quest` block (`template` + `bindings`) |
| `quest_structure_repair.md` | `quest_structure` | `quest_authoring.generate` | Repair validation gaps in a `json:quest` block and re-emit the complete object |
| `quest_story_summary.md` | `quest_story_summary` | `quest_story.llm_summary` | Summarise what actually happened in one ended story chapter, for the next chapter's authoring |
| `quest_import_bind.md` | `quest_import_bind` | `quest_packs.suggest_bindings` | Propose a world entity per open role of an imported quest pack, as one JSON object |

### Model test (`/admin/models`)

| Template | Task | Caller | Purpose |
|---|---|---|---|
| `rp_judge.md` | — (the judge model chosen in the Roleplay test setup, not routed) | `rp_test.judge_prompt` | Yes/no questions about one roleplay answer of the model under test |

## Top-level chat composites

### The chat prompt has TWO parts, and the order is a cache contract

`routes/chat._build_chat_prompt` returns `ChatPrompt(system, moment)`:

| Part | Template | Where it goes |
|---|---|---|
| `system` | `chat/chat_stream.md` for full characters; `chat/npc_talk.md` for temporary NPCs | the system message |
| `moment` | `chat/chat_moment.md` | appended to the LAST user turn, BEHIND the history |

A backend caches a prompt by its prefix, so one changed byte at the top costs
everything after it — the conversation history included. Both system templates
inherit `chat/reply_base.md`, which holds only stable context, ordered by how rarely it
changes: first what every character of the world shares (world setup, medium,
the rules and the marker instructions), then this character (language,
identity, partner sheet, tools), then the slow blocks (secrets, summaries,
earlier days and scenes). `chat_moment.md` is the `[SCENE STATE]` of THIS turn
— clock and place, moods, who is present, items, memories, relationships, "This
moment", the SKIP rules — framed so the model reads it as context, not as
something a person said.

`chat/npc_talk.md` supplies a speech-only reply contract instead of the general
RP reply-length rules, before character-specific and summary blocks.
`chat/npc_reply_cue.md` adds a brief NPC-only reminder after the history in the
scene state. Its `SKIP` option is rendered only for an optional chime-in or a
closing turn, never offered by this cue for a mandatory answer.
World context, profile/partner data, tools, markers, summaries and the full
perception history remain on the ordinary reply path; generated replies are
not trimmed afterwards. The NPC template has a real-data preview in
`/admin/templates`, with a temporary NPC selected as the speaking character.

Rules for editing them:

- anything that can differ between two turns belongs in `chat_moment.md`,
  never in the system prompt, and never interpolated into a rule text
  (a name inside a rule makes the rule change with the name);
- character-template fields marked `"prompt_volatile": true`, and everything
  stored in `status_effects`, leave the identity block for the scene state;
- the same rule holds for the thought prompt: its tool block is stable, the
  clock is not — keep the clock behind the tools.

`scripts/smoke_chat_prompt_order.py` pins the split: changing per-turn fields
must preserve both rendered system prompts, the scene state follows the
history, and the block order is checked against the cache contract.

### Chat-state extraction contract

`tasks/extraction_chat_state.md` is a separate utility call after delivery,
not part of `chat/reply_base.md`, the stable system prompt or its scene-state
moment. Influence multipliers never enter the main RP prompt. The utility
model judges BASE deltas only; local code resolves exact actors, targets,
conditions and directed capabilities. The hourly budget admits original base
deltas before influence factors, rounding and the 0–100 value clamp.
All sources/recipients/rules share the existing character extraction phase:
there is no model task or call per rule, source or target.

The existing outfit/pose arguments remain `target_name`, `piece_list`,
`source_label`, `source_text`, `context_text`, `outfit_locked`, `is_avatar`,
`pose_keys` and `current_pose`. `source_text` alone owns pose/clothing changes;
older/counterpart `context_text` only disambiguates. A source-only turn has no
new body/outfit prose to apply. `is_avatar=True` is the old independent
wardrobe-only call (no pose/stats), not a second stat round.

| Stat argument | Contract |
|---|---|
| `stats_enabled` | Whether any eligible canonical pairs remain |
| `stat_sources` | `[{id, actor, text, medium}]`; opaque source IDs such as `S0`, authoritative delivered actor/content and medium |
| `stat_targets` | `[{id, name, stat_list}]`; opaque target IDs such as `T0`, with template-declared, enabled and actually stored stats |
| `required_stat_pairs` | `[{event, target}]`; every listed token pair must appear once, even if unaffected |

Example stat response fragment (alongside the ordinary pose/detail/removed
fields appropriate to this call):

```json
{
  "stat_results": [
    {"event": "S0", "target": "T0", "deltas": {"<declared stat key>": 3}},
    {"event": "S1", "target": "T0", "deltas": {}}
  ]
}
```

Each result has exactly `event`, `target`, `deltas`. Deltas are integers from
-100 to 100, not booleans/floats; only that target's eligible keys are allowed.
The parser rejects missing/duplicate/unknown pairs, injected actor/factor
fields and the legacy flat chat `stats` format before any stat write.
`stat_results` has no legacy alias. In contrast, `tasks/stat_effects.md`
continues to return flat `stats` for generic nonchat evaluations, including
the existing per-hour activity scaling.

Canonical room/TalkTo sources come from committed utterances and their
content-bearing perceptions; canonical DMs require the two atomically mirrored
rows sharing `dm:<uuid>`. Historical/context lines, notifications and
contentless overhearing never manufacture new source authority. The source
collector and token-to-canonical pair map stay in Python, outside model/tool
JSON. Avatar audience/ownership is captured at publication, not inferred from
whichever avatar is active when extraction runs. Private self effects belong
only to the speaking character and cannot double-count incoming/outgoing
communication.

Successful tool-only/silent outgoing communication can complete this same ONE
phase when it has pending eligible avatar recipients; unread input alone,
passive presence, aura or SKIP alone cannot trigger it. Preview uses a private
self sample, never replays historic delivery. Durable event/recipient receipts
prevent repeated context from applying old changes.

World overrides are preserved, never silently overwritten on a schema change.
An old `extraction_chat_state` override may fail rendering (including a concrete
missing-variable error) or return an invalid stat contract. The application logs
an actionable warning pointing to `/admin/templates` and records no invalid
stat effects. Open that template in the existing editor, inspect the world
override/diff and stale-base warning, then adapt it to these arguments and
`stat_results`, or Delete override to restore the shipped version. Rendering
success alone does not validate an obsolete output schema. The independent
avatar wardrobe call can still proceed when the character utility call fails.

For rule shape, local factor/cap/receipt order, strict availability and history
privacy, see [the public Influence contract](skill-core-api.md#rp-influence--appcorestat_influence).

### The other `chat/` templates

| Template | Rendered by | Purpose |
|---|---|---|
| `chat/agent_thought_in_chat.md` | `agent_loop` (instead of `agent_thought.md` when the character is in a running chat) | The same thought turn, but written for a character that is mid-conversation |
| `chat/situational_memories.md` | `memory_situational` (`TEMPLATE`) | Pick the memories that fit the current message |
| `chat/tool_step_system.md` | `tool_step_prompt.build_tool_step_prompt` (every rp_first tool step: thought, respond, act) | The stable system part: role, tool-call syntax with one example, NONE, the plan-marker grammar (left out when constrained) |
| `chat/tool_step_turn.md` | `tool_step_prompt.build_tool_step_prompt` | The per-turn user part: the prose, the other person's words as context, who is present, the offered tools as one brief line each, the names each verb takes (`decision_menu`), open questions, guardrails, the place marker with the known places when it is the character's way to move, open plans |
| `chat/tool_correction.md` | `chat_engine._execute_tools_with_correction` (Tool LLM, task `intent`, chat priority) | The ONE correction round after refused tool calls that declare `correction_tools`: shows the reply, the refusals with their reasons, the calls that already succeeded (never repeated) and the only permitted correction tools; answer = those tool calls or `NONE` |
| `chat/contact_clothing.md` | `contact_clothing.llm_message` (`TEMPLATE`) — the `message` of every refusal with code `clothing` (free pair tools, furniture-action tool results, the furniture block of the thought/chat prompt) | Who still wears which piece (name + item id) in the way of a contact clip, and that it comes off with `ChangeOutfit {"unequip_items": [...]}` before trying again |
| `chat/intent_markers.md` | `{% include %}` in `reply_base.md` (both system templates) AND `chat/tool_step_system.md` (the rp_first tool step) | The `[INTENT: …]` marker grammar (including the `by=player` / `by=self` token) — a fragment, not a prompt of its own, so the places that teach it cannot drift apart |

`chat/thought_presence.md` renders the presence bracket at the start of the thought user turn.

### `chat/agent_thought.md`

The AgentLoop's slim system prompt. Pre-decision logic in
[app/core/thought_context.py](../app/core/thought_context.py) builds a
dict with only the blocks that have content (inbox, events,
assignments, general task, intents, outfit-decision,
retrospective). The template renders nothing for empty blocks.

`birthday_today` is part of the always-present situation data: True
only on the character's own birthday (a day of the WORLD calendar,
stored on the profile as `birthday` = `"<season_key>:<day>"`), and it
renders the single line `- Today is your birthday.` The standing
`Birthday: Summer, day 14` line is NOT built here — it comes
generically from the character template (`prompt_format: "season_day"`)
and therefore only appears in the chat system prompt. Both thought
templates read the key, so `thought_context` always sets it —
`StrictUndefined` would raise on a missing one.

Section ordering reflects priority — what comes first gets more LLM
attention:

1. Identity + situation (always)
2. Inbox (unread chat-history messages)
3. Active events at location
4. Active assignments
5. General task (`character_task` from profile)
6. Open plans from the intents table (with ids)
7. Outfit-decision (after location change or wake)
8. Retrospective (existing beliefs/improvements + boost hint when overdue)
9. Tools hint
10. Decision instruction

Room furniture uses mandatory `prop_actions_block`, not a catalog-wide pose
list. `chat/chat_moment.md`, both thought templates and `tasks/npc_action.md`
render what a decision needs and nothing more: one line per furniture NAME with the
action names requestable now (blocked ones stay out; a pair action with its enabled
partners), the own running/waiting actions in words, and the `PropAction`
`{"furniture","action","partner"}` / `{"stop": true}` usage line. No ids, revisions,
targets, distances or effects — the server resolves a named request to the nearest
usable piece (`prop_actions.execute`). A reader that calls no tool — `chat/chat_moment.md`
with `prop_actions_executable` false (`rp_first` or tools off) and the roleplay call of
an rp_first thought — gets the same lines without the usage line
(`prop_actions.narrative_block`); its tool decision turns the prose into the action.
A furniture invitation reaches the invitee's tool decision through the
`tool_decision.open_questions` provider: `InteractWith {"partner","answer"}`. The old activity-marker enable flag only controls its marker syntax;
it never disables semantic tool context. `set_pose` also supplies the executable
`prop_action` capability, and NPC structured `prop_action` answers use that skill.

Async thought callers use `build_thought_context_async` and `render_async`:
semantic room offers can read and plan scene geometry, so neither operation
may run synchronously on the server event loop. The AgentLoop reuses its
already-built context for the same actor's thought turn.
Geometry is shared only within one read-only offer/check operation; subsequent
checks and execution re-read live occupancy, claims and definitions. No
availability result is cached across operations.

Shared/World resolution remains unchanged. A World override that omits this
mandatory runtime block is retained, receives a visible repair log warning,
and has the actual block appended by the renderer. Missing actor context raises.
For `npc_action`, that mandatory block also carries the structured director
response envelopes (`npc_action_request_shape`/`npc_action_cancel_shape`), not
just the tool payload. A World override therefore retains the actual top-level
`prop_action` shape its dispatcher executes.
Implicit narrative pose extraction never stops an owned semantic action;
explicit tools/movement/stop remain authoritative. Controller coverage uses
`scripts/smoke_prop_action_api.py` with real renderers, not source-text checks.


## World Dev free mode (`world_dev_free/`)

The free-mode agent (`app/core/world_dev_agent.py`) renders the system prompt of each turn
from the turn's ROLE (`app/core/world_dev_roles.py`). Role `general` renders `system.md`
(`world_setup_block` first, then role, task loop, token rules, compass, call format,
`tool_list` and `manual_sections`) — byte-identical to the prompt before roles existed
(`scripts/smoke_world_dev_roles.py`). A specialist role renders `system_role.md` with
`world_setup_block`, `role_label`, `role_text` (its `role_<id>.md`, rendered with
`building_models`), `example_call`, `tool_list` (only its tools), `manuals`
(`[{section, text}]` — its pinned sections, inline), `manual_sections` (the sections
read_manual still offers, '' when none), `foreign_tools` and `building_models`. The model reads the field rules on demand through
the `read_manual` tool (`world_dev.read`), which renders one section — without variables,
except `manual_characters.md`, which gets `character_templates` (`[{name, label, outfits}]`
of the templates `create_character` offers), and `manual_variants.md`, which gets `groups`
(`[{kind, name, fields}]`, the values of `variant_units.GROUPS` that are decided as one). The section `variants`
and the variant tools exist only in a world variant (`world_dev.registry.available` / `manual_sections`); an ordinary world's prompt names neither:

| Template | Purpose |
|---|---|
| `system.md` | Agent system prompt (role `general`) |
| `system_role.md` | System prompt of a specialist role (frame around `role_<id>.md`) |
| `role_terrain.md` | Terrain role: what it builds, "How you work" |
| `role_places.md` | Places role: what it builds, "How you work" (hull/mesh variant) |
| `role_characters.md` | Characters role: what it builds, "How you work" |
| `role_systems.md` | Systems role: what it builds, "How you work" |
| `manual_locations.md` | Location and room fields, position, outline |
| `manual_map.md` | Terrain areas, strokes, height areas, composition |
| `manual_borders.md` | Hard borders: blocking props and rows (`set_prop_blocking`, `blocks`), barrier and overlay kinds, the world edge (`set_walk_bounds`), `check_enclosure` and its answer |
| `manual_atmosphere.md` | The world's look (`set_atmosphere`: presets, visible hour, daylight cap, sky, ambient, fog, bloom, tone map; emission guide values for neon props and glow ground), its zones (`set_atmosphere_zone` / `delete_atmosphere_zone`: outline, transition width, priority, inheritance) and the far backdrop (`set_backdrop`: mountains / skyline / off, sections per direction) |
| `manual_weather.md` | Rain and wet streets (`set_atmosphere{weather}`: mode off/fixed/season, rain, wetness, wind; the weather of a zone; puddles per terrain kind; rain shelters `set_prop_shelter` / world prop `shelter`) |
| `manual_signs.md` | Neon signs (`create_sign` / `update_sign`: text, symbols, forms, colours, mounting, flicker, broken letters) |
| `manual_buildings.md` | Backdrop buildings and stacks (`place_building`, `place_stack`, `update_building`, `delete_building`, `promote_building`): footprint, party walls, street fronts, signs, lit windows, rough box and full hull |
| `manual_motion.md` | Moving props (`set_prop_motion`: spin, sway, steam, blink), effects without a model (`create_effect` / `update_effect`: steam, cable, lanterns, bunting, laundry), screens and holograms (`create_screen` / `update_screen`, `create_hologram` / `update_hologram`): frames, modes, glitch, light in the picture's colour; viaducts and trains (`place_viaduct`, `add_train_line`, `update_*`, `delete_scenery`); flight paths of drones, flying cars and blimps (`add_flight_path` / `update_flight_path`) |
| `manual_lights.md` | Lights (`set_prop_light` with spot/lamps/flicker, `place_light` / `update_light` / `delete_light` for lights without a model, lit windows `window_glow`, the light budget and `check_lights`) |
| `manual_characters.md` | create/update_character, template fields, soul sections, outfits; skills on/off (`set_skill`) |
| `manual_homes.md` | Home, home room and daily schedule spellings and values; placing an existing character (`place_character`) and its refusals |
| `manual_layout.md` | set_room_layout: floor plan, openings, plot openings, stairs, storey height |
| `manual_naming.md` | Naming rules |
| `manual_variants.md` | Only in a world variant: the marks `· own version` / `· only here`, what a sync does, conflicts and decisions, one sync per run, what is decided as one, what is refused, characters |
| `manual_systems.md` | Access rules (`add_block_rule`): when a rule fits, the condition grammar, what cannot be built; world events (`add_event`): one-off happenings, TTL in game hours, global vs place; quests (`create_quest_template`, `update_quest_template`): draft templates and changing existing templates (only the admin readies or starts them), roles instead of fixed entities, steps as catalog conditions, `{role_key}` placeholders, `gm_notes` stay with the admin |

## Loader API

```python
from app.core.prompt_templates import render, render_task

# Task templates with `## system` / `## user` markers:
system_prompt, user_prompt = render_task("extraction_memory",
    user_display="Player",
    user_message="...",
    character_name="Mira Sol",
    ...)

# Plain templates (no system/user split):
text = render("chat/agent_thought.md", **context_dict)
```

`StrictUndefined` is enabled — missing placeholders raise loud errors
instead of silently rendering empty.

## Cross-references

- **Task → model routing:** [docs/llm-task-mapping.md](llm-task-mapping.md)
  for the task catalog, the `fallback_parent` rule for unrouted tasks and the
  three admin pages under `/admin/settings → LLM Routing` (Tasks / LLMs /
  Overview) that pick each task's model
- **AgentLoop architecture:** [app/core/agent_loop.py](../app/core/agent_loop.py)
  — continuous worker, importance-weighted round-robin
- **Inbox model:** [app/core/agent_inbox.py](../app/core/agent_inbox.py)
  — chat_messages-backed, last_thought_at cutoff
