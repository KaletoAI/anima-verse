# Anima Verse

**An LLM-driven character simulator — a "living world" of AI characters that chat, travel across a
world map painted in metres, change their outfit and activity, and have every scene rendered through
image-generation backends.** A Python/FastAPI backend drives the simulation; the UI is a React
single-page app, a Three.js 3D client and a set of server-rendered admin pages.

**What sets it apart.** Unlike chat-centric frontends (e.g. SillyTavern) where image generation is
an optional add-on, Anima Verse treats **both LLM chat and LLM-driven image generation as
first-class, deeply integrated mechanics** — characters update their location, activity and outfit
through tool calls, every scene can be rendered, mood drives expression, and the same world is
walkable in 3D. The experiment is to see what kind of "living world" emerges when both modalities
are pushed that hard at the same time.

> ℹ Early-stage, single-developer experiment with adult-content capability — please read
> [Status & disclaimers](#status--disclaimers) before relying on it.

---

## Table of contents

- [How it works (architecture)](#how-it-works-architecture)
- [Features](#features)
- [Installation](#installation)
- [Running the server](#running-the-server)
- [Worlds & storage](#worlds--storage)
- [Getting started](#getting-started)
- [Admin & monitoring surfaces](#admin--monitoring-surfaces)
- [Checks](#checks)
- [Documentation](#documentation)
- [Status & disclaimers](#status--disclaimers)
- [License](#license)

---

## How it works (architecture)

**Backend — Python / FastAPI.** `app/server.py` is the entrypoint. Thin HTTP routers live under
`app/routes/`; the actual logic lives in `app/core/`. Nearly all structured data for a world lives
in a single SQLite database (`world.db`); a second database (`task_queue.db`) holds the persistent
task queue.

**LLM access is always queued.** Logical *tasks* (`chat_stream`, `intent`, `consolidation`,
`image_recognition`, …) are mapped to a concrete *LLM entry* — provider + model + sampling — via
**LLM Routing**. Each provider owns a worker channel with priority ordering and a GPU-slot limit for
image/video/mesh jobs; **how many LLM calls run at once is decided per model** by that entry's
*lanes*, each of which remembers the prompt prefix it last served. Chat and story streaming bypass
the queue for latency but still take a lane. Two image generations never run in parallel on the same
backend.

**Prompts are Jinja2 templates, not Python string-building.** Every LLM prompt lives under
`shared/templates/llm/` and is editable per world at `/admin/templates` (saved as a world override
in `world.db`; the shipped file only changes by commit). The editor shows the World and origin,
a diff to shipped, a stale-base warning when the shipped template changed, and Delete override.
The loader checks world overrides before shipped templates, including for `{% include %}`.

**Default-deny authentication.** Without a session every route answers `401` (a browser navigation
gets redirected to a login form instead), and non-admins get `403` on the admin surfaces. Only the
two React shells, `/static`, `/i18n`, the login round trip and `/health` are reachable anonymously.
**World-level data is admin-only:** every `POST`/`PUT`/`PATCH`/`DELETE` under `/world`, `/rules`,
`/intents`, `/events`, `/templates`, `/inventory/items` and `/inventory/rooms` needs the admin role,
as do the global queue controls. Players can read ordinary world data, but **Influence rule definitions
and private rule/event provenance are admin-only**. Players keep every write that belongs to playing —
chat, movement, own inventory and outfit, gifts, scene photos, cancelling own tasks.

**Two browser interfaces, plus server-rendered administration:**

- **Game-Admin** at **`/game-admin`** — the React / Vite SPA (`frontend/`, built to
  `static/game_admin/`) for world building in 20 tabs (characters, locations/rooms,
  map, terrain, props, items, rules, states, events, scheduler, improvements, marketplace,
  poses, world-dev, observer, mind …).
  In **Characters → Wardrobe**, selecting a saved outfit previews its pieces without
  changing the character's clothes. **Apply** equips it; **Delete** asks for confirmation
  and removes only the saved preset, keeping its pieces, inventory and current clothing.
  Admin-only preview/delete: `GET` / `DELETE /inventory/characters/{name}/outfit-sets/{id}`.
- **Server-rendered admin pages** (Python) — `/admin/settings`, `/admin/users`, `/admin/models`,
  `/admin/agent-loop`, `/admin/templates`, `/admin/llm-stats`, `/logs/llm`,
  `/logs/image-prompts`, `/dashboard`. These are server-rendered administration pages: `/admin/settings` edits instance settings,
  `/admin/templates` edits per-world LLM templates, and the dashboard, statistics and logs provide monitoring.
  World settings live in Game-Admin → Setup. A large settings section can split itself into navigation sub-pages
  (schema key `pages`) — **LLM Routing** does (*Tasks · LLMs · Overview*) and so does
  **Media Generation** (*General & defaults · Backends · LoRA library · Scene
  rendering · Reference renders & sizes · Blender refinement (3D) · Analysis & rebuild prompts*).
  Saving stays section-wide, the URL hash (`#image_generation/blender`) survives a reload.
- **Native 3D player client** (`native/`, Godot 4 / C#; React HUD in `hud/`) — a zoomable
  world map that resolves buildings into walkable floor plans as you zoom in, with chat,
  self/others, inventory, mind, gallery, phone, news, quests and tasks in the HUD.
  `/play` on the server is a hint page pointing browsers to the native client (the browser
  3D scene was removed). The HUD page is its own workspace `hud/` (`@anima/hud`,
  built to `static/hud/`, `npm run dev:hud` on port 5184): the native client's CEF HUD loads
  the built `static/hud/hud.html` from the server. Shared player panels and character forms live in
  `packages/player-ui`; geometry shared with the admin preview lives in `packages/scene-render`.

**Three nouns, kept distinct:** a **Character** is any entity; an **Agent** is an LLM-driven chat
partner / NPC; an **Avatar** is a character the user has taken over and now controls directly (it
stops acting autonomously).

---

## Features

### LLM & routing
- Multiple providers per instance (types: **OpenAI-compatible**, **Ollama**, **Anthropic**) configured
  through the admin UI — API keys land in gitignored `instance/secrets.json`.
- **Task-centric routing** (`/admin/settings → LLM Routing`): the **Tasks** page gives every one of
  the 28 tasks an ordered chain of LLM entries, the **LLMs** page holds the entries themselves
  (provider, model, lanes, temperature, max tokens), the **Overview** page shows what the server
  would resolve right now. A task nobody routed borrows its parent's LLM (`intent_*` / `thought_*` /
  `extraction_*` → the parent, `furnish` / `prop_mount_classify` / `room_description_sync` →
  `intent`, `npc_*` → `chat_stream`), so the list never has to be filled completely.
- **LLM Routing › Tasks** assigns LLM entries to individual tasks or whole categories.
- **Cache lanes**: parallelism is a property of the model entry, not the provider. A lane remembers
  the prompt class + character it last served and prefers to get it back, so a backend's prompt
  cache is not thrashed. Live state at `/admin/agent-loop`.
- Per-provider worker channels with priority ordering, `serialize_group` for backends that share one
  physical GPU, busy-retry on `503`, upstream-failure cooldown and fallback down the chain.
- **Model capabilities** (`/admin/models`): tool-calling, vision, JSON strictness, model class and
  more per model — stored once for all worlds in `shared/config/model_capabilities.json`.
  Unfinished tests persist in instance-wide `suitability_queue.json`; after a restart, resume or discard interrupted tests in the Queue header.
  An ended test stays in the queue — finished (saved, or not saved and why), failed (with the reason) or
  cancelled — until you dismiss it. A request with no answer within `model_test.case_timeout_seconds`
  (default 300) fails its case; when more requests in a row time out than run in parallel, the test ends as failed.
  A cut-off answer (token limit) fails its case but never keeps a run unsaved — only provider errors do, and the
  test then says so above any cut-off warning.
  Two tabs: **Tools & Helpers** (tool calls, helper tasks, vision, speed) and **Roleplay** — the game's
  real chat prompt against a demo cast, scored 0–100 on repetition, prose, character fidelity, logic and
  discipline; code metrics plus a calibrated judge model you pick, with a per-case report.
  Results of the two tests are stored separately (`rp_results` beside the tool results); the RP cases
  are rebuilt from the live templates with `scripts/rp_test_build_cases.py`.
- **Built-in text embeddings** (`fastembed` / ONNX, CPU — no external endpoint needed) used for pose
  matching; `auto` / `internal` / `external`, configurable in the admin UI. The default built-in model
  is English-only — a world played in another language should pick the multilingual
  `paraphrase-multilingual-mpnet-base` model, and the Validate button on `/admin/settings` warns about
  the mismatch whenever the situational memory block is switched on.

### Chat & memory
- Real-time streaming chat over Server-Sent Events.
- **Room-perception model:** a character's context is the multi-party transcript of what it heard in
  its room, not a 1:1 pairwise history. At most one bystander chimes in on a line that was not
  addressed to them; the likelihood is a world setting (`chat.chattiness`) a location can override.
- Two chat modes per character: **`single`** (tool-capable model emits tool calls inline) and
  **`rp_first`** (RP model writes prose, a separate Tool LLM translates it into skill calls —
  recommended for RP fine-tunes).
- Tiered memory consolidation (scene → day → week → month), semantic facts, plans stored as intents, per-partner
  day summaries, relationship summaries and anti-repetition control (a repetition penalty that rises
  while a character loops).
- Chat retention: raw chat lines older than `memory.chat_retention_days` (90 by default, `0` = keep
  forever) are deleted once their game day has been summarized — a day that was never rolled up keeps
  its lines regardless of age.
- **Agent Loop:** idle characters take autonomous "thought" turns between user messages
  (importance-weighted round-robin; excludes sleeping characters and the user's avatar).
- **Intent engine** decides which skills to surface for a given turn.
- **Plans & tasks (intents):** one store for everything a character shall or wants to do. A task the
  player gives in chat becomes the character's intent — the reply carries an
  `[INTENT: <title> | <description> | when=… | prio=… | by=player]` marker, the intent is stored with
  `source: human`, and the scene shows a narrator line (`📝 <name> takes on: <title>`). A plan the
  character makes for itself is `source: character` and gets no line. The trigger says when it becomes
  due: `standing` (shown in the prompt until done), `now`, at a game time (`in:2h`) or on arriving at a
  place. Managed in the Game-Admin **Intents** tab; the marker grammar lives in one template fragment
  (`shared/templates/llm/chat/intent_markers.md`) that both prompts that teach it share.
  A **Travel together** intent adds an explicit destination and companion, with pair or whole-party
  scope. It waits for a real Join/Decline answer, then moves the agreed group and completes only
  after everyone arrives. The Intents tab shows its phase and blocking reason; player invitations
  show the destination and participants. Temporary NPCs answer through the chat/tool response lane,
  without enabling autonomous thoughts. Free-text plans do not become movement commands by inference.

### Characters, avatars & world
- Template-driven character editor (no hardcoded field lists) — appearance, the markdown "soul",
  outfits, mood, height, language, memory budgets, per-character LLM overrides. The repo ships
  `human-roleplay`, `human-default`, `animal-default` and `npc-temporary` under
  `shared/templates/character/`.
- **Temporary NPC clothing:** their background action turn sees whether the described clothes
  are worn and can explicitly undress/get dressed, even alone or in a home area. Undressed NPCs
  get a situational dressing reminder; water, intimacy, sleep and dress-code exemptions suppress
  that reminder. Bathing is not a keyword-triggered clothing change.
- **One name rule for every creator:** the create form, the character ZIP import, World Dev and the
  temporary-NPC spawn all validate a NEW name the same way — letters of any script, digits, single
  spaces, `-`, `'`, `.` and `_` (not leading), up to 60 characters. Existing characters are never re-checked or renamed.
- **Avatar takeover:** step into any character whose template is `playable_avatar` — their location,
  mood and outfit follow your decisions and they stop acting on their own.
- **Structured movement only:** a character changes location through the movement skills
  (`setlocation`, `go_to_character`, `cancel_travel`) or a teleport spell — never by RP text claiming
  a cross-location jump. **Activity is free text**, driven by the room's activity hint plus the
  model's own output; there is no activity library.
- **Map layout backup:** the Map tab's **Download layout** saves where every location stands
  (position and rotation in metres) as a ZIP, **Restore layout** puts them back — matched by id,
  characters travelling along, terrain untouched (`/world/map/export`, `/world/map/import`).
- **World Dev free mode:** Game-Admin → **World Dev** gives a model a plain-language task
  ("add a bakery with two rooms next to the market") and lets it build directly in the world through
  journaled tools. The world is frozen while the run is open; a failed turn is rolled back on its own,
  and the finished run is **Accept**ed or **Discard**ed (Discard undoes every write, skipping anything
  someone else changed in the meantime). A safety backup per run can be restored offline with
  `scripts/world_dev_restore.py` while the server is stopped.
- **World variants:** a second world that follows a first one, its base. You build in the base, and the variant takes over
  every change by itself under the same ids, while it keeps its own changes, its own play and its own characters; nothing goes
  back. Conflicts wait for an admin (Game-Admin → **Variant**: preview, sync, undo, own versions, characters to release). Create one under
  Setup → **Create variant** ([guide](docs/world-variants.md)).
- **A cross-location move is a journey, not a jump:** the path is walked in metres over the painted
  terrain and the position is a pure function of the game clock, so a frozen world freezes every
  journey and all clients derive the same position.
- **Parties:** one leader plus followers travel as one — only the leader moves, followers are pulled
  along, and joining is an LLM tool call, never a keyword match.
- **Linked characters:** one mind in several bodies — a linked character is a full character of its own
  whose memories, thoughts, secrets, diary entries and own feelings belong to its leader's mind; only one
  member of a family stands in the world, the others are dormant (linked and unlinked in a character's
  Transformation tab).
- **Transformation:** a character who carries a power item turns into one of its **linked characters**
  — a body swap: the linked character, a full character of its own with one shared mind, stands exactly
  where the leader stood (the `transformation` package; switch the Transform skill on for the leader, then
  set it up in Game-Admin → Characters → <leader> → Transformation, including "Create linked character")
  — with a cooldown, a GAME-time duration
  and a condition on the body while it lasts; who knows that the body is the leader is kept as a secret
  of the mind. The avatar transforms by saying a phrase, NPCs by a tool call
  ([details](docs/plugins.md#package-transformation)).
- Locations → rooms, with an `entry_room`, per-room floor plans, indoor/outdoor, decency, swim rules,
  `known_locations` discovery and rule-based access control (**Block / Force / Discover / Modify**
  rules with free-text conditions such as `has_item:item_a1b2c3d4 OR courage>50`). A block rule can
  also target **skills** (the tool disappears with a reason), a modify rule scales travel speed,
  discovery, spell success or thought frequency.
- **Status values with consequences:** values declared by a template (the `rp` package ships
  energy, attention and courage) drift each game hour by a base rate, conditional rates (sleep at
  home, travelling, dangerous places, good company, per-location/room rates) and an optional pull
  toward a rest value. Chat beats, activities, resolved events, finished plans, gifts, items,
  spells and skills move them; every change is in a per-character history with its cause.
  Threshold bands turn a value into behaviour text in the prompt, band states (tired, alert,
  scared, …) into image cues and icons, and declared needs into the thought turn's decision order.
  World tuning lives in Game-Admin → States → **Values**.
- **Personal or general RP influence:** Game-Admin → Rules → **Influence** scales LLM-recognized
  chat stat changes, with optional actor/recipient bindings, conditions on each person and exact-pair
  relationship or directed-attraction prerequisites. Kai's encouragement can strengthen courage without
  romance; attraction-dependent effects use the recipient's existing interests through the optional
  attraction package. Stats come from templates, not a fixed list. The chat-hour budget limits
  the original LLM base delta first. Matching factors multiply (bounded to 0.1–5) and apply
  afterward, followed by rounding and the 0–100 clamp. With base budget 15, +5 and +10 can
  become +25 and +50 under factor 5 without exhausting the budget after the first change.
  Only actually delivered room speech/direct messages and private self-reactions are evaluated;
  there is no passive aura, new listener turn or multiplication of hourly rates, item rewards or
  skill costs. One shared extraction handles the turn's eligible sources, including tool-only
  speech when it reaches an avatar. Mind history shows the calculation and private rule snapshots
  to admins; the player's stat history shows the actor and numbers without revealing rule details.
  Focus an Influence field and open **Help** for role-specific condition syntax, multiplier
  behavior and pair-condition explanations; the help follows field focus.
- **Building hulls from floor plans** — five textured styles including Modern, non-enterable facade storeys with blind windows, editable seed/overrides and world style JSON in Game-Admin; deterministic full/low models with interior cutouts and explicit stale rebuilds ([details](docs/llm-blender-models.md#building-hull)).
- **Automatic NPCs:** slots on locations and painted areas, home areas, time windows and a pool of
  reusable profiles spawn short-lived NPCs that talk to each other and disappear again.
- **Events:** disruption / danger events swap the room background, feed the player's news channel and
  can spawn temporary access rules ("you can't leave during the fire"); announcements bump nearby
  characters.
- **Game calendar:** the world runs on its own calendar of seasons and days with no real dates or
  timezones — a settable clock with a tick factor that drives day/night, schedules, cron jobs, flag
  lifetimes, journeys and every timestamp the game world sees.
- **World freeze** pauses the autonomous simulation (agent loop, ticks, scheduler) while keeping the
  task queue and on-demand LLM tools live. Explicit pair invitations still receive a direct
  accept/decline answer; the game clock and clip progression remain frozen.
  **Sleep mode** puts every NPC to bed without stopping the clock.
- **Hidden and readable room items:** the first discovery creates a private, localized HUD notice.
  Readable documents open with a single-line title and a separate date; illustrations and long
  text scroll while Previous/Next remain visible. Page images are delivered only with an authorized
  read, never as public image URLs, and opening or flipping pages does not generate new images.
  Page images use the shared zoom lightbox. The in-image Regenerate action offers model/backend
  and backend-scoped LoRA selection in both clients, starting from the stored scene prompt and
  keeping person-image references. Auto uses the existing scene routing; an explicit backend
  has no fallback. Admission closes the dialog immediately: generation runs in the persistent
  background queue while the user can browse, close the diary and keep playing. The previous
  image stays visible until a replacement succeeds and refreshes on an authorized read.

### Image, video and 3D generation
- One pool, three media types. Image backends: **Stable Diffusion WebUI (A1111/Forge)**, **CivitAI**,
  **Together.ai**, **LocalAI**, plus two generic OpenAI-compatible types:
  - **`openai_chat`** — image-returning *chat-completions* endpoints (the model replies with an
    image). Text-only; no reference images.
  - **`openai_diffusion`** — `/v1/images/generations` (DALL·E-style) endpoints. Sends reference
    images as base64 and supports inline `<lora:name:weight>` LoRAs; API key optional.

  **Video** is a backend type in the same list (`openai_video`, `localai_video`, `together_video`, `civitai_video`) and
  returns one MP4; **3D meshes** are another (`openai_mesh`). Backends are matched per use case with
  cost-based selection and failover — except mesh backends, which never fall back onto each other
  because a wrong-rig mesh binds unusably.
- **Body template** (backend type `local_template_fit`, a rigger for the `rig_humanoid` chain): fits one fixed,
  neutral CC0 body (MakeHuman hm08 with Anny's weights) onto a character's generated mesh and bakes its picture onto
  it, locally on CPU and Blender. A body that does not fit goes to the next rigger. See
  [`docs/body-templates.md`](docs/body-templates.md); licence in
  [`LICENSE.md`](shared/models/body_templates/hm08_anny_frozen/LICENSE.md) beside the template.
- **Hub jobs survive a restart:** a mesh, rig, face correction, upscale, animation or video still
  running on the AI hub when Anima restarts is collected afterwards and finished as usual — no second
  job, the inputs it was started with. A job the hub no longer has ends as "Hub job lost" and is
  never resubmitted automatically. See [`docs/hub-job-resume.md`](docs/hub-job-resume.md).
- **One master switch:** *Admin → Settings → Media Generation → „Media generation enabled"* turns
  every image, video and 3D-mesh generation of the world off — requests are refused with a clear
  message and nothing is queued, while existing media stay served.
- **Use-case-driven styling:** every render occasion is a *use case* and the style belongs to the
  use case; `image_family` (`natural` prose for Flux/Qwen vs. `keywords` tags for Z-Image/SD) selects
  both the prompt adapter and the style family.
- Context-aware scene prompts (appearance, outfit, mood, activity, location, pose), reference-image
  slots in the order Agent > Room > others > Items for face consistency, and outfit decency/compliance.
- **Reusable expression images:** one current image per character, visible outfit and member of its
  selected expression set. *Game-Admin → Poses → Expressions* edits set members, aliases, default
  expression and an optional set LoRA, and imports members from pasted `label | prompt` lines.
  Automatic selection uses **Humanoid (8)** or **Animal (4)** from the character's body-form
  template; the character's *Expressions* tab can select a set explicitly and shows whether the
  expression backend has the set LoRA. Per outfit, the set's default expression is the **base
  image** (full character prompt, profile image as reference, never the set LoRA); every other
  expression is edited from that base image (`expression_edit` instruction + the member's prompt,
  set LoRA), rendered on demand — a missing base renders first. A new base drops the expressions
  edited from the old one; the Expressions tab shows one row per outfit with the base first.
  Activity poses, free mood wording and temporary state modifiers do not create extra variants.
  Completed images are reused; an explicit regeneration keeps the last good image until it succeeds.
  Serving falls back only within the same set, outfit and current prompt contract, including when
  media generation is disabled. T-pose, face and pose reference renders remain separate.
  *Characters → Expressions → Preview expression cleanup* inspects history without changing files;
  applying the reviewed preview removes only classified incompatible history and adopts proven
  compatible images. Unverified files and valid other outfits are retained. There is no expression
  LRU eviction: retained storage grows with distinct outfits rather than repeatedly rendering them.
  Prefer World for local catalog edits: Shared membership changes affect other worlds, but their
  complete World set overrides are not automatically rebased onto the changed Shared definition.
- **Portrait controls:** *Game-Admin → Characters → Image* holds every per-character backend glob
  and LoRA list, grouped in pipeline order: Pictures (renders, portrait, character LoRAs) → T-pose
  (main reference, views + garment edits, T-pose LoRAs) → Base body → Outfit views → 3D (mesh, HairDeck).
  An empty glob's status line names what runs instead (its fallback glob, else the occasion chain).
  Backend activation is global; character overrides select backend matches, not separate
  enable/disable switches. Retired backend `enabled` flags of a world's old skills/image_generation.json
  are removed on world startup and no longer affect routing. Existing sizing settings,
  skill activation and profile render/portrait/T-pose overrides stay unchanged.
  The portrait match takes precedence for portraits only; empty uses the global portrait routing
  chain directly, never the character's general render match. In *Characters → Gallery*, the
  star button on an image selects it as the profile image; the current portrait has a filled star.
  In the portrait generation dialog, **Use current portrait as reference** optionally preserves
  identity through an existing portrait (off by default, requires a reference-capable backend).
  Portraits never use room or item references.
  Generated portraits follow a few basic rules, since they serve as the identity reference for
  later renders: front view, neutral expression, no clothing, accessories or objects, no
  background, head and neck only (shoulders only for long hair), the face evenly lit from the
  front without shadows (they would bake into the 3D face texture). The rules also apply to custom
  styles without changing the Face Prompt or other render occasions.
  The 3D player client displays identity portraits as background-free cutouts with the full
  hairstyle visible. Existing portraits are processed on first display; PNG variants live in
  the character's `.cache/portraits`, outside the gallery. Originals remain unchanged for
  reference generation. `?transparent=1` selects the cutout on character image and thumbnail
  URLs; invalid segmentation is reported rather than silently serving an opaque image.
- **Consolidated LoRA library:** one entry per LoRA with its backends, synced hourly from each
  backend's LoRA URL; every dropdown is scoped to the selected backend and the server rejects a pick
  the library does not associate with it.
  The library lives in `instance/lora_library.json`, owned by `app/core/lora_library.py`.
  Its editor has one Save per entry, through per-entry endpoints (`GET /admin/settings/lora-library`,
  `POST`/`PATCH /admin/settings/lora-library/entry`, `POST /admin/settings/lora-library/entry/delete`),
  independently of settings Save. Each change retains up to 50 backups in `instance/.lora-history/`.
  Restore by hand with the server stopped: copy
  `instance/.lora-history/<stamp>/lora_library.json` to `instance/lora_library.json`.
- Automatic background removal (rembg/u2net), image downscaling and cached thumbnails under
  `/thumbs/…`.
- Optional external **post-processing hand-off** — a separate service is notified, pulls the finished
  image itself and writes the result back through the API. This project does no pixel editing and
  sends no image bytes.

### 3D world
- **The server computes, clients render.** `GET /play/locations/{id}/scene` delivers a whole location
  as finished primitives and placement specs in world metres, so neither the 3D client nor the
  admin's floor-plan preview decides geometry. The payload contract is `docs/schnittstellen-3d.md`.
- **Character models:** one mesh per outfit combination, generated from a dedicated T-pose reference
  render. A valid new mesh immediately replaces the current model as a static GLB (`rig: none`)
  and is retained as the source for re-rigging. Rigging runs afterwards; failure keeps the new mesh
  visible, and **Re-rig from mesh** retries without generating another mesh. Successful rigging
  replaces it with one rigged GLB for humanoids or FBX plus texture for non-humanoids.
  In Game-Admin → Characters → 3D, each T-pose view has a **Regenerate** button that replaces
  only that image, even with Auto off. Back/left/right reuse the existing front reference;
  generate the front first if it is missing. The general Generate button still renders the
  front together with all enabled extra views. Humanoids can also render a face close-up for
  face retexture: one head-only, hairless view per character rendered from the current profile
  picture, independent of outfit. It never feeds mesh generation.
  Hub-side light balance, skin tone match, skin colour correction and face brightness controls are remembered per character with an approximate photo preview; older backends fall back to local light balance and brightness.
- **Hair on the base-body pipeline:** Game-Admin → Setup → Gameplay → Base body → *Hair method* sets the world
  default; the hair row at the top of Characters → Wardrobe overrides its mode per character. *In the
  body* (the default) renders the base views with the character's hair, so the hair is part of the
  base body and every body shape — no hair mesh, no hair job. *HairDeck* turns the profile picture
  into hair cards in one hub job and fits them onto the bald base model; the row creates and wears
  the hair item. A mode change spends nothing and changes the base prompts: the row's details show
  the base's prompt freshness, and a base marked "Built with older prompts" is rebuilt by the
  character's **Build** (Characters → Figure) or the Improvements type below.
- **Figure tab:** Characters → Figure shows the one figure a character's worn pieces make — the plain
  base body (views, base model, face and tip details), the pieces worn in or on it, and what is
  stored (body shapes) with Delete. Each worn piece has one mode in the Wardrobe
  (*own mesh* · *shell* · *template* · *accessory* · *in the body*, `outfit_piece.mesh_mode`); **Build** makes everything the
  figure still needs and is the only action that spends jobs.
- **Local quadruped rig:** five base takes with a per-animal tail mode.
- **Location and prop models** are generated from gallery images, with front/back/left/right views
  feeding multi-view mesh aliases.
- **Procedural trees, plants, rocks, fences and walls** can be built directly in Game-Admin
  (**Props → Variant type: `Tree`, `Fence / Wall`, `Plant` or `Rock`**): `ProcThreeTree` (`threejs-tree-gen`, MIT)
  covers 900+ species and rock presets with season/foliage presets, shape/colour overrides and
  one-click **Build 4 seasons**; the built-in **Fence / Wall** generator builds exact-length
  tileable picket, ranch, stone-wall, wrought-iron and slat GLBs with procedural PBR textures; the
  built-in **Plant** generator builds bushes, hedge-like shrubs, ferns, flower, tall-grass and reed
  clumps and dry shrubs from stems and alpha-cut leaf cards on a procedurally painted atlas (preset,
  seed, height, fullness, two leaf colours, flower colour, season, **Build 4 seasons**), and the
  built-in **Rock** generator builds boulders, slabs, stone clusters, cliff chunks and pebble piles
  with a flat base, albedo + normal maps and optional moss (preset, seed, width, roughness,
  angularity, colour, moss; building sets the prop's `sway_factor` to 0 so rocks never sway, while a
  plant build opts a still new prop into its ground's wind). Their
  triangle counts and validation are checked by `node scripts/smoke_prop_generators.mjs`. All
  upload `low` before `full` so no redundant auto-LOD job runs, and the native Godot scatter
  renderer instances all surfaces of multi-material prop GLBs (e.g. opaque bark + alpha-cutout
  double-sided foliage) in a single `MultiMeshInstance3D` with per-surface wind shaders.
- **Animations:** shared clip library under `shared/models/clips/` organised into sets, retargeted
  onto one reference rig, with pose presets, pair animations for two characters at one anchor and
  transition clips between them.
- **Running pose scenes:** a free pair, a group or a furniture action is one scene layer. A skill
  package can pace it (a playback tempo the server sends to every renderer), show meters, play a
  closing clip at its own tempo and end the scene after it; the 3D client reports measurements of
  the figures to the server, with a server estimate when no client is open. A package can keep a
  pose's start and end lines out of the player chat while the characters still perceive them.
- **Room furnishing** (needs → match → place) fills a room with props through a three-pass solver;
  scatter strokes line a street with them. **Furniture kits** furnish a room, or every empty room of
  a building, in seconds and without an LLM: a room type's template (`shared/furniture/room_types.json`)
  is filled with the props tagged `kit:<kit>` + `role:<role>`, and the kit follows the hull style.

  To prepare a kit, run `scripts/create_kit_props.py` once against your world (its `--help` lists a
  preview mode and a per-kit filter), then generate an image and mesh for each prop in the
  **Props** tab. Set the room types and use **Furnish from kit** or **Furnish empty rooms from kit**.
  To export a kit as a marketplace collection, use the CollectionBuilder tag filter `kit:<id>`.
- **Furniture actions** (sit, lie down, sleep, make coffee, pair actions) are authored per prop in
  the **Props** tab and use every matching place automatically. A skill package can add actions of
  its own to every matching piece of furniture at runtime; they are never stored in the prop, so an
  exported prop carries only its own actions, and the prop editor can switch a package action off
  per prop or per place (`docs/plugins.md`, "Möbel-Aktionen").
- Optional **Blender refinement** of generated meshes (headless, no manual modelling).

### Text-to-speech
- Backends: **XTTS v2** (voice cloning), **F5-TTS** (high-quality cloning) and **Magpie** (NVIDIA
  Riva, multilingual), with an optional fallback backend.
- Auto-TTS for every reply or on-demand per message; per-character voice config; speaker-reference
  WAVs are read from the repo-root `voices/` directory; text cleaning strips markdown, emojis and
  mood markers before synthesis.

### Social & narrative
- **Skill packages** ship the social verbs: `talk_to` (face-to-face within earshot), `send_message`
  (remote message, optional image attachment), `instagram` (a virtual per-character feed: image →
  vision-LLM caption → post, plus comment/reply verbs), `act` (an in-scene action narrated by the
  storyteller engine), `interact` (two present characters play a synchronised pair animation),
  `party`, `retrospect`, `take_photo`, `notify_user`, `set_pose`, `sleep`, `consume_item`.
- **Quests** are hand-made in the Game-Admin's **Quests** tab: a template names its roles (a
  character, a place, an item), lists sequential steps with a condition each, and is started as a
  run that binds the roles to this world. Avatars fulfil the steps by acting in the world; the
  player reads them spoiler-free in the HUD's quest book (`/play/quests`: done steps and the current
  one, never the hints or the GM notes). Reference and the type contract for packages:
  [`docs/quests.md`](docs/quests.md).
- **Relationships** with automatic decay over GAME time (a "week" is seven game days;
  a frozen or slow world clock slows the decay with it) and periodic summaries.
  Each pair also carries a **form of address per direction** — free text saying how A
  addresses B and how B addresses A ("formal, calls her Harbour Mistress" / "informal,
  nickname Pip"). The speaking character gets its own direction in the chat prompt, which
  is what keeps a German world from drifting between a formal and an informal address
  mid-conversation. Edited in Game-Admin → Characters → **Relationships**.
- **Phone panel:** a phone-style chat layout in `/play`, with a world-configurable frame.
  Only explicitly sent phone messages appear in its contacts, threads and unread count.
  Face-to-face speech stays in the room chat; system notifications and private thought prose
  are not copied into the phone. A deliberate phone send remains valid even in the same room.
  Existing legacy entries already stored as messaging are preserved, not automatically deleted.

### Knowledge, search & automation
- **Knowledge extraction** (`knowledge` package): pull facts from local files (Markdown/JSON/…) via
  LLM, mtime-cached, with a search verb the character can use during chat.
- **Web search** via a self-hosted SearX/SearXNG package; **n8n** webhook calls; a **markdown
  writer** so characters keep their own diary and notes.
- **Scheduler:** per-character jobs (`interval` / `cron` / `date`) on the game calendar, with actions
  like send-message, execute-tool or set-status. Each job row carries **Run now** — one run out of
  band that leaves the schedule where it is — and an expandable **Log** of its last runs in world
  time (time, outcome, message).
- **Improvements queue:** the Game-Admin collects "this world could use X" findings as typed,
  gated work items and runs them through the task queue. Under **New improvement → Generate
  missing assets → Clothing images**, fill missing images for the world's clothing items
  (`outfit_piece`), including references to deleted files. Existing images and the cross-world
  shared library stay untouched; one-shot and standing runs use the normal `item` image routing.
  The figure pipeline adds six idle-time types, each showing its hub-job cost before start
  (load waits, a refusal is final until you act in the Wardrobe or the 3D tab):
  - **Generate missing garment meshes** — own-mesh pieces and shoes that have no mesh yet.
  - **Refit stale fits (CPU)** — fits a version bump made stale; keeps running with media off.
  - **Rebuild stale outfit models** — outfit models built on an older base body or body detail.
  - **Generate hair meshes** — HairDeck characters with a hair description but no hair mesh.
  - **Rebuild base bodies made with older prompts** — the base views and base model of a character
    whose base predates the current prompts (e.g. a bald base under the hair method *From the body
    mesh*); its outfit models then turn stale.
  - **Clean up orphaned derived files** — the artefact collector's dry run with sizes, then the cleanup (CPU only).
- **Content marketplace:** install content and skill packages from one or more configured catalogs
  (each cached per world, optional auth token) — with a thumbnail and the pack's facts (size,
  variants, rooms, identity …) before you install. A catalog is a Git repository whose RELEASES hold
  the packs (no git history for binaries): **Publish** on any character, item, location, prop, rule
  or states block uploads it there, the Props tab publishes a whole selection at once, and
  `scripts/marketplace_publish.py` publishes a ready-made skill package ZIP. A GitHub catalog must be
  public; a private one lives on Forgejo with a token. **Installed skill packages** are listed in
  the same tab and can be removed again — installing runs code, so it asks for an explicit
  confirmation; removing deletes the folder under `plugins/installed/` and reloads the skills.

### Platform
- **Plugin system:** every skill is a self-contained package under the top-level `plugins/`
  directory (a folder with `plugin.yaml` plus code, LLM templates, config schema, character-template
  fragments, body slots). The core never names a skill — capabilities are wired through hooks,
  intents, tool flags and `requires`/`conflicts`. Deleting a package's folder removes exactly that
  feature, down to its buttons in both clients. Marketplace installs land in `plugins/installed/`.
  **NSFW packages ship separately** and are never part of this repository.
- **Auth & multi-user:** session cookies, bcrypt hashes, admin/user roles, per-user access lists for
  characters, capped uploads and a per-user limit on concurrent GPU jobs. Everyone can change their
  own password (`POST /auth/password`) — players in `/play` under **Avatar settings → Preferences →
  Password**, admins under `/admin/users` → **Change my password**. A change ends every OTHER
  session of that account and keeps the one doing it; an admin password reset under `/admin/users`
  signs the target out everywhere.
  Sessions slide by 24 hours by default, or 30 days with **Stay signed in** (checked by default on the 3D client's login form).
- **Logging & monitoring:** LLM call log (`/logs/llm`), image-prompt log (`/logs/image-prompts`),
  LLM stats, dashboard, `GET /health`, and a task queue inspectable from the CLI.
- **i18n:** all UI strings are English at the source; the player UI, the Game-Admin and the strings
  the server hands them are translated through `t()`, with the maps in
  `shared/languages/<lang>.json` (currently German). The Python-rendered admin pages
  (`/admin/*`, `/logs/*`, `/dashboard`) and the config schema are **English-only** and have no
  translation layer — `scripts/smoke_i18n_orphans.py` keeps keys for them out of the maps.

---

## Installation

Tested on **Ubuntu 24.04** (e.g. a Proxmox LXC container). Python **3.11+** required; the Docker
image is built on Python 3.13.

### 1. Prerequisites

At minimum you need **one LLM provider**. Everything else is optional and only needed for the
corresponding feature.

| Purpose            | Options                                                                       |
|--------------------|------------------------------------------------------------------------------|
| **LLM (required)** | Ollama · any OpenAI-compatible API (LocalAI, vLLM, llama-swap, …) · Anthropic |
| Image generation   | Stable Diffusion WebUI (A1111/Forge, run with `--listen --api`) · CivitAI · Together.ai · LocalAI · `openai_chat` · `openai_diffusion` |
| Video generation   | `openai_video` · `localai_video` · `together_video` · `civitai_video`         |
| 3D meshes          | `openai_mesh` (an image-to-3D gateway)                                        |
| Text-to-speech     | XTTS v2 · F5-TTS · Magpie (Riva)                                              |
| Web search         | SearX / SearXNG                                                               |

System packages:
```bash
apt update
apt install -y git python3-venv build-essential python3-dev ffmpeg
```

### 2. Clone
```bash
git clone https://github.com/KaletoAI/anima-verse.git
cd anima-verse
```

### 3. Virtual environment
```bash
python3 -m venv .venv

# Linux/Mac (bash/zsh):
source .venv/bin/activate

# fish shell:
source .venv/bin/activate.fish

# Windows:
.venv\Scripts\activate
```
> You do not have to activate the venv to run things — you can always call the interpreter
> directly (`./.venv/bin/python …`, `./.venv/bin/pip …`).

### 4. Install dependencies
```bash
pip install -e .
```

Security upgrades keep Pillow, background removal and embeddings compatible: the current
minimums are Pillow 13.0.0, rembg 2.0.86 and fastembed 0.9.1. Upgrade them together through
`pyproject.toml`; forcing Pillow alone with `pip install --no-deps` can leave incompatible older consumers.
TLS/network security minimums are declared there as well. JavaScript dependencies are installed
from the repository root; keep the workspace manifests, security overrides and `package-lock.json`
together when updating Vite or its transitive dependencies.

### 5. Download models
The large model binaries are not committed to the repo. Fetch them **after** installing
dependencies:
```bash
./fetch_models.sh
```
This downloads `u2net.onnx` (background removal for outfit previews and world/map images) and the
built-in embedding model `BAAI/bge-small-en-v1.5` (pose matching, via `fastembed`). The script is
idempotent and verifies checksums. The embedding model otherwise auto-downloads on first use, so
this step is optional — but it makes the first run offline-capable and predictable.

### Docker
See [`docker/README.md`](docker/README.md) for container deployment.

### Updating
```bash
git pull origin main
source .venv/bin/activate          # bash/zsh
# source .venv/bin/activate.fish   # fish shell
pip install -e .
```

---

## Running the server

```bash
chmod 755 start.sh        # first time only

./start.sh                  # storage: ./worlds/demo — the bundled demo world Hollerbrunn
./start.sh --world NAME     # open or create worlds/NAME — e.g. --world demo
./start.sh --storage /path  # use an arbitrary storage directory

./start.sh --stop | --restart | --status
./start.sh --help
```

Players connect with the native client (`native/`); the server alone serves the API, Game-Admin and the
admin pages.

| Port  | What                                             |
|-------|--------------------------------------------------|
| 8000  | the backend: `/play`, `/game-admin`, `/admin/*`   |
| 5184  | the HUD page alone (`npm run dev:hud`)            |
| 5173  | the Vite dev server for the React SPA            |

Logs live in `logs/`: `logs/main.log` (server, rotated into `logs/archive/` on restart),
`logs/llm_calls.jsonl`, `logs/image_prompts.jsonl` and `logs/tool_calls.jsonl`.

Once running, open `http://<host>:8000/` — it redirects to the Player UI at `/play`.

### First login

Every route needs a session. A world that has no users yet gets a bootstrap admin on first start:
the server creates the user `admin` with a **random** password and logs it **once** at WARNING
level.

```bash
grep "BOOTSTRAP ADMIN" logs/main.log
# === BOOTSTRAP ADMIN CREATED === username='admin' password='…' — shown ONCE, log in and change it. ===
```

The password is stored only as a bcrypt hash and is never printed again, so pick it up before you do
anything else. Log in on the form that `/play` shows, then open `/admin/users` and change it in the
**Change my password** block (current + new + repeat) — the same page adds further users. Changing a
password signs out every other session of that account; the one you are using stays. Players without
admin rights find the same form in `/play` under **Avatar settings → Preferences → Password**.
No line at all means the world already has users.

### Frontend development

The repository is an npm workspace root (`frontend`, `hud`, `packages/*`) — one `npm install`
at the top covers all of them. The React app is committed pre-built under `static/game_admin/`, so a
source checkout runs without Node at all.

```bash
npm install                  # once, from the repository root

npm run dev:admin            # Vite dev server on :5173 (= npm run dev -w frontend)
npm run build:admin          # tsc -b && vite build → static/game_admin/
npm run dev:hud              # HUD page alone on :5184
npm run build:hud            # tsc --noEmit && vite build → static/hud/
npm run build                # frontend and hud

npm run lint -w frontend     # the only lint script; covers frontend/ and packages/*/src
ANIMA_API=http://<host>:8000 npm run dev -w hud        # against a backend elsewhere
```

See [`frontend/README.md`](frontend/README.md) and [`packages/README.md`](packages/README.md) for
the details of each workspace.

---

## Worlds & storage

Each **world** is a self-contained directory under `worlds/`. Multiple worlds can co-exist and are
selected at startup with `--world NAME`. All structured data lives in **two SQLite databases per
world**:

- `world.db` — users, characters and their runtime state, locations/rooms, items, inventory,
  outfits, memories, knowledge, relationships, mood/state history, summaries, notifications, events,
  scheduler jobs/logs, quests, parties, perceptions and chat messages, …
- `task_queue.db` — the persistent task queue (image/video/mesh generation, LLM jobs, animations).

World data is **DB-only** — there are no JSON mirrors or backups on disk. Everything else under a
world directory is configuration or binary content, created on demand:

```
instance/                   # installation-wide server settings (gitignored)
  config.json               # instance overrides: providers, routing, media backends, TTS, …
  secrets.json              # instance API keys / passwords (gitignored, overlaid at load)
worlds/{world}/
  world.db                  # primary data store (see above)
  task_queue.db             # persistent task queue
  config.json               # world-scope settings only (chat/NPC/story tuning, calendar, image styles)
  secrets.json              # world-scope secrets only (gitignored, overlaid at load)
  world_setup.json          # optional per-world briefing injected into prompts
  knowledge/                # source files for the knowledge-extraction skill
  characters/{Name}/        # per-character galleries, generated images, outfits, soul/, 3D models
  items/{item_id}/          # item images
  props/                    # prop source images and variants
  locations/{id}/model3d/   # per-location building meshes
  world_gallery/            # generated location / room backgrounds
  events/                   # event images
  scene_render/             # rendered scene shots
  instagram/                # per-character Instagram posts
  stories/                  # rendered story scene stills
  chat_uploads/             # user-uploaded chat images
  ui/                       # per-world UI assets (e.g. the messaging frame)
  build_export/             # copy of what was built (see docs/world-variants.md), once an admin wrote one
  variant.json, .variant/   # only in a variant: the world it follows; staged and replaced files, database backups
  tmp/                      # temporary files (TTS audio, story stills, …)
  .cache/                   # thumbnails, marketplace catalog caches + pack thumbnails (disposable)
```

Both config layers store only deviations from the shipped default. LLM template overrides
are stored in the world database (`llm_template_overrides`), not in the shared template tree.

Cross-world, read-only resources shared by every world live under `shared/`: character / expression /
pose / soul templates, the LLM prompt templates, the item catalog, surface textures, the animation
clip library and reference rig, language files, and the prompt specifications of the building
assistant (`layout`) and the temporary NPCs (`npc_character`). **Model capabilities are deliberately outside the worlds** —
`shared/config/model_capabilities.json` describes a model plus its hardware, not a world, and is
tracked in git. Model binaries fetched by `fetch_models.sh` live under `models/` (gitignored), as do
`voices/`, `exports/` and `storage/`.

The bundled demo world is **Hollerbrunn** (`worlds/demo`), a small SFW village with 22 places
(houses with interiors, market square, spring, pond and mill), nine fully built 3D characters
plus a cat, and about 150 props. It ships with its `world.db` and every asset it uses, so a fresh
clone runs it without any generation backend. Its build scripts lie in `worlds/demo/source/`.
Pass `--world <name>` to begin another world from a clean slate — the directory is created on
first start.

**Game-Admin → Setup → Packages → Enabled packages** selects the packages used by each world.
`packages.enabled` in the world's `config.json` is a comma-separated allowlist of exact package
IDs; empty means **no packages**.
Packages and their dependencies must each be explicitly enabled. Other installed packages contribute
no skills, character fields, prompts or startup hooks. Changes take effect on the next server start,
not a skill reload; installation itself does not activate a package.

---

## Getting started

### 1. Instance — configure your backends

`./start.sh --instance ./instance --world demo` selects the installation's config directory;
otherwise `INSTANCE_DIR` is used, then `./instance`. Server settings live in `instance/config.json`
and sensitive values in its `secrets.json`. Configure them at **`/admin/settings`**.

A fresh instance ships two example providers (`config._DEFAULT_PROVIDERS`): **`ollama-local`** at
`http://localhost:11434/v1` and **`openai-compatible-local`** at `http://localhost:8080/v1`.
Adapt or replace them under **LLM Providers**. Editing any entry makes the whole list the instance's
own; an explicit empty `[]` stays empty and shows “No LLM provider configured”. If no local server
is running, startup logs a failed availability check per entry; an unserved localhost port normally
returns “connection refused” immediately.

Fields and whole lists show **Default (GitHub)** or **Instance**; entries of a list share
the list's origin. **Reset to default** removes an override;
**Only my overrides** filters the page and **Shipped defaults** displays the delivered values.
The instance API exposes `/admin/settings/raw`, `/admin/settings/schema`,
`/admin/settings/origin`, `/admin/settings/shipped-defaults` and `/admin/settings/save`
(save body: `{values, resets}`).
Tools and agents switch media only through `POST /admin/settings/media-switch`; `/admin/settings/save` replaces the whole instance layer and is for the settings page.

Every settings save must send the `base_revision` it loaded (`X-Config-Revision` of `GET /admin/settings/raw`, `revision` of `GET /admin/world-settings`); a save based on a version that has changed in the same place since then is refused with 409 `stale`.
Each changed layer keeps its latest 50 backups in `<layer>/.config-history/`; inspect them with `./.venv/bin/python scripts/config_history.py list` or `diff <stamp>` (use `--layer <dir>` for another layer). Restore only with the server stopped: `./.venv/bin/python scripts/config_history.py restore <stamp>` (default: `<repo>/instance`).

For old worlds carrying server settings, stop the server before migrating. Prefer the exact
command printed by the startup refusal: it includes the selected instance path and, when needed,
the custom worlds directory. For example:

```bash
./.venv/bin/python scripts/migrate_instance_config.py --from <world> --instance <instance-dir> --worlds-dir <worlds-dir>
```

`--instance <instance-dir>` defaults to `<repo>/instance`; `--worlds-dir <worlds-dir>` defaults to `<repo>/worlds`.
The tool takes instance settings from the chosen `--from <world>` world and removes instance settings
from **every eligible world** under `--worlds-dir <worlds-dir>` (subdirectories with `config.json`; symlinks
and directories resolving outside that root are skipped unless the migration option `scripts/migrate_instance_config.py --follow-symlinks` is given).
Before writing, it makes byte-identical backups of the world config/secrets files and any existing
instance config/secrets files. Use `scripts/migrate_instance_config.py --from <world> --dry-run` with the same path options to inspect the report without writing files or backups.

### 2. World — configure the simulation

World settings live in `worlds/<world>/config.json` and are edited in **Game-Admin → Setup**.
Its sub-tabs follow the schema's `world_group` and include the image styles editor.
`GET /admin/world-settings` loads the world settings; `PUT /admin/world-settings` saves
`{values, resets}` for the world layer only.

The quickest start is the **bundled `demo` world Hollerbrunn**:

1. `./start.sh` (same as `./start.sh --world demo`) boots it as-is.
2. `grep "BOOTSTRAP ADMIN" logs/main.log` shows the admin password (see *First login*).
3. Log in at `http://<host>:8000/`; the world, its characters and their 3D models are already built.
4. For chat and NPC behaviour, point the instance at an LLM backend under `/admin/settings`. To build your own world from zero instead,
the full step-by-step walk-through (create a world, configure providers, build characters, the map,
rules, chat mode, …) lives in
**[docs/getting-started-new-world.md](docs/getting-started-new-world.md)**.

Either way, the part most people get stuck on first is a **working LLM (and image) backend**. Two
setups that work out of the box:

### Option A — LocalAI (self-hosted, OpenAI-compatible)

[LocalAI](https://localai.io) serves chat, vision and image models behind one OpenAI-compatible
endpoint, so it slots straight into Anima Verse as a normal `openai` provider. A suggested instance configuration:

- **One LLM provider** `LocalAI`, type `openai`, `api_base = http://<host>:8080/v1`, no API key.
  Then split the routing across two LLM entries:
  - a **chat / RP** model (e.g. `rocinante-12b-v1.1`) for `chat_stream`, `story_stream`,
    `storyteller` and `thought` — the `npc_*` tasks follow it automatically;
  - a small **vision-capable** model (e.g. `qwen3-vl-4b`) for everything else — `intent`,
    `extraction`, `extraction_chat_state`, `spell_detect`, `image_prompt`, `image_recognition`,
    `consolidation`, `relationship_summary`, `translation`, `instagram_caption`, the random-event
    and generation helpers. One model that can both reason over tools *and* see images keeps the
    utility and vision tasks on a single endpoint.
- **Embeddings: built-in.** Set the embedding backend to *Internal* — Anima Verse runs a small ONNX
  model on CPU, so LocalAI needs no embeddings model.
- **Image generation:** add backends of type **`openai_diffusion`** (LocalAI's
  `/v1/images/generations`). `API URL = http://<host>:8080` (no `/v1`), API key empty, `Model` e.g.
  `Z-Image-Turbo` or `flux.2-klein-4b`; set `image_family` to `natural` (Flux) or `keywords`
  (Z-Image/SD). LoRAs go into the prompt as `<lora:name:weight>` and are managed in the **LoRA
  library** (enter them by hand, or set a LoRA query URL on the backend to fetch the list).
- **Mind the model's resolution ceiling.** Small distilled diffusion models are picky —
  `flux.2-klein-4b` only rendered small square sizes here (512² / 768²; 1024² and portrait sizes
  returned HTTP 500). Set the use-case / backend dimensions to a size the model actually serves.
- **Single GPU?** Chat and image share the card. Enable LocalAI's **watchdog** (Idle 2m, Busy Check
  2m, Memory Reclaimer) so it reclaims VRAM between requests instead of OOM-ing. To also stop Anima
  Verse from dispatching a chat and an image gen at the same time, give the LLM provider and the
  image backend the **same `serialize_group`** — same group = one call at a time on that GPU.

See **[docker/DEPLOYMENT.md](docker/DEPLOYMENT.md)** for a full reproducible LocalAI-backed
deployment (incl. the watchdog and a Proxmox-LXC note).

### Option B — a hosted OpenAI-compatible cloud

Any OpenAI-compatible endpoint works the same way; a flat-rate cloud such as
[Infermatic](https://infermatic.ai) (`api_base = https://api.totalgpt.ai`, API key from the account)
runs this comfortably on its cheapest plan. The split that works there is three LLM entries:

| Tasks | Kind of model | temp |
|---|---|---|
| `chat_stream`, `story_stream`, `storyteller`, `thought` | a 70B-class **RP fine-tune** | 0.7 |
| `intent`, `spell_detect`, `extraction`, `extraction_chat_state`, `consolidation`, `relationship_summary`, `random_event`, `secret_generation`, `outfit_generation`, `image_prompt`, `translation`, `intro_memory` | a **tool / reasoning** model | 0.1 |
| `image_recognition`, `instagram_caption` | a **vision** model | 0.3 |

Drive the RP model in **`rp_first`** chat mode, with the tool model behind the Tool LLM. Embeddings
(`pose_embedding`) run best built-in (*Internal*), so the cloud needs no embeddings model.

**Image generation is separate** — a text cloud covers only the LLM side. Without a local GPU, two
cheap hosted options are **[Together.ai](https://www.together.ai)** (backend type `together`,
Flux/SD models) and **[Civitai](https://civitai.com)** (backend type `civitai`, a large model + LoRA
catalogue, pay-per-image).

---

## Admin & monitoring surfaces

Everything is managed from two surfaces — no config-file editing needed:

| Surface          | URL               | What lives there                                                              |
|------------------|-------------------|------------------------------------------------------------------------------|
| **Game Admin**   | `/game-admin`     | Characters, locations/rooms, map, terrain, props, items, rules, states, events, scheduler, poses, improvements, marketplace, world-dev — the React management UI. |
| **Server Admin** | `/admin/settings` | Providers & LLM routing, media backends, TTS, users & roles, model capabilities, prompt templates, agent loop, plus LLM stats and the call/image logs — the cross-linked server-side config & monitoring pages. |

**Compare LLM responses:** In Server Admin → **LLM Log** (`/logs/llm`), expand a
request and use **Replay with another model**. Choose a configured provider and a
model (suggested or entered manually), then set temperature, max output tokens,
and optionally top p / frequency penalty. Original logged sampling values are
pre-filled where available; blank optional values use the provider default.
**Run replay** sends the recorded system/user prompts and conversation history
through the selected provider's queue, without executing response tools or
changing game state. Each replay appends a persistent response under the original,
with provider, model, parameters, timing, token usage and any provider error.
Open **Full metadata** for the complete record. Model/provider/error filters also
find matching comparisons while keeping the original request visible.

New queued calls retain their exact request messages, including multimodal inputs.
Historical streaming requests and unambiguous single-user queue requests can also
be replayed; incomplete or ambiguous old records show why replay is unavailable.
An unavailable provider fails explicitly rather than switching to another one.
For OpenAI-compatible providers, a max output of `0` leaves the budget to the
provider; Anthropic requires a positive limit and supports only temperature
(`0`–`1`) among these sampling controls.

The task queue can also be inspected **without the server** — `queue_cli.py` reads the SQLite DB
directly:

```bash
python queue_cli.py list       # pending tasks (-q QUEUE, -s STATUS)
python queue_cli.py info   <task_id>
python queue_cli.py cancel <task_id>
python queue_cli.py retry  <task_id>
python queue_cli.py move   <task_id> <queue>
python queue_cli.py priority <task_id> <int>
python queue_cli.py pause  <queue>
python queue_cli.py resume <queue>
python queue_cli.py clear      # old completed/failed (--hours, --status)
python queue_cli.py stats
```

It is the one place that still reads a root `.env` (the key `TASK_QUEUE_DB`); without that key it
takes `$STORAGE_DIR/task_queue.db`, and with neither it says so instead of guessing a world —
`STORAGE_DIR=worlds/<world> python queue_cli.py stats`. Do not query a
world's databases while the server is running — SQLite locks; the `logs/*.jsonl` files are always
free to read.

---

## Checks

There is no pytest suite. Checks are standalone scripts under `scripts/`, each with a `Usage:`
docstring, each running without the server and mostly without a world DB:

```bash
./.venv/bin/python scripts/test_llm_tools.py       # LLM tool-calling
./.venv/bin/python scripts/smoke_journey_v2.py     # journey math on the metre map
./.venv/bin/python scripts/smoke_scene_recipe.py   # scene geometry against the payload spec
./.venv/bin/python scripts/smoke_influence_chat.py # trusted sources, modifiers and real commits
./.venv/bin/python scripts/smoke_influence_privacy.py # player/admin history, export and phone attachment
ls scripts/smoke_*.py                              # the rest (200+)
```

A check derives its expected numbers **by hand from the specification, in its docstring** — a script
that only records the current output proves nothing.

**A script that touches world data must name its world.** There is no default: `app/core/paths.py`
resolves the storage root from an explicit `paths.init(<dir>)` argument, else `STORAGE_DIR`, and
raises otherwise. A check therefore points `paths.init()` at a throwaway temp directory before it
imports anything that opens a database, and a tool meant for a real world gets `STORAGE_DIR=worlds/<name>`
(`scripts/smoke_scripts_storage_lint.py` guards the rule). The default `worlds/demo` lives in
`start.sh` and `docker/docker-entrypoint.sh` — the places that start the server — not in the code.

---

## Documentation

- **[`docs/admin-ui-guide.md`](docs/admin-ui-guide.md)** — layout, components and visual checks for new admin UI.

- **[`docs/getting-started-new-world.md`](docs/getting-started-new-world.md)** — full step-by-step
  walk-through for setting up a fresh world from zero.
- **[`docs/config-defaults.md`](docs/config-defaults.md)** — every configuration key with its
  default.
- **[`docs/llm-task-mapping.md`](docs/llm-task-mapping.md)** / **[`docs/llm-templates.md`](docs/llm-templates.md)**
  — what each LLM task is for and which template it renders.
- **[`docs/movement-model-and-skills.md`](docs/movement-model-and-skills.md)** — journeys, places and
  the movement skills.
- **[`docs/npc-slots.md`](docs/npc-slots.md)** — authoring automatic NPCs: slots on locations and
  painted areas, home areas, time windows, and the `npc.*` settings that bound them.
- **[`docs/room-conversation.md`](docs/room-conversation.md)** — who answers a line in a room:
  addressees, the single bystander the server picks, derived conversation pairs and the
  `chat.chattiness` / per-location chattiness settings.
- **[`docs/quests.md`](docs/quests.md)** — the quest system: templates, roles and runs, the expression and
  parameter shapes, the type contract for packages, signals and the tick, the player's quest book payload.
- **[`docs/plugins.md`](docs/plugins.md)** / **[`docs/skill-core-api.md`](docs/skill-core-api.md)** —
  the plugin manifest reference and the callable core API a package may use.
- **[`docs/hub-job-resume.md`](docs/hub-job-resume.md)** — how long AI-hub jobs survive a restart:
  operation records, who resumes, lost jobs and the submission gap.
- **[`docs/world-variants.md`](docs/world-variants.md)** — a second world that follows a first one and
  keeps its own changes and play: create, start, sync, undo, backup, limits; and the build export it reads.
- **[`docs/gpu-compute.md`](docs/gpu-compute.md)** — local compute jobs (the hair drape) on the GPU with a
  CPU fallback: device choice, the `render` group, the GPU job limit and the CPU thread budget.
- **[`docs/schnittstellen-3d.md`](docs/schnittstellen-3d.md)** — the 3D payload contract that the
  server and both renderers agree on.
- **[`docker/DEPLOYMENT.md`](docker/DEPLOYMENT.md)** — reproducible Docker deployment against a
  self-hosted LocalAI backend (single-GPU watchdog, `serialize_group`, Proxmox-LXC note).
- **[`CONTRIBUTING.md`](CONTRIBUTING.md)** — how to work in this repository.

---

## Status & disclaimers

**Alpha — vibe-coded experiment.** This project is an experiment in how far one can push a small
LLM-driven game / character simulator built with massive AI assistance ("vibe coding") rather than
a traditional engineering process. Most of the code was written interactively with an LLM in the
loop. **It has so far only been tested by a single person on a single setup.** Expect rough edges,
inconsistent error handling, undocumented assumptions about your hardware/providers, and breaking
changes between commits. Bug reports and patches are welcome — production use is not.

**Adult / NSFW content.** Anima Verse is a generic creative-writing and character-simulation
framework. The bundled demo world, character templates and image-analysis prompt are SFW. However,
the system was designed flexibly: a user can author their own NSFW character templates, prompt the
LLM into adult content, point the image-generation backends at adult-tuned models, etc. Whether the
framework is used for entirely innocuous storytelling or for explicit content is a choice made by
each user when configuring their own setup. The author does not provide adult content with this
project, and is not responsible for content users produce while running it. Users are responsible
for complying with local laws and with the acceptable-use policies of any third-party services
(LLM providers, image-generation APIs) they configure.

---

## License

Source-available, non-commercial, no public derivatives. See [`LICENSE`](LICENSE) for the binding
text — this section is a non-binding summary.

**Allowed:**
- Personal, educational and research use
- Local modifications for your own use
- Pull requests back to the upstream repository (your contribution becomes part of the project under
  the same license)

**Not allowed (without written permission):**
- Any commercial use (business, SaaS, paid service, revenue-generating product, or for-profit
  internal use)
- Publishing or distributing modified versions (no public forks / repackaged copies / hosted
  derivatives)
- Selling the Software or any derivative work

**Not Open Source.** This is *source available*, not OSI-approved Open Source. If the terms above
don't fit your use case, [contact me](#commercial-use--separate-licensing) for a separate license.

**No Warranty.** The Software is provided "as is" without any warranty. The author is not liable for
any damages or for content users generate while running the Software.

---

### Commercial use / separate licensing

For commercial deployment, hosted derivatives or open-source redistribution, contact:
github.com.discern001@passfwd.com
