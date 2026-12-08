# LLM Task Mapping

Every LLM call in this repo names a **task**. This document lists the task
catalog, how a task is resolved to a concrete provider + model, and the admin
pages that edit that mapping.

## Architecture

Routing is **task-based**: no code names a model. A caller passes a task id
(`llm_call(task="…")`, `resolve_llm("…")`), and `app/core/llm_router.py`
resolves it against the `llm_routing` list in the instance's `config.json`.

`llm_routing` is a list of **LLM entries** — one per provider+model pair:

```jsonc
{"name": "Big RP", "enabled": true, "preload_on_startup": false,
 "provider": "LocalAI", "model": "…", "temperature": 0.8, "max_tokens": 2048,
 "chat_template": "", "tasks": [{"task": "chat_stream", "order": 1}]}
```

An entry may also carry `repetition_penalty` (empty/0 = not sent). It goes out
via `extra_body` because it is a vLLM / llama.cpp parameter, not an OpenAI
one — leave it empty for OpenAI, Anthropic and backends that reject unknown
fields. Unlike `chat.frequency_penalty`, which vLLM applies only to the tokens
of the reply being written, it also counts the prompt, so it is the sampler
that keeps a character from copying its own earlier replies out of the history.
The reactive anti-loop (`chat.anti_rep_rp_step`, ceiling `chat.anti_rep_rp_max`)
raises it per detected repetition, only on entries that set it. Measured value
for a 111B RP model: 1.03 base, ceiling 1.05; from 1.08 on marker lines break
and replies drift into English.

The LLMs editor loads provider model catalogs through `Provider.list_models()`.
OpenAI-compatible catalogs accept language models with type `chat` (Together),
`text` (Venice), or no type (OpenAI); other declared types are excluded.
Together's zero-input-and-output-pricing filter still excludes non-serverless
entries. Regression check: `scripts/smoke_provider_models.py`.

Each entry can also set `extra_params` to a JSON object of additional HTTP
request-body fields, independently of its task assignments. The LLMs editor's
Venice help button inserts `{"venice_parameters":{"disable_thinking":true}}`;
the template is editable and does not apply to other entries automatically.
Leave it empty for no additional fields. OpenAI-compatible SDKs receive these
fields through `extra_body` (write the body fields, not `extra_body`, in the
editor). Explicit fields override generated body values; nested objects merge
recursively, while arrays and scalar values replace existing values. Provider
endpoints, credentials and headers are not configurable through this field.
Saved parameters must be JSON objects containing finite numbers only, including
numbers nested inside arrays or objects; invalid input is rejected before save.
Literal request strings, including stop sequences beginning with `***`, are
saved unchanged; they are not secret placeholders. External embedding
parameters contribute to the persisted vector-cache identity, so a changed
body does not reuse vectors produced under the previous settings. Logs and
replay defaults report the effective sampler and token values after explicit
body overrides.
The Model Capabilities suitability test selects the configured LLM entry for the
model. If several saved entries use the same provider and model, choose one by
name in the LLM entry dropdown; a changed routing revision or invalid selection
is rejected rather than silently testing whichever entry now occupies that index.
Models without a saved entry can still be tested.
Optional temporary request parameters merge into the chosen entry only for
that run and do not change saved settings. A second request for the same model
while a different entry or temporary override is running receives HTTP 409;
the running job identifies its entry by name and index. The same request
construction serves both tests and normal synchronous or streaming calls.

### Cache lanes — how many calls a model runs at once

`max_concurrent` on an entry (admin label **"Lanes"**, LLMs page) is not a
throughput dial, it is how many different **prompt beginnings** may live on
that model at the same time. One lane = one serialized execution slot of that
model; it remembers the **cache key** of its last call, `<prompt class>:<character>`
(`chat:Pip`, `thought:Pip`, `tool:Pip`, `bg:`). A call takes the lane
that already holds its key, else an unused one, else the least recently used
(`app/core/llm_lanes.py`).

Why per model and not per provider: a prompt cache lives on the model instance
that serves the alias. One router provider (an AI-Hub, say) hands several
aliases to several hosts, so the provider is the wrong unit. The provider's own
`max_concurrent` still sizes the channel's worker pool and caps GPU jobs — it
does not limit LLM calls any more.

Entries that share provider+model share ONE set of lanes (several sampling
profiles — a temperature per task group — on one backend slot). A different
temperature touches neither the lane nor the prompt cache: the cache key is
`<prompt class>:<character>`, and sampling happens after the prompt is read.
The LLMs page therefore keeps `max_concurrent` ONE number per model: a change
is written to every entry on that model, an entry that joins a model takes its
number, the field names who shares it, and a config that still disagrees is
aligned to the value in force when the page opens. `lane_count_in()`
(`app/core/llm_lanes.py`) is the one folding rule behind the pool, the
Overview page and `/admin/agent-loop` — highest value among the enabled
entries.

What the rules guarantee, in short:

- a conversation is not evicted by background work while it is fresh, and a
  background call waits a few seconds for its own lane before taking a foreign
  one;
- a waiting call of a higher class goes first, and one that has waited too long
  counts one class higher, so background work cannot starve;
- a turn that hands its lane over for its own nested tool call gets that lane
  back before anyone else;
- the agent loop starts as many replies as there are free lanes — there is no
  second parallelism knob.

Live state, per model: **`/admin/agent-loop`** — lanes free/busy, the key on
each lane, who waits and why, and the share of prompt tokens the backend served
from its cache (`tokens.cached` in `logs/llm_calls.jsonl`; "not reported" stays
distinct from 0 %).

A task's **chain** is its assignments across all entries, sorted by `order`
(1 = primary). `resolve_llm` walks that chain and returns the first entry whose
provider exists, is available and whose model is not in model cooldown; a
disabled entry (`enabled: false`) is skipped entirely. Per enabled entry a
`(task, order)` pair must be unique — `_validate_llm_routing` in
`app/routes/admin_settings.py` rejects a save that violates it, and the admin
UI writes the order as position 1..n per task, so the constraint holds by
construction.

Resolution order in `resolve_llm(task, agent_name)`:

1. the task must be **enabled** (`app/core/llm_task_state.py` — persistent
   `llm_task_state.disabled_tasks` plus a runtime-only set for presets like
   `world_dev`); a disabled task resolves to `None` and callers take their
   own fallback path.
2. **character override** — `llm_routing_overrides[task]` in the character
   config, `"Provider::Model"` or a bare `"Model"`, used only when that
   provider is available.
3. the **global chain** as described above.
4. **fallback parent** when the task has no chain at all (see below).
5. `None`.

### The unrouted-task rule

`llm_router.fallback_parent(task)` is the ONE place this rule lives — a pure
function without config access, so `resolve_llm`, the admin Tasks page and the
Overview page all show the same answer:

| Task shape | Parent |
|---|---|
| `intent_*`, `thought_*`, `extraction_*` | `intent` / `thought` / `extraction` |
| `building_layout`, `furnish`, `prop_mount_classify`, `room_description_sync`, `pose_animation_prompt`, `quest_judgement`, `quest_structure`, `quest_import_bind` | `intent` |
| `npc_*`, `quest_draft`, `quest_story_summary` | `chat_stream` |
| `image_pose_check`, `image_prompt_shorten`, `piece_back_text` | `image_prompt` |
| `haar_hair_prompt`, `garment_template_params`, `profile_hair_text` | `image_recognition` |
| anything else | none — the task simply has no LLM |

A fallback is a convenience, not a recommendation: an unrouted `npc_action`
runs every idle background NPC on the big RP model.

### Task metadata

Each entry in `app/core/llm_tasks.py` → `TASK_TYPES` carries:

- **category** (`chat`, `tool`, `image`, `helper`, `embedding`) — which kind of
  model the task expects; `CATEGORY_LABELS` supplies the UI label.
- **priority** (`CHAT`, `HIGH`, `NORMAL`, `LOW`) — the provider queue's ordering.
- **gate** (optional) — a dot path to a bool in the config. While that flag is
  off, the feature is inactive and the task needs no LLM (`is_task_gated_off`).
- **thinking** (tool/helper tasks) — the task runs with the model's thinking on.
  Every other task switches it off: a Qwen3/Gemma model gets
  `chat_template_kwargs.enable_thinking=false` (the only switch direct llama.cpp
  and vLLM honour; Gemma also gets `thinking: {"type": "disabled"}` for
  gateways). Other model families get no field. An entry's `extra_params`
  override both ways (`llm_router.LLMInstance.create_llm` → `LLMClient(thinking=)`).
- **requirements** — a profile of what a model must bring (hard: `tools`,
  `vision`, `json`, `min_context`; soft: `model_class`, `arch`,
  `hallucination_risk`, `creative`, `language_de`, `latency_sensitive`). Only
  `pose_embedding` has none, because it does not run over the chat providers.

`scripts/smoke_llm_task_catalog.py` guards the catalog: no removed id may come
back, every task except `pose_embedding` has a requirements profile, every
preset names a real id, the `fallback_parent` table matches, and every catalog
id must occur as a string literal in some caller under `app/` or `plugins/`
(the dead-task guard).

---

## Admin routing pages

`/admin/settings → LLM Routing (Advanced)` is a paged section
(`llm_routing.pages` in `app/core/config_schema.py`, rendered by
`static/admin/settings-routing.js`) with three sub-pages:

- **Tasks** — the working surface: one card per catalog task with its
  requirement badges, its active toggle, its gate note and its ordered LLM
  chain (↑ ↓ ✕). Problems are named on the card: no LLM assigned (plus the
  fallback hint from `fallback_parent`), entry disabled, provider missing,
  model not on the server, capability mismatch against
  `shared/config/model_capabilities.json`. "Assign LLM ▾" picks an existing
  entry or opens an inline "New LLM…" form; each category group can assign one
  LLM to all of its unassigned tasks at once. Filters: search, category,
  thinking, only problems. A separate block lists assignments to task ids that
  are no longer in the catalog, with a remove button.
  **Order is written as the position in the chain (1..n), not typed in.**
- **LLMs** — the per-entry editor: name, enabled, preload on startup, provider,
  model, temperature, max tokens, chat template and additional request body
  (JSON). The tasks of an entry are read-only chips here; deleting an entry
  asks inline and names the tasks that would lose their only LLM.
  **Search models…** loads the selected provider's models on focus and filters
  their names by case-insensitive substring. Clearing the search restores the
  full list; changing provider clears the search. Filtering never changes the
  selected model, including models no longer listed by the provider. Choose a
  model from the filtered dropdown, then **Save** to persist the change.
- **Overview** — read-only mirror of what the server would route right now.

### `GET /admin/settings/llm-routing/effective`

The Overview page reads this endpoint (`app/routes/admin_settings.py`), which
is a thin wrapper around `llm_router.explain_routing()`. It resolves the
**saved** config — provider availability, model cooldowns and task state
included, character overrides NOT applied — and returns `providers`, `entries`
and one row per task with `chain`, `resolved`, `via`
(`direct` / `fallback` / `gated_off` / `disabled` / `none`) and a `reason`.
Unsaved edits on the other two pages are not part of it.
`GET /admin/settings/llm-tasks` serves the catalog itself (label, category,
`thinking`, `requirements`, `priority`, `gate`, `gated_off`, `fallback`) plus
the label tables the UI renders the badges from.
`scripts/smoke_llm_routing_explain.py` checks `explain_routing` against
hand-derived expectations; `scripts/check_routing_model.js` checks the chain
mutations of the UI model.

---

## Task catalog

40 tasks, in the order they stand in
[`app/core/llm_tasks.py`](../app/core/llm_tasks.py).

### Streaming / RP

| Task id | Label | Category | Gate | Caller | Purpose |
|---|---|---|---|---|---|
| `chat_stream` | Chat (Stream) | chat | — | `routes/chat.py`, `core/streaming.py` | The main conversation with the user. Also the fallback parent of every `npc_*` task. |
| `story_stream` | Story (Stream) | chat | — | `routes/story.py` | Story mode: longer narrative text over the same streaming pipeline. |
| `storyteller` | Storyteller (Action) | chat | — | `core/act_engine.py`, `models/storyteller.py` | The storyteller reaction to a player action. |

The story player behind `story_stream` (`routes/story.py`, `routes/story_dev.py`)
has no UI today — it is kept for a later reuse.

### Tool / decision LLM

| Task id | Label | Category | Gate | Caller | Purpose |
|---|---|---|---|---|---|
| `extraction` | Memory Extraction | helper | — | `core/memory_service.py`, `plugins/knowledge/extract_utils.py` | Structured knowledge out of a chat exchange (facts, commitments). JSON. |
| `extraction_chat_state` | Chat State Extract (Outfit/Pose/Stats) | tool | — | `routes/chat.py`, `core/stat_effects.py` | Utility extraction: outfit/pose plus one shared canonical event/target `stat_results` round. Generic nonchat `stat_effects` retains flat `stats`. Falls back to `extraction`. |
| `random_event` | Random Event | tool | `random_events.enabled` | `core/random_events.py` | Generation, escalation, validation and RP text of location events. |
| `secret_generation` | Secret Generation | tool | — | `core/secret_engine.py` | Secrets for characters that have none. Background job. |
| `outfit_generation` | Outfit Generation | tool | `image_generation.enabled` | `skills/outfit_creation_skill.py` | A coherent outfit as a list of pieces. |
| `thought` | Thought (agent loop) | chat | — | `core/thoughts.py`, `core/agent_loop.py` | The autonomous turn of an idle character. |
| `intent` | Intent / tool calls | tool | — | `core/chat_engine.py`, `core/thoughts.py`, `core/act_engine.py` | The Tool-LLM: it turns prose into skill calls for chat AND thought turns. Also the fallback parent for the tool-class tasks below. |
| `spell_detect` | Spell Cast Detection | tool | — | `core/spell_engine.py` | Whether the avatar's message casts one of the spells in their inventory. |
| `quest_judgement` | Quest: Judge Conversation | tool | — | `core/quest_judgement.py` | Judges from the avatar's own transcript whether a quest step's criterion is met — one `json:verdict` block (`tasks/quest_judgement.md`). |
| `quest_draft` | Quest: Draft (prose) | chat | — | `core/quest_authoring.py` | Writes a short creative prose quest draft from a brief and world context (`tasks/quest_draft.md`). Falls back to `chat_stream`. |
| `quest_structure` | Quest: Structure (JSON) | tool | — | `core/quest_authoring.py` | Turns a prose quest draft (or repairs validation gaps) into a structured `json:quest` template and bindings (`tasks/quest_structure.md`, `tasks/quest_structure_repair.md`). Falls back to `intent`. |
| `quest_story_summary` | Quest: Story Chapter Summary | helper | — | `core/quest_story.py` | Summarises what actually happened in an ended story chapter from its quest outcomes; the next chapter is written from it (`tasks/quest_story_summary.md`). Falls back to `chat_stream`. |
| `quest_import_bind` | Quest: Import Role Binding | tool | — | `core/quest_packs.py` | Proposes which world entity fills each open role of an imported quest pack; only existing entities of the right kind survive and the admin confirms (`tasks/quest_import_bind.md`). Falls back to `intent`. |
| `pose_embedding` | Pose Embedding | embedding | — | `core/embedding.py` | The similarity vector for the pose catalog match. Runs over `/v1/embeddings`, not the chat queue. Only reached when `embedding.backend` is `external`, or `auto` and this task is routed; `internal` uses the built-in fastembed model on CPU. Load never switches the model: the route ignores the provider's request quota (requests look at it but book no slot), and a full window or HTTP 429 waits up to `embedding.max_wait_seconds`, then the call returns no vector (alias equality / no memory block) instead of the built-in model's. An outage does not switch it either: with `auto` and this task routed, an unavailable provider or a model cooldown means no vector (model id empty) until the route is back; only `auto` without a route at all uses the built-in model. |

RP Influence does not add a routing task, per-rule model, or per-target call.
`extraction_chat_state` evaluates all eligible sources and recipients in the
existing character extraction phase, using template-declared stats and opaque
event/target tokens. The LLM supplies base deltas only; server-local rules own
directional factors, strict conditions, receipts, rounding, current-hour caps
and clamping. API actor counts describe attribution data, not model-call
telemetry.

This utility call is separate from the main `chat_stream` stable system/moment
cache contract: no Influence multiplier is injected into the RP system prompt.
Successful tool-only/silent turns with eligible delivered outgoing avatar
sources may use that same single phase; passive presence, aura, unread input
or SKIP alone do not add calls. The old separate avatar wardrobe-only
extraction remains independent and does not evaluate stats.
See [the exact utility input/output contract](llm-templates.md#chat-state-extraction-contract)
for `stat_results`, the unchanged flat nonchat schema and repairing obsolete
world overrides through `/admin/templates`.

### World building: room furnishing / props

Furnish v2 (`development_instructions/plan-furnish-v2.md`): the three
strict-JSON steps of one job share ONE routing task (`furnish`) and stay apart
in the LLM log by their call labels `needs: <room>` / `match: <room>` /
`place: <room>`. The v1 task ids `furnish_select` / `furnish_new` and the
per-step ids `furnish_needs` / `furnish_match` / `furnish_place` no longer
exist as routing tasks — only as template file names.

| Task id | Label | Category | Caller | Templates | Purpose |
|---|---|---|---|---|---|
| `pose_animation_prompt` | Poses: Animation Captions | tool | `core/pose_animation_prompt.py` | `tasks/pose_animation_prompt.md` | Prepare English text-to-motion captions in the chosen backend's caption style ("An object …" / "A person …"), a loop flag and optional catalog entry; gated by `image_generation.enabled`. |
| `building_layout` | Building design (floor plan + look) | tool | `core/building_assistant.py` | `tasks/building_layout.md` | One-call read-only floor plan, room types, storey height and hull appearance; normalized with a derived contour. |
| `furnish` | Furnish (needs · match · placement) | tool | `core/room_furnish.py`, `core/furnish_place.py` | `tasks/furnish_needs.md`, `tasks/furnish_match.md`, `tasks/furnish_place.md` | Stage 1a the room's need list without the library; 1b the match of the setting-filtered catalog onto it; stage 2 the relational placement plan per mount pass. `core/furnish_solver.py` turns the plan into metres — the LLM never names a coordinate. |
| `room_description_sync` | Furnish: Sync Room Description | tool | `core/room_description_sync.py` | `tasks/room_description_sync.md` | Rewrites the room description so it names the props that really stand there. Prose, previewed in the Furnish dialog before anything is stored. |
| `prop_mount_classify` | Props: Classify Mount | tool | `core/props_mount.py` | `tasks/prop_mount_classify.md` | Classifies library props into `floor` / `wall` / `ceiling` / `surface` in batches; the answer lands as `mount_suggested` and the admin confirms it. |

### Buildings

| Task id | Label | Category | Caller | Purpose |
|---|---|---|---|---|
| `hull_design` | Building Hull Design (Blender) | tool | `core/hull_model.py` | One style proposal with validated overrides; an unrouted task returns editable defaults. |

### Temporary NPCs

| Task id | Label | Category | Gate | Caller | Purpose |
|---|---|---|---|---|---|
| `npc_generate` | NPC Generation (automatic) | chat | — | `core/npc_ops.py` | The character sheet of an automatically spawned NPC — creative prose in a JSON fence. |
| `npc_action` | NPC action tick | helper | `npc.action_tick_enabled` | `core/npc_actions.py` | One room id plus one short activity sentence per background NPC, a few turns per game hour. Route this at a SMALL model. |
| `npc_talk` | NPC conversation reply | chat | — | `core/chat_engine.py` (`chat_llm_task`) | Every chat reply of a temporary NPC — respond lane, chime, exit beat and TalkTo alike. Same prompt as `chat_stream`, its own task so a fast model can be routed. |
| `npc_scene` | NPC scene (director) | helper | — | `core/npc_scenes.py` | One small JSON call per room writes a 2–4 line exchange plus optional pair pose and activities (`npc.conversation_mode = scene`). |

### Summaries

| Task id | Label | Category | Gate | Caller | Purpose |
|---|---|---|---|---|---|
| `consolidation` | Consolidation (3-Tier) | helper | — | `core/memory_service.py`, `utils/history_manager.py`, `core/day_consolidation.py`, `core/scene_manager.py`, `routes/diary.py`, `plugins/retrospect/skill.py` | Everything that compresses history: episodic → daily → weekly → monthly memories, chat summaries, the diary entry and the retrospect skill. |
| `relationship_summary` | Relationship Summary | helper | `relationships.summary_enabled` | `core/chat_engine.py` | Sentiment and romantic delta of both sides after a chat exchange; the gate is read in the call site, so off means no call and the default deltas. |

### Image / prompt / vision

| Task id | Label | Category | Gate | Caller | Purpose |
|---|---|---|---|---|---|
| `image_prompt` | Image Prompt Enhancer | helper | `image_generation.enabled` | `core/prompt_adapters.py`, `core/scene_photo.py` | Turns a short scene description into a detailed image prompt, in the image family of the selected backend. |
| `image_pose_check` | Image Pose Check | helper | `image_generation.enabled` | `imagegen/pose_check.py` (render hooks + `POST /world/imagegen-enhance-prompt` `mode: "pose"`) | Repairs the body logic of a subject prompt before it renders — limb budget, framing vs. pose, arrangement of several people — without changing what it shows. Runs per image-routing occasion when `image_generation.pose_check.<occasion>` is on, or from the regenerate/photo dialogs. Route it at a model that handles the world's content. |
| `image_prompt_shorten` | Image Prompt Shorten | helper | `image_generation.enabled` | `imagegen/prompt_limit.py` (via `ImageService.run_on_backend_channel`, before the submission) | Condenses a final prompt that is longer than the backend's prompt character limit (backend field `prompt_char_limit`, else the AI hub's alias schema `prompt_limit.max_chars`): keeps reference wording, appearance and clothing, condenses the style prefix and filler first. The result is checked hard against the limit and cut at a comma or sentence boundary when needed; an LLM failure means the cut alone. Cached by prompt + limit. |
| `piece_back_text` | Outfit Piece Back Text | helper | — | `core/piece_back_text.py` (Items editor "Suggest", `POST /inventory/items/suggest-back-text`; the one-time back-text migration at `Priority.LOW`) | Rewrites an outfit piece's front description for its back and side renders: keeps colour, material, length, cut and fit, drops front-only details (neckline, front buttons, what an opening shows), scene words and poses — or answers that the front text needs no change. The result goes into the optional item field `prompt_fragment_back`, never behind a render. |
| `instagram_caption` | Instagram Caption | image | `skills.instagram.enabled` | `routes/instagram.py`, `core/character_ops.py`, `plugins/instagram/skill_post.py` | Post caption in the character's voice; also the image-to-video motion prompt. Vision model. |
| `image_recognition` | Vision (analysis · comments · recognition) | image | `image_generation.enabled` | `imagegen/service.py`, `routes/chat.py`, `plugins/instagram/social_reactions.py` | The general vision task — every image call resolves it (the other vision tasks, `haar_hair_prompt`, `garment_template_params` and `profile_hair_text`, fall back to it). Objective analysis after a generation, the character's own comment on the picture, and the look at a photo before other characters react to it. `image_analysis` and `image_comment` are queue labels and metadata keys, not routing tasks. |
| `haar_hair_prompt` | HAAR Hairstyle Prompt (from profile picture) | image | — | `core/garment_hair.py` (`suggest_haar_prompt`; Hairstyles tab "Describe from profile picture", `POST /characters/{c}/hair/describe-from-profile`) | Vision: reads the character's profile picture (attached through `llm_call(image_path=…)`) and writes the hairstyle's text in HAAR's form — one English line of comma phrases: length, cut, parting, fringe, texture/curl, volume and fall, colour last; no face, clothing or background. A suggestion only: the tab fills the field, the user saves it as the HAAR prompt (`garment.description`). |
| `garment_template_params` | Garment Template Parameters (from item picture) | image | — | `core/garment_template.py` (`suggest_params`; Figure tab parameter dialog "Suggest from picture", `POST /characters/{c}/figure/template/{item_id}/suggest`) | Vision + JSON: reads an outfit piece's item picture (attached through `llm_call(image_path=…)`) and its name/text and answers the sewing-pattern parameters of mode `template` (Ruling A138): kind, length, flare, waist height, slit, sleeves, fabric. Validated against `garment_template.PARAM_SPEC`; a suggestion only — the dialog fills the fields, the user saves them on the item. |
| `profile_hair_text` | NPC Hair (from profile picture) | image | `image_generation.enabled` | `core/npc_hair.py` (`fill_from_pictures`, periodic sub-job `npc_hair_from_picture`) | Vision: a living temporary NPC whose `hair_appearance` field is empty gets it read off its profile picture — one short English phrase (colour, length, style) or `bald`. Saved directly; the save re-finishes a living NPC's figure like a Hair edit. At most three unusable answers per picture (an LLM outage costs no try); `hidden` hair is one; only the head-hair clauses are kept. Pooled NPCs are asked once they live again. |

### Misc

| Task id | Label | Category | Caller | Purpose |
|---|---|---|---|---|
| `intro_memory` | Intro Memory (Fresh Import) | helper | `routes/content_packs.py` | Starting memories for a character imported from a content pack. |
| `translation` | Translation | helper | `routes/assist.py` | Translation between languages. |

---

## GPU tasks (no LLM)

These run on image/audio backends, not on a language model, and are not part of
`llm_routing`:

| Task | Backend | Purpose |
|---|---|---|
| Image generation | `localai` / `a1111` / `civitai` / `together` / `openai_diffusion` | Images from prompts (`civitai` with category `img2img`: from an init image). |
| Image regeneration | same | An existing image again, with changes. |
| TTS | XTTS / F5 / Magpie | Speech audio. |
| Video generation | `openai_video` / `localai_video` / `together_video` / `civitai_video` | One MP4 from an image. |
| Mesh generation | `openai_mesh` | A 3D model from reference renders. |

---

## Notes

- **Categories are guidance, not a constraint.** The category says which kind of
  model a task expects; nothing stops an admin from routing a task elsewhere.
  The Tasks page flags a capability mismatch (tool calling, vision) against the
  model capability table, but still saves it.
- **Gated tasks need no LLM.** While the gate flag is off the task is not
  reported as a problem anywhere.
- **Character overrides bypass the chain**, per character and per task
  (`llm_routing_overrides`), and are deliberately NOT part of the Overview page
  — that page answers what the server does by default.
- **Streaming bypasses the provider queue** for latency but registers for
  tracking; embeddings bypass it too (`/v1/embeddings`). Everything else is
  queued per provider.

## Cross-references

- [docs/llm-templates.md](llm-templates.md) — which Jinja template belongs to
  which task
- [app/core/llm_tasks.py](../app/core/llm_tasks.py) — the catalog itself, with
  the reasoning behind each requirements profile
- [app/core/llm_router.py](../app/core/llm_router.py) — `resolve_llm`,
  `fallback_parent`, `explain_routing`

## Refusals and uncensored models

Non-chat answers are checked using the live instance settings in **LLM Refusals**
(`llm_refusal.phrases` and `llm_refusal.reasons`, one literal entry per line).
After trimming, JSON objects, arrays and fenced answers are excluded. One leading
format label such as `CHECK:` is removed. A refusal requires a phrase in the first
sentence (up to 300 characters) and a reason within the first 400 characters.
Empty lists disable detection. Defaults are listed in [Config defaults](config-defaults.md).

A refused call repeats on the first eligible model in its existing task chain
marked **Uncensored: Yes** in `/admin/models`, excluding models that have already
refused this call. This three-state capability is set only by the user. Refusal
attempts share the normal attempt limit; exhausted chains raise `RefusalError`
instead of returning refusal text. Refusals never put a provider or model into
cooldown. Chat-category tasks, including plugin tasks, and stream objects are
excluded. Routing, overflow and quota behavior are unchanged without a refusal.

Every refusal appends a timestamp, provider, model, submitted task, routing task,
agent and at most 200 answer characters to `logs/llm_refusals.jsonl`; prompts are
never included. `/admin/models` displays counts by case-insensitive model name;
LLM Routing → Tasks displays counts by task — a catalog task on its own row
(`image_pose_check`, not the `image_prompt` chain it borrows), other call types
(`image_analysis`, `tool`) on the task whose chain they used. Both cover the last 48 hours
and show up to three recent cases in the badge tooltip.
