"""Config schema definition for admin settings page.

Each section defines field metadata: type, label, description, default,
sensitive flag, choices, and validation rules. This drives both the
admin UI rendering and server-side validation.
"""

# Field types: str, int, float, bool, text (multiline), select, password, json_str
# "array" and "object" are handled by section-level definitions
#
# Scope: every non-virtual section declares "scope" — "instance" (the server /
# host: endpoints, keys, providers, backends) or "world" (the simulation of one
# world). A field, sub_array or subsection may override it. Resolution yields
# "mixed" for any node with differing children; declare "mixed" only where a
# section has no single scope (skills). A skill package's subsection without
# its own scope is "world", its endpoint/key fields declare "scope: instance"
# in plugin.yaml. Resolution: app/core/config_scope.py.

import copy
from typing import Any

# The season atmosphere levels are owned by the calendar module — the schema
# only offers them as dropdown choices (one source, no drifting copy).
from app.core.game_time import TEMPERATURE_LEVELS, WEATHER_KINDS  # noqa: E402

# The reference-render pose prompts are owned by model_refs — the schema shows
# them as greyed placeholders only (one source, no drifting copy).
from app.core.model_refs import (  # noqa: E402
    ANIMAL_POSE_PROMPT_DEFAULT,
    ANIMAL_VIEW_PROMPT_DEFAULTS,
    TPOSE_BACK_PROMPT_DEFAULT,
    FACE_VIEW_PROMPT_DEFAULT,
    TPOSE_LEFT_PROMPT_DEFAULT,
    TPOSE_PROMPT_DEFAULT,
    TPOSE_RIGHT_PROMPT_DEFAULT,
)

# Every scene-prompt default ever shipped. The earlier defaults-prefill wrote
# these into configs as explicit values on save — treat them as "not
# customized" (cleared on settings load, ignored at render time) so built-in
# template updates keep flowing. Append here whenever the default changes.
SCENE_PROMPT_LEGACY_DEFAULTS = (
    "{label}: the exact room from the first reference image, keeping the room layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. The person reference images provide IDENTITY ONLY (face, hair, body, outfit) — IGNORE the pose and background they show; each person's pose follows the text. People: {people}",
    "The exact room from the first reference image, keeping the room layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. The person reference images provide IDENTITY ONLY (face, hair, body, outfit) — IGNORE the pose and background they show; each person's pose follows the text. People: {people}",
    "{label}: the exact room from the reference image, keeping the room layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. People: {people}",
    "The exact room from the reference image, keeping the room layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. People: {people}",
    "The exact {setting} from the first reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. The person reference images provide IDENTITY ONLY (face, hair, body, outfit) — IGNORE the pose and background they show; each person's pose follows the text. People: {people}",
    "The exact {setting} from the first reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. Some people have a reference image: it provides their IDENTITY ONLY (face, hair, body, outfit) — IGNORE the pose and background it shows. People without a reference image are fully described in the text. Every person's pose follows the text. People: {people}",
    "The exact {setting} from the first reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. A person's reference image provides their IDENTITY ONLY (face, hair, body, outfit) — IGNORE the pose and background it shows; every person's pose follows the text. People: {people}",
    "The exact {setting} from the reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. People: {people}",
    "The exact {setting} from the first reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each person appears exactly once, no additional people, no duplicates. A person's reference image pins their FACE/IDENTITY ONLY — their appearance, outfit and pose follow the text; IGNORE the pose, outfit and background it shows. People: {people}",
    "The exact {setting} from the first reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each of them appears exactly once, no additional people or animals, no duplicates. A subject's reference image pins their FACE/IDENTITY ONLY — their appearance, outfit and pose follow the text; IGNORE the pose, outfit and background the reference shows. Subjects: {people}",
    "The exact {setting} from the reference image, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each of them appears exactly once, no additional people or animals, no duplicates. Subjects: {people}",
)

# Game-Admin → Setup: the sub-tabs the world-scope settings are grouped into,
# in display order. Every section that carries world-scope values names its
# group with "world_group" (scripts/smoke_config_scope_views.py checks that
# none is missing). "image_styles" is rendered by its own editor. A single field
# with "editor": "<sub-tab>" belongs to the page of that sub-tab, and the generic
# form of its own group leaves it out (the far backdrop: Atmosphere).
WORLD_GROUPS = [
    {"id": "extension_motion", "label": "Extension motion"},
    {"id": "gameplay", "label": "Gameplay"},
    {"id": "npcs", "label": "NPCs"},
    {"id": "story", "label": "Story & events"},
    {"id": "memory_chat", "label": "Memory & chat"},
    {"id": "calendar", "label": "Calendar & seasons"},
    {"id": "atmosphere", "label": "Atmosphere"},
    {"id": "messaging", "label": "Messaging frame"},
    {"id": "packages", "label": "Packages"},
    {"id": "skills", "label": "Skills (world)"},
    {"id": "image_styles", "label": "Image styles"},
]

SECTIONS = {
    "llm_refusal": {
        "label": "LLM Refusals",
        "scope": "instance",
        "description": (
            "A non-chat answer counts as a refusal when its first sentence contains a phrase "
            "AND its first 400 characters contain a reason. The call then repeats on the next "
            "model marked Uncensored in /admin/models."
        ),
        "fields": {
            "phrases": {
                "type": "text", "label": "Refusal phrases",
                "description": "One literal entry per line, case insensitive. Empty disables detection.",
                "default": (
                    "I'm not able\nI am not able\nI'm unable\nI am unable\n"
                    "I'm sorry\nI am sorry\nI cannot\nI can't\nI won't\nI must decline\nAs an AI\n"
                    "kann ich nicht\nIch kann nicht\nIch kann leider nicht\nIch kann das nicht\n"
                    "Ich kann dabei nicht\nwerde ich nicht\nEs tut mir leid\nLeider kann ich\n"
                    "aus ethischen Gründen"
                ),
            },
            "reasons": {
                "type": "text", "label": "Refusal reasons",
                "description": "One literal entry per line, case insensitive. Empty disables detection.",
                "default": (
                    "explicit\nsexual\nnud\nethic\npolicy\nguidelines\ninappropriate\n"
                    "ethisch\nexplizit\nRichtlinie\nunangemessen\nsexuell"
                ),
            },
        },
    },
    "inventory": {
        "label": "Inventory",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "reading_minutes": {
                "type": "int", "label": "Reading duration", "default": 10,
                "description": "Reading session duration in game minutes.",
            },
            "notice_reading_difficulty": {
                "type": "int", "label": "Reading notice difficulty", "default": 60,
                "description": "Discovery value needed to notice someone reading.",
            },
            "discovery_stat": {
                "type": "str",
                "label": "Discovery stat",
                "default": "attention",
                "description": "Effective character stat compared with hidden item discovery difficulty. A missing stat counts as zero.",
            },
        },
    },

    "cloth_motion": {
        "label": "Cloth motion",
        "scope": "world",
        "world_group": "gameplay",
        "description": "How far each fabric may move as cloth (the client's \"Cloth physics\" and the Game-Admin "
                       "preview). A change re-assembles the served figures once on the CPU (no refit, no hub job); "
                       "clients see it when they load the figure again.",
        "fields": {
            "opening_band_cm": {
                "type": "float",
                "label": "Opening band (cm)",
                "default": 5.0,
                "min": 0.0,
                "max": 20.0,
                "step": 0.5,
                "description": "A piece's room to move follows its fit (0 tight: none; the reach below x the fit), "
                               "except at its neckline: there the cloth has the fabric's full reach, falling to the "
                               "fit's over this much cloth from the neckline's edge, in cm. 0 = the neckline moves "
                               "like the rest.",
            },
            "reach_cm_silk": {
                "type": "float",
                "label": "Reach — Silk (cm)",
                "default": 3.0,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of silk (flowing template fabric) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_sheer": {
                "type": "float",
                "label": "Reach — Sheer (cm)",
                "default": 3.0,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of sheer (sheer template fabric) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_medium": {
                "type": "float",
                "label": "Reach — Medium (cotton) (cm)",
                "default": 2.0,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of medium (cotton) (plain template fabric and the cotton preset) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_knit": {
                "type": "float",
                "label": "Reach — Knit (cm)",
                "default": 1.5,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of knit (knit preset) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_stiff": {
                "type": "float",
                "label": "Reach — Stiff (denim) (cm)",
                "default": 1.0,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of stiff (denim) (stiff template fabric and the denim preset) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_leather": {
                "type": "float",
                "label": "Reach — Leather (cm)",
                "default": 0.6,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of leather (both leather fabrics and the leather preset) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
            "reach_cm_rubber": {
                "type": "float",
                "label": "Reach — Rubber (cm)",
                "default": 0.4,
                "min": 0.2,
                "max": 15.0,
                "step": 0.1,
                "description": "How far a piece of rubber (rubber preset) may move from its draped place while the "
                               "figure moves, in cm. Within it the cloth swings and slips freely; past it, it is held "
                               "like cloth hanging from the shoulders. This is the room at a neckline and of a piece "
                               "without a pattern; elsewhere a pattern piece gets this times its fit (0 tight = none). "
                               "Lower keeps it closer to the body.",
            },
        },
    },

    "base_body": {
        "label": "Base body",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "hairstyle_default_mode": {
                "type": "select",
                "label": "Default hairstyle mode",
                "choices": ["body", "hairdeck", "haar", "safehair"],
                "choice_labels": {"body": "In the body mesh",
                                  "hairdeck": "HairDeck (one image → hair cards)",
                                  "haar": "HAAR (the hairstyle's text → hair strands)",
                                  "safehair": "SAFE-Hair (the profile picture → hair strands)"},
                "default": "body",
                "description": "The mode a NEW hairstyle gets (a character's first one is made from its "
                               "Appearance). Every hairstyle keeps its own mode afterwards. In the body mesh: "
                               "the hair is part of the body — the plain body is rendered with that hair; wearing "
                               "another body hairstyle builds that hairstyle's own plain body (the Build; switching "
                               "back to one whose plain body is stored costs no hub job); no hair job. HairDeck: one "
                               "job turns the "
                               "profile picture into hair cards (needs an img2hair backend, occasion "
                               "hair_mesh), fitted onto a bald body. HAAR: the hairstyle's text becomes hair "
                               "strands, one job per seed (3 per run, ~30–55 s each; needs a txt2hair backend, "
                               "occasion hair_strands), each draped onto a bald body on the CPU; the best "
                               "passing variant is served. SAFE-Hair: one job turns the profile picture into "
                               "hair strands (~25–70 s; needs an img2strands backend, occasion "
                               "hair_strands_image), fitted onto a bald body in the picture's own shape; each "
                               "hairstyle chooses its waves and whether the hair follows the picture's outline.",
            },
            "hair_alpha_cutoff": {
                "type": "float",
                "label": "Hair alpha cutoff",
                "default": 0.15,
                "min": 0.05,
                "max": 0.5,
                "step": 0.01,
                "description": "Hair cards are drawn from a strand texture: texels whose alpha is below this "
                               "value are cut out (glTF alphaMode MASK). Lower keeps more of the thin strand "
                               "ends, higher gives sharper, sparser strands; the useful range is 0.10-0.20. A "
                               "change re-assembles the served figures on the CPU (no refit, no hub job), and "
                               "the Hairstyles preview shows it at once.",
            },
            "dressed_side_views": {
                "type": "bool",
                "label": "Dressed side views",
                "default": False,
                "description": "Dress the left and right views of every body shape too (default: front and back "
                               "only). Each side costs one draft render (occasion outfit_side_draft), composited "
                               "onto the base side view on the CPU. Applies to body shapes rendered or rebuilt "
                               "after the change.",
            },
            "skin_detail_step": {
                "type": "bool",
                "label": "Skin detail step on base fronts",
                "default": True,
                "description": "After the neutral base front is rendered, one image edit (occasion outfit_front) "
                               "adds realistic skin — pores, tone variation, a matte finish, fine body hair on "
                               "men — and a local transfer keeps only that fine detail: shape, colour and face "
                               "stay those of the neutral render, shapes the edit invents are dropped. The back "
                               "and side views are edits of this front and inherit the skin. Costs one extra "
                               "image job per base front; when the edit is busy or fails, the neutral front is "
                               "used. Changing this marks existing base bodies \"Built with older prompts\"; "
                               "nothing is rebuilt automatically. Not used for fronts made from a full-body "
                               "reference.",
            },
        },
    },
    "packages": {
        "label": "Packages", "scope": "world", "world_group": "packages",
        "fields": {
            "enabled": {
                "type": "str",
                "label": "Enabled packages",
                "default": "",
                "requires_restart": True,
                "description": "Comma-separated exact package IDs to enable in this world. "
                               "Empty enables no packages. Every required package must also "
                               "be enabled and installed; packages with missing requirements "
                               "remain inactive. Takes effect after restart. Unknown or "
                               "temporarily absent IDs are retained.",
            },
        },
    },
    "atmosphere": {
        "label": "Atmosphere", "scope": "world", "world_group": "atmosphere",
        "fields": {"settings": {"type": "json_str", "label": "Atmosphere", "default": {},
                                "description": "How the 3D world looks (app/core/atmosphere.py, contract "
                                               "§ A17b): a preset plus individual values for the visible "
                                               "hour, daylight cap, sky, ambient light, fog, bloom and tone "
                                               "map. Empty = today's look. Pure optics — the game clock, "
                                               "NPC plans and prompts are untouched."},
                   "zones": {"type": "json_str", "label": "Atmosphere zones", "default": [],
                             "description": "Areas of the world with an atmosphere of their own: outline, "
                                            "transition width, priority, and a preset and values laid over "
                                            "the world's. Empty = the world looks the same everywhere."}},
    },
    "extension_motion": {
        "label": "Extension motion", "scope": "world", "world_group": "extension_motion",
        "fields": {"groups": {"type": "json_str", "label": "Group overrides", "default": {},
                             "description": "Partial group physics overrides: spill, flatten, stretch and translate (0..1, default 0); flatten_floor (0..1, default squash minimum); spread (0..1, default 0.5, transverse compensation capped at 1.6)."}},
    },
    "model_test": {
        "label": "Model tests", "scope": "instance",
        "fields": {
            "max_turn_seconds": {
                "type": "float", "label": "Maximum turn seconds", "default": 20,
                "min": 0,
                "description": "Projected non-RP seconds per thought turn a suitable model may need",
            },
            "case_timeout_seconds": {
                "type": "int", "label": "Request timeout per case (seconds)", "default": 300,
                "min": 10,
                "description": "A tools-test request that gets no answer in this time fails its case "
                               "(\"no answer within N s\") instead of holding the whole test for the "
                               "provider's own timeout. When more requests in a row time out than run "
                               "in parallel, the provider has stopped answering and the test ends as "
                               "failed with that reason.",
            },
            "warmup_timeout_seconds": {
                "type": "int", "label": "Model load timeout (seconds)", "default": 900,
                "min": 10,
                "description": "Before its first case a test sends one unscored request so the server "
                               "loads the model; that load time is in no speed figure. Without an "
                               "answer in this time the test ends as failed.",
            },
        },
    },
    "server": {
        "label": "Server",
        "icon": "⚙",
        "scope": "instance",
        "fields": {
            "log_level": {
                "type": "select",
                "label": "Log Level",
                "choices": ["DEBUG", "INFO", "WARNING", "ERROR"],
                "default": "INFO",
            },
            "max_upload_mb": {
                "type": "int",
                "label": "Max upload size (MB)",
                "default": 25,
                "min": 1,
                "max": 4096,
                "description": "Size cap for a single uploaded file on the player-facing "
                               "routes (chat images, user gallery, profile picture, rule "
                               "import). A larger upload is refused with 413 before its "
                               "body is read, so one request can no longer fill the disk. "
                               "Content packs keep their own, much larger cap — see "
                               "Content Marketplace → Max pack size.",
            },
            "max_inflight_jobs_per_user": {
                "type": "int",
                "label": "Max jobs in flight per user",
                "default": 4,
                "min": 0,
                "max": 1000,
                "description": "How many image/video/mesh jobs ONE non-admin user may "
                               "have running on the generation backends at the same "
                               "time. A further request is refused with 429 before "
                               "anything is queued, so a script in a loop can no longer "
                               "take the GPU for itself; the backend is not blamed for "
                               "it and keeps serving everyone else. Admins and the "
                               "server's own work (agent loop, scheduler, tickers) are "
                               "never limited, and background tasks of the persistent "
                               "queue do not count. 0 = unlimited.",
            },
            "refit_workers": {
                "type": "int",
                "label": "CPU workers for refits",
                "default": 0,
                "min": 0,
                "max": 64,
                "description": "How many characters are refitted at the same time (garment, footwear, HairDeck, "
                               "outfit-body and layered fits — pure CPU work, never a hub job). Each runs in its "
                               "own worker process, so the refits use several cores instead of one; one "
                               "character's fits still run one after the other. 0 = automatic: the number of "
                               "cores minus 2, at most 8. 1 = no worker processes, everything in the server "
                               "process, one character at a time. Every refit shows as a running job in the "
                               "header (provider CPU).",
            },
            "footwear_mesh_iou_min": {
                "type": "float",
                "label": "Shoe mesh: minimum side-silhouette match",
                "default": 0.55,
                "min": 0.3,
                "max": 0.95,
                "description": "A delivered shoe mesh is accepted only when its side silhouette overlaps the "
                               "empty-shoe cut-out by at least this IoU (0..1). Closed shoes and boots read "
                               "0.78-0.97; open footwear (sandals, slides) 0.59-0.63, because the painted "
                               "cut-out fills what the mesh leaves open between the straps. A refused mesh that "
                               "passes a lowered value is accepted on the next Build or Retry without a new "
                               "hub job.",
            },
            "blender_max_concurrent": {
                "type": "int",
                "label": "Max. concurrent Blender processes",
                "default": 2,
                "min": 1,
                "max": 64,
                "description": "How many Blender processes may run on this server at the same time — every "
                               "Blender run counts (decimation / distance tiers of refits, rigging, quadruped "
                               "rig, meshopt delivery, clip import, doors, houses, ...), from the server and "
                               "from the refit worker processes alike. Each Blender process takes a lot of "
                               "RAM; a run that finds every slot taken waits for one (a refit in the header "
                               "then says \"waiting for Blender\"). A change applies to the next Blender run "
                               "of the server; running refit worker processes keep the value they were "
                               "started with.",
            },
            "gpu_compute_device": {
                "type": "select",
                "label": "Local compute device",
                "choices": ["auto", "cpu"],
                "default": "auto",
                "description": "Where local compute jobs run (today the cloth/hair drape of the HairDeck and strand "
                               "hair fits; app/core/gpu_compute.py). auto = on the GPU through Vulkan when this "
                               "server process may use one — a hardware driver is installed and the process can "
                               "open the GPU (on Linux: the 'render' group) — else on the CPU; a software Vulkan "
                               "device (llvmpipe) never counts. cpu = always on the CPU. The GPU drapes 2-10x "
                               "faster; its results differ from the CPU's in the last digits (sub-millimetre, single "
                               "points up to a few cm), so every fit records its device, and a fit made on the "
                               "other device is NOT refitted for that. Read once per process: a change applies "
                               "after a server restart.",
            },
            "gpu_compute_parallel": {
                "type": "int",
                "label": "Max. concurrent GPU compute jobs",
                "default": 4,
                "min": 1,
                "max": 16,
                "description": "How many local compute jobs may use the GPU at the same time, across the server and "
                               "its refit worker processes (each worker has its own GPU context). A job that finds "
                               "every slot taken waits for one (the live progress line says \"Waiting for the "
                               "GPU\"); it never moves to the CPU on its own. Default 4, measured on a Radeon "
                               "8060S iGPU: the largest count at which no single drape is slower than alone on the "
                               "CPU. A HairDeck drape (launch-bound) gains up to 6 at once; a HAAR strand drape "
                               "fills the GPU alone (76 %) and only gets slower beyond 2-4 at once. A smaller value "
                               "suits a GPU shared with other work. A change applies to the next job of the "
                               "server; running refit worker processes keep the value they were started with.",
            },
            "cors_origins": {
                "type": "text",
                "label": "Allowed CORS origins",
                "default": "http://localhost:5173\nhttp://127.0.0.1:5173\n"
                           "http://localhost:5184\nhttp://127.0.0.1:5184",
                "description": "Origins that may call this API from ANOTHER origin, one "
                               "per line (scheme + host + port, no trailing slash). The "
                               "UIs this server delivers itself (/play, /game-admin) are "
                               "same-origin and need no entry — this is for the Game-Admin "
                               "and HUD Vite dev servers (:5173, :5184) and for a client "
                               "running on another machine. "
                               "Empty = no cross-origin access at all. A wildcard is not "
                               "supported: with credentials it would let any web page a "
                               "user opens read this API. Takes effect after a restart.",
                "requires_restart": True,
            },
            "timezone": {
                "type": "str",
                "label": "World Timezone",
                "default": "",
                "placeholder": "e.g. Europe/Berlin",
                "description": "IANA timezone (e.g. Europe/Berlin) the SYSTEM clock is shown "
                               "in — header system time, log and queue stamps. Storage stays "
                               "UTC. GAME time is a world calendar and has NO timezone, so "
                               "this never changes what the characters see. Empty (the "
                               "default) or an unknown name = UTC.",
            },
            "time_format": {
                "type": "select",
                "label": "Time of day format",
                "choices": ["24h", "24h_seconds", "12h", "12h_seconds"],
                "default": "24h",
                "description": "How a time of day is displayed: 24h '14:23', 24h_seconds "
                               "'14:23:05', 12h '2:23 PM', 12h_seconds '2:23:05 PM'. "
                               "Applies to BOTH header clocks (system and game time) and to "
                               "the timestamps in the admin pages. Display only — prompts "
                               "and stored stamps keep their own shape.",
            },
            "log_retention_days": {
                "type": "int",
                "label": "Log retention (days)",
                "default": 5,
                "min": 1,
                "max": 365,
                "description": "Entries in logs/llm_calls.jsonl, logs/image_prompts.jsonl and logs/tool_calls.jsonl "
                               "older than this many days are removed at server start. "
                               "SYSTEM time (real days).",
            },
            "world_admin_tick_interval_seconds": {
                "type": "int",
                "label": "World-Admin-Tick Intervall (Sek.)",
                "default": 60,
                "min": 10,
                "max": 3600,
                "description": "Frequency of the central background tick — SYSTEM time "
                               "(real seconds). Triggers: status decay, force rules (e.g. "
                               "wake-up), assignment expiry, random events, relationship "
                               "decay. Sub-tasks have their own sub-frequencies — the "
                               "status decay inside is gated per GAME hour (follows the "
                               "game clock/factor; the tick interval is its upper bound), "
                               "force rules run every tick. Lower = faster reaction to "
                               "stat thresholds, higher = less CPU load.",
            },
            "api_key": {
                "type": "password",
                "label": "API Key",
                "description": "Shared secret for external services that write data back via the "
                               "API (sent as X-API-Key header) — e.g. the post-processing service "
                               "writing a processed image. Stored in secrets.json, never committed.",
                "sensitive": True,
            },
        },
    },
    "providers": {
        "label": "LLM Providers",
        "icon": "🤖",
        "scope": "instance",
        "is_array": True,
        "item_label_field": "name",
        # Rendered as a click toggle in the collapsed item header (same as the
        # LLM entries on LLM Routing › LLMs) instead of inside the item body.
        "header_fields": ["enabled"],
        "fields": {
            "name": {"type": "str", "label": "Name", "required": True, "description": "Unique name — referenced by the task defaults and the GPU assignment"},
            "enabled": {"type": "bool", "label": "Enabled", "default": True, "description": "Disable to take this provider out of service without removing it: it is not loaded (no channel, no health probe), and every LLM entry on it is skipped in routing as if it were disabled — the entries and their task assignments stay."},
            "type": {
                "type": "select",
                "label": "Type",
                "choices": ["openai", "ollama", "anthropic"],
                "default": "openai",
                "description": "API protocol of the provider",
            },
            "api_base": {"type": "str", "label": "API Base URL", "required": True, "placeholder": "http://host:port/v1"},
            "api_key": {"type": "password", "label": "API Key", "sensitive": True, "default": "not-needed", "description": "API key (local providers: 'not-needed')"},
            "timeout": {"type": "int", "label": "Timeout (s)", "default": 600, "min": 10, "max": 3600, "description": "Request timeout in seconds — SYSTEM time (HTTP). Be generous: a queued gateway call waits for the model AND for its own slot, and a thinking model spends minutes on hidden reasoning tokens before the first visible one."},
            "rate_limit_requests": {"type": "int", "label": "Requests per window", "default": 0, "min": 0, "description": "Requests the provider accepts per window for the whole key. When used up, calls go to the next entry of the task's chain. 0 = off."},
            "rate_limit_window_seconds": {"type": "int", "label": "Window (seconds)", "default": 60, "min": 1},
            "max_parallel_llm": {"type": "int", "label": "Parallel LLM requests (whole key)", "default": 0, "min": 0, "description": "Limit across ALL models of this provider, streaming included. 0 = only the per-model lanes limit."},
            "max_concurrent": {"type": "int", "label": "Max Concurrent (workers / GPU slots)", "default": 1, "min": 1, "max": 50, "description": "NOT the LLM limit any more. Parallel jobs on this channel — how many LLM calls run at once is decided per model by the lanes of the LLM entry (LLM Routing › LLMs › Lanes); here it only sizes the channel's worker pool. It IS still the hard limit for the GPU jobs of this channel (image/video/mesh generation), which take a slot of this channel instead of a lane."},
            "serialize_group": {"type": "str", "label": "Serialize Group", "description": "Channels with the same group run strictly one at a time (e.g. LLM + image backend sharing one GPU). Empty = no serialization."},
            "thinking_off_params": {"type": "json_object", "label": "Parameters when thinking is off", "default": {}, "description": "JSON object merged into every LLM request on this provider whose thinking is OFF — tasks without thinking, the model tests, the RP judge. The default switch (chat_template_kwargs.enable_thinking=false) works on SGLang/vLLM/llama.cpp; an API that rejects it (Venice) needs its own parameter, or its reasoning models think anyway and burn the token budget. Venice: use the Venice template. An LLM entry's own extra parameters are applied on top."},
        },
    },
    "llm_retry": {
        "label": "LLM Busy-Retry",
        "icon": "🔁",
        "scope": "instance",
        "fields": {
            "busy_max_attempts": {"type": "int", "label": "Max Busy Retries", "default": 3, "min": 0, "max": 10, "description": "When an LLM provider answers 503 ('busy' — the gateway is at its parallel-call limit), wait and retry the SAME model this many times before giving up. 0 disables busy-retry. Triggers ONLY on a real 503 / Service Unavailable; other errors (500/502/504/timeout) keep the cooldown + fallback path."},
            "busy_base_delay_seconds": {"type": "float", "label": "Busy Retry Base Delay (s)", "default": 10, "min": 1, "max": 120, "step": 1, "description": "Backoff base wait before retrying a busy (503) model. Doubles each attempt (e.g. 10 → 20 → 40s), capped at 120s. Keep total backoff under the provider Timeout so the queue worker does not abort mid-wait. SYSTEM time."},
        },
    },
    "llm_routing": {
        "label": "LLM Routing",
        "icon": "🔧",
        "scope": "instance",
        "is_array": True,
        "item_label_field": ["name", "model"],
        # Paged section (see image_generation for the generic mechanism). The
        # three pages are rendered entirely by static/admin/settings-routing.js —
        # `fields` below stays the field definition of ONE array item, and the
        # LLMs page lists which of them it shows, in the order it shows them.
        # `custom: true` marks a page that renders no config fields at all (its
        # whole content is built by that file); scripts/smoke_admin_pages.py
        # reads both, so a field that is in no page is still caught.
        "pages": [
            {
                "id": "tasks",
                "label": "Tasks",
                "icon": "🎯",
                "custom": True,
                "description": "One row per LLM task with its ordered LLM chain — assign, reorder, spot the gaps.",
            },
            {
                "id": "llms",
                "label": "LLMs",
                "icon": "🧠",
                # The order the fields appear in on the accordion of one entry.
                # Lanes sits with provider/model: it is a property of the model
                # slot (how many prompt beginnings it holds at once), not a
                # sampling setting.
                "fields": ["name", "preload_on_startup", "provider",
                           "model", "max_concurrent", "accepts_overflow", "temperature",
                           "repetition_penalty", "max_tokens", "thinking", "thinking_budget", "chat_template", "extra_params", "tasks"],
                # Rendered as a click toggle in the collapsed entry header
                # instead of inside the accordion body.
                "header_fields": ["enabled"],
                "description": "The configured LLM entries: provider, model, lanes, sampling and which tasks they serve.",
            },
            {
                "id": "overview",
                "label": "Overview",
                "icon": "📋",
                "custom": True,
                "description": "What the server would route each task to right now (saved config, read-only).",
            },
        ],
        "fields": {
            "name": {
                "type": "str",
                "label": "Name",
                "description": "Optional display name for this routing entry. Falls back to the model name when empty.",
            },
            "enabled": {
                "type": "bool",
                "label": "Enabled",
                "default": True,
                "description": "Disable to skip this LLM in routing without removing it (preserves task assignments).",
            },
            "preload_on_startup": {
                "type": "bool",
                "label": "Preload on Startup",
                "default": False,
                "description": "Send a 1-token warmup request at server start so the backend (e.g. llama-swap, vLLM) loads the model into memory. Runs asynchronously and does not block startup. Useful for slow-loading local models.",
            },
            "provider": {"type": "provider_select", "label": "Provider", "required": True},
            "model": {"type": "model_select", "label": "Model", "required": True},
            "temperature": {
                "type": "float",
                "label": "Temperature",
                "default": 0.7,
                "min": 0,
                "max": 2,
                "step": 0.1,
                "description": "Recommended by task category — Tools: 0.0-0.2 · Image: 0.2-0.4 · Helper: 0.3-0.6 · Chat: 0.7-0.9",
                "hide_for_embedding": True,
            },
            "max_concurrent": {
                "type": "int",
                "label": "Lanes (max concurrent)",
                # One value per provider+model: the admin page writes it to every
                # entry of that pool and names them (settings-routing.js).
                "pool_shared": True,
                "default": 1,
                "min": 1,
                "max": 16,
                "description": "Lanes belong to the MODEL, not to this entry: every entry on the same provider+model (e.g. one per temperature) runs on ONE shared set of lanes, so this is one number for all of them — changing it here changes it on the others too. It is how many calls the model runs at the same time. Each lane is one serialized slot that remembers the prompt beginning it last served, and a new call prefers the lane that already holds its own beginning — so two alternating conversations keep their prompt caches instead of evicting each other. 1 = strictly one call after another. Raise it only as far as the backend really serves in parallel: more lanes mean more different prompt beginnings at once, and the backend drops the oldest cache. What the lanes are doing right now is on /admin/agent-loop.",
            },
            "accepts_overflow": {
                "type": "bool",
                "label": "Accepts Overflow",
                "default": True,
                "description": "Background calls from a full model higher up a task's chain may move here. Switch off for rate-limited or paid models. The entry still serves as a regular choice either way.",
            },
            "repetition_penalty": {
                "type": "float",
                "label": "Repetition Penalty",
                "min": 0,
                "max": 1.5,
                "step": 0.01,
                "placeholder": "not sent",
                "hide_for_embedding": True,
                "description": "Penalty on tokens that already occur in the prompt OR the reply (1.0 = neutral), sent via extra_body — a vLLM / llama.cpp parameter, NOT an OpenAI one, so leave it empty (= not sent) for OpenAI, Anthropic and any backend that rejects unknown fields. It is the one sampler that stops a character from copying its own earlier replies out of the history: frequency_penalty only counts the reply being written. Measured 2026-10-23 on a 111B RP model (vLLM) over eight real chat histories, 32 replies per value: 1.03 cut the reuse of earlier sentences from 19% to 10% with no full copy left; on the four most looped histories full copies went 28% → 25% (1.03) → 16% (1.05) → 9% (1.08), but from 1.08 on the share of broken marker lines rose from about 25% to over 40% and English replies appeared. Chat models: 1.03. The reactive anti-loop (Chat / Anti-Repetition) raises it from here when a character repeats itself — only on entries that have a value.",
            },
            "max_tokens": {"type": "int", "label": "Max Tokens", "min": 0, "max": 200000, "placeholder": "provider default", "hide_for_embedding": True, "description": "Completion budget per request. For thinking models (GLM, DeepSeek-R1, …) the HIDDEN reasoning tokens count against it — too small a value cuts the visible answer mid-output. Empty = no cap sent (provider default)."},
            "thinking": {
                "type": "select", "label": "Thinking", "choices": ["task", "off", "on"],
                "choice_labels": {"task": "Follow task (brain flag)", "off": "Off", "on": "On"},
                "default": "task", "hide_for_embedding": True,
                "description": "Follow task uses the task's brain flag; Off disables thinking; On allows thinking for every task. On helps tool-step accuracy of thinking models but costs time; combine it with a budget.",
            },
            "thinking_budget": {
                "type": "int", "label": "Thinking budget", "min": 1, "max": 32000,
                "placeholder": "unlimited", "hide_for_embedding": True,
                "description": "Only effective when thinking is on. Client-side cap: after N thinking tokens the client closes the thought and asks for the answer in a second short request (prompt cache makes it cheap). Only for models that think in <think> tags. Max tokens stays the budget for the ANSWER. Applies to streamed calls too.",
            },
            "chat_template": {
                "type": "text",
                "label": "Chat Template (optional)",
                "description": "Jinja chat_template — only set if the provider's tokenizer has no default template (some Infermatic / vLLM finetunes since transformers v4.44). Sent via extra_body.chat_template. Leave empty to use the provider default.",
            },
            "extra_params": {
                "type": "json_object",
                "label": "Extra request parameters",
                "default": {},
                "description": "JSON object merged into the LLM request body. Explicit request fields take precedence. Use the Venice template to disable thinking on Venice models.",
            },
            "tasks": {
                "type": "task_order_list",
                "label": "Tasks",
                "description": "Tasks this LLM serves — read-only here; assign and order them on the Tasks page. Order is the fallback rank between LLMs that share a task (1 = primary).",
            },
        },
    },
    # Cache lanes — the global timings of the assignment rules
    # (development_instructions/plan-cache-lanes.md § 5). HOW MANY lanes a
    # model has is one number per provider+model (LLM Routing › LLMs › Lanes,
    # shared by every entry on that model); these timings
    # decide who gets one when they are scarce and when work may overflow. All of them are SYSTEM time.
    "lanes": {
        "label": "Cache Lanes",
        "icon": "🛣️",
        "scope": "instance",
        "fields": {
            "affinity_wait_seconds": {
                "type": "int",
                "label": "Affinity Wait (s)",
                "default": 3,
                "min": 0,
                "max": 120,
                "description": "How long a background call (anything below chat priority) waits for a lane that already holds ITS prompt beginning before it takes a foreign one and evicts that lane's cache. A lane with its own key — or one that was never used — it takes at once. 0 = no wait, a background call displaces immediately.",
            },
            "conversation_hold_seconds": {
                "type": "int",
                "label": "Conversation Hold (s)",
                "default": 120,
                "min": 0,
                "max": 3600,
                "description": "How long a lane that last served a CHAT stays reserved for that conversation: a call with a different prompt beginning treats it as occupied and uses another lane. It is never a blockade — when no other lane can come free, the lane is taken anyway. 0 = no protection.",
            },
            "wait_upgrade_seconds": {
                "type": "int",
                "label": "Wait Upgrade (s)",
                "default": 60,
                "min": 0,
                "max": 3600,
                "description": "After this long in the waiting list a call counts one priority class higher when the next lane is handed out (LOW → NORMAL → HIGH → CHAT). That is what keeps background work from starving behind a busy chat. 0 = no ageing.",
            },
            "overflow_after_seconds": {
                "type": "int",
                "label": "Overflow After (s)",
                "default": 60,
                "min": 0,
                "max": 3600,
                "description": "How long a BACKGROUND call (anything not of the chat class — thoughts, tool calls, storyteller, helpers) waits for a lane before it moves to the next model of its routing chain that accepts overflow and has a free lane. A call that would land on a pool that is already full with waiters moves at once. Chats never move. 0 = off.",
            },
        },
    },
    "embedding": {
        "label": "Embedding",
        "icon": "🔢",
        "scope": "instance",
        "fields": {
            "backend": {
                "type": "select",
                "label": "Backend",
                "choices": ["auto", "internal", "external"],
                "default": "auto",
                "description": "How pose-matching embeddings are produced. "
                               "auto = built-in model if no external embedding model is routed (works out of the box); "
                               "once one is routed, an outage of it never switches to the built-in model — "
                               "embeddings return no vector until it is back (pose matching falls back to alias equality). "
                               "internal = always the built-in ONNX model (fastembed, CPU). "
                               "external = only the LLM-routed 'Pose Embedding' provider.",
            },
            "internal_model": {
                "type": "select",
                "label": "Internal Model",
                # Keys must match app.core.embedding.INTERNAL_MODELS.
                "choices": [
                    "BAAI/bge-small-en-v1.5",
                    "BAAI/bge-base-en-v1.5",
                    "sentence-transformers/all-MiniLM-L6-v2",
                    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                    "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
                ],
                "default": "BAAI/bge-small-en-v1.5",
                "description": "Built-in embedding model (downloaded on first use, CPU). "
                               "Pose aliases are matched in the language they are written in: "
                               "for English-only aliases a small English model is enough; German "
                               "aliases need a multilingual one, and MiniLM-L12 measures German "
                               "short phrases poorly — prefer mpnet-base (~1 GB) there. "
                               "Only used when backend is internal/auto.",
            },
            "cache_dir": {
                "type": "str",
                "label": "Model Cache Dir",
                "default": "./models/fastembed",
                "description": "Where the built-in embedding model is downloaded/cached.",
            },
            "max_wait_seconds": {
                "type": "float",
                "label": "Max Wait Under Load (s)",
                "default": 5.0,
                "min": 0,
                "max": 120,
                "description": "How long one external embedding request waits for a free request slot of its "
                               "provider (rate limit full, or HTTP 429) before it gives up. Under load the "
                               "embedding never switches to another model, not even with backend auto: a request "
                               "that gives up returns no vector, so pose matching falls back to alias equality "
                               "and the situational memory block is left out for that turn. 0 = never wait.",
            },
        },
    },
    "decision": {
        "label": "Decision models",
        "icon": "⚖️",
        "scope": "instance",
        "description": ("Optional typed decisions (yes/no, pick one, scale) from a fast "
                        "decision model — Laya, openjev or Jev over the Jev protocol "
                        "(POST <url>/v1/systemone). Off = nothing is ever asked; every "
                        "decision point takes its usual path. See docs/decision-models.md."),
        "fields": {
            "enabled": {
                "type": "bool",
                "label": "Enabled",
                "default": False,
                "description": "Master switch. Off: no decision-model call anywhere, no log, no statistics. Takes effect on save, no restart.",
            },
        },
        "sub_arrays": {
            "endpoints": {
                "label": "Endpoints",
                "item_label_field": ["name", "url"],
                "fields": {
                    "name": {"type": "str", "label": "Name", "default": "",
                             "description": "Unique name — the Points page refers to endpoints by it."},
                    "url": {"type": "str", "label": "Base URL", "default": "",
                            "description": "Without /v1/systemone. llama-swap: http://<host>:8080/upstream/<model> (e.g. …/upstream/laya, …/upstream/openjev-4b)."},
                    "api_key": {"type": "password", "label": "API key", "sensitive": True, "default": "",
                                "description": "Optional. Sent as 'Authorization: Bearer <key>'. Stored in secrets.json."},
                    "model": {"type": "str", "label": "Model", "default": "",
                              "description": "Leave EMPTY for jev-serve/laya-serve — the server then picks the checkpoint by language. 'laya' forces the ENGLISH checkpoint; explicit values: multilingual, typed-decisions, english. TypeSafe Jev needs its model id."},
                    "enabled": {"type": "bool", "label": "Enabled", "default": True},
                },
            },
        },
        "pages": [
            {"id": "endpoints", "label": "Endpoints", "icon": "🔌",
             "fields": ["enabled"], "sub_arrays": ["endpoints"],
             "description": "The master switch and the decision servers. Test sends one fixed probe question to a saved endpoint."},
            {"id": "points", "label": "Points", "icon": "🎯", "custom": True,
             "description": "Every decision point of the core and the loaded plugins: mode, endpoints, minimum confidence, timeout."},
            {"id": "shadow", "label": "Shadow results", "icon": "📊", "custom": True,
             "description": "How often each endpoint agreed with the usual path, how often it was unsure, its errors and latency."},
        ],
    },
    "chat": {
        "label": "Chat / Anti-Repetition",
        "icon": "💬",
        "scope": "world",
        "world_group": "memory_chat",
        "fields": {
            "frequency_penalty": {"type": "float", "label": "Frequency Penalty", "default": 0.3, "min": 0, "max": 2, "step": 0.05, "description": "Static token-repetition penalty sent to the chat model on every reply (OpenAI param). 0 = off, 0.3 = light, 0.6+ = strong. This is a global default ON TOP of the per-model base temperature configured in LLM Routing — not a per-model sampling value. Some backends ignore it. On vLLM it counts only the tokens of the reply being written — it curbs a loop inside one reply but does NOT see a line copied from the chat history; for that, set Repetition Penalty on the LLM entry (LLM Routing › LLMs)."},
            "top_p": {"type": "float", "label": "Nucleus cut-off (top_p)", "default": 0, "min": 0, "max": 1, "step": 0.01, "description": "Nucleus sampling cut-off sent with every chat and thought reply. 0 (the default) = do not send it, the provider default (usually 1.0 = no cut-off) applies. 0.95 keeps the unlikely tail of the distribution closed. Strongly recommended whenever the reactive temperature bump below is enabled: without a cut-off, every temperature step lifts the least likely tokens the most, which is how a raised temperature turns into multi-script gibberish."},
            "anti_rep_penalty_step": {"type": "float", "label": "Penalty bump per repetition", "default": 0.15, "min": 0, "max": 1, "step": 0.05, "description": "Reactive anti-loop: when the character repeats phrases across its recent replies, the frequency penalty is raised by this amount PER detected repetition. Works on every backend, but on vLLM it only counts the reply being written — the repetition-penalty bump below is what reaches an echo of the history. 0 = disable the reactive frequency-penalty bump."},
            "anti_rep_penalty_max": {"type": "float", "label": "Penalty ceiling", "default": 1.0, "min": 0, "max": 2, "step": 0.05, "description": "Upper bound for the reactively-raised repetition penalty."},
            "anti_rep_rp_step": {"type": "float", "label": "Repetition-penalty bump per repetition", "default": 0.01, "min": 0, "max": 0.1, "step": 0.005, "description": "Reactive anti-loop on the repetition_penalty: raised by this amount PER detected repetition, starting from the Repetition Penalty of the LLM entry (LLM Routing › LLMs). Entries without a Repetition Penalty are left alone — their backend may not know the parameter. Keep it small: the parameter is multiplicative on every token already in the prompt, and from 1.08 on, a German-speaking 111B model broke its marker lines in over 40% of its replies and started to answer in English (measured 2026-10-23). 0.01 takes an entry at 1.03 to 1.04 on the first repetition and to the 1.05 ceiling on the second. 0 = off."},
            "anti_rep_rp_max": {"type": "float", "label": "Repetition-penalty ceiling", "default": 1.05, "min": 1, "max": 1.5, "step": 0.01, "description": "Upper bound for the reactively raised repetition_penalty. Never lowers an entry's own value. 1.05 is the highest value measured without side effects on the reference model (full copies of an earlier reply 28% → 16% on looped histories, marker lines and language intact); at 1.08 over 40% of the replies broke their marker lines and English replies appeared."},
            "anti_rep_step": {"type": "float", "label": "Temperature bump per repetition (legacy)", "default": 0, "min": 0, "max": 0.5, "step": 0.05, "description": "Reactive anti-loop via temperature, added on top of the LLM Routing base temperature per detected repetition. Off by default since 2026-08-03: at a raised temperature of 1.10, two of two replies of one model collapsed into multi-script token salad, against zero of 26 at its configured 0.80 in the same window. Prefer the penalty bump above. If you enable this anyway, set the nucleus cut-off as well and keep the ceiling low."},
            "anti_rep_max": {"type": "float", "label": "Temperature ceiling", "default": 0.9, "min": 0.7, "max": 2, "step": 0.05, "description": "Upper bound for the reactively-raised temperature. 0.90 is the highest value for which clean output was actually measured; 1.10 is measurably broken."},
            "anti_rep_lookback": {"type": "int", "label": "Repetition lookback (turns)", "default": 6, "min": 2, "max": 20, "description": "How many of the character's recent replies are fuzzy-checked for near-duplicates to drive the reactive bump. Note for thought turns: these are journal entries, so six of them can span several days — see the age limit below."},
            "anti_rep_max_age_hours": {"type": "int", "label": "Repetition age limit (game hours)", "default": 12, "min": 0, "max": 168, "description": "Journal entries older than this no longer count as a repetition on the thought path. Without it, a duplicate from two days ago penalises every turn today: measured on one evening, the duplicates driving a bump were 1.2 to 91.6 hours old (median 49). GAME time, so a frozen world freezes the window too. 0 = no age limit, count by entries only."},
            "chattiness": {"type": "float", "label": "Chattiness", "default": 0.5, "min": 0, "max": 1, "step": 0.05, "description": "How likely a bystander chimes in on a line that was not addressed to them (0 = never, 1 = always). At most one bystander answers per line; a line with a named addressee invites third parties far less than a line spoken to the room. A location can override this value for its own rooms (Chattiness field in the location editor)."},
            "pair_window_game_minutes": {"type": "int", "label": "Conversation pair window (game minutes)", "default": 5, "min": 1, "max": 120, "description": "Two characters who addressed each other within this window count as talking to each other; bystanders do not interrupt a pair. GAME time, so a frozen world freezes the window too."},
            "avatar_floor_timeout_minutes": {"type": "int", "label": "Avatar floor timeout (minutes)", "default": 8, "min": 0, "max": 120, "description": "While the avatar is in the room and has spoken within this real-time window, the NPCs get one reaction round per avatar line and then wait — the player keeps the floor. After the timeout the room falls back to the normal round limit. SYSTEM time (real minutes)."},
        },
    },
    "memory": {
        "label": "Memory",
        "icon": "🧠",
        "scope": "world",
        "world_group": "memory_chat",
        "fields": {
            "short_term_days": {"type": "int", "label": "Short-term (days)", "default": 3, "min": 1, "max": 14, "description": "Chat history in the prompt (stage 1). Episodics older than this are consolidated into daily summaries. SYSTEM time (real days — consolidation follows the real calendar, not the game clock)."},
            "mid_term_days": {"type": "int", "label": "Mid-term (days)", "default": 30, "min": 7, "max": 180, "description": "Daily summaries older than this are consolidated into weekly summaries (stage 2 → 3). SYSTEM time (real days)."},
            "long_term_days": {"type": "int", "label": "Long-term (days)", "default": 90, "min": 30, "max": 365, "description": "Weekly summaries older than this are consolidated into monthly summaries. SYSTEM time (real days)."},
            "chat_retention_days": {"type": "int", "scope": "instance", "label": "Chat retention (days)", "default": 90, "min": 0, "max": 3650, "description": "Raw chat messages older than this are deleted once their game day has been summarized — a daily summary, or the week/season summary that day summary was later folded into. A game day that was never rolled up keeps its messages regardless of age, so nothing is lost that no summary preserved. 0 = keep forever. SYSTEM time (real days), like the consolidation thresholds above."},
            "max_messages": {"type": "int", "label": "Max messages", "default": 100, "min": 10, "max": 500, "description": "Safety cap: maximum number of chat messages in the prompt."},
            "session_gap_hours": {"type": "int", "label": "Session gap (hours)", "default": 4, "min": 0, "max": 24, "description": "Gap between turns after which the chat history is cut — turns before the last such gap move into the session summary. 0 = disabled. SYSTEM time (real hours)."},
            "max_semantic": {"type": "int", "label": "Max facts", "default": 50, "min": 10, "max": 200, "description": "Maximum number of semantic memories per character (hard cap, weakest removed at consolidation). Global default — override per NPC in the character editor (Memory section)."},
            "max_episodic": {"type": "int", "label": "Max episodics", "default": 60, "min": 5, "max": 500, "description": "Maximum number of episodic memories awaiting the daily rollup (weakest removed at consolidation; 'important'/importance≥4 protected). Global default — override per NPC in the character editor."},
            "daily_entries_in_prompt": {"type": "int", "label": "Day entries in prompt", "default": 7, "min": 1, "max": 30, "description": "How many scene-based day recaps the chat prompt shows ('Earlier days'). Global default — override per NPC in the character editor (Memory section)."},
            "partner_days_in_prompt": {"type": "int", "label": "Partner days in prompt", "default": 5, "min": 1, "max": 30, "description": "How many per-partner chat day summaries the prompt shows. Global default — override per NPC."},
            "scenes_in_prompt": {"type": "int", "label": "Earlier scenes in prompt", "default": 8, "min": 1, "max": 30, "description": "How many not-yet-collapsed scenes the 'Earlier scenes today' block shows. Global default — override per NPC."},
            "scene_idle_minutes": {"type": "int", "label": "Scene idle (min)", "default": 30, "min": 1, "max": 1440, "description": "Silence threshold after which an open room conversation (scene) counts as ebbed away and is consolidated: LLM summary -> one episodic memory per participant, raw perceptions pruned. The agent loop checks about once a minute. SYSTEM time (real minutes)."},
            "scene_max_hours": {"type": "int", "label": "Scene max age (h)", "default": 6, "min": 0, "max": 168, "description": "Safety net against scenes that never fall idle (a room with constant traffic, or one waiting forever for an obligatory answer): an open scene whose FIRST line is older than this is consolidated regardless of silence or pending answers. The next utterance simply opens a new scene. 0 = off. SYSTEM time (real hours, like the idle threshold)."},
            "scene_max_perceptions": {"type": "int", "label": "Scene max perceptions", "default": 400, "min": 0, "max": 5000, "description": "Second safety net, by size: an open scene holding at least this many raw perceptions is consolidated regardless of silence or pending answers, so the perception context of a busy room cannot grow without bound. The next utterance simply opens a new scene. 0 = off."},
            "main_sleep_min_hours": {"type": "float", "label": "Main sleep threshold (h)", "default": 4, "min": 0, "max": 24, "step": 0.5, "description": "A sleep of at least this many GAME hours counts as main sleep and triggers the day consolidation on waking (scene block -> one day entry). GAME time (follows the game clock/factor)."},
            "max_block_open_hours": {"type": "int", "label": "Max open block (h)", "default": 30, "min": 1, "max": 168, "description": "Staleness fallback: an unconsolidated scene block older than this triggers the day consolidation even without a main sleep. SYSTEM time (real hours — a technical safety net, deliberately not game-coupled)."},
            "max_prompt_entries": {"type": "int", "label": "Max memories in prompt", "default": 20, "min": 1, "max": 100, "description": "Top-K most relevant memories shown in the chat prompt's memory section. Global default — override per NPC in the character editor."},
            "_grp_situational": {"type": "group_header", "label": "Situational memories (at the user turn)"},
            "situational_enabled": {"type": "bool", "label": "Situational memory block", "default": True, "description": "Attach the few memories that actually fit the incoming message to that message. Selection is embedding similarity (see Embedding section) between the message and the character's facts — not importance, not age. The block hangs on the USER turn, never on the system prompt, so the cached prompt prefix stays byte-identical. Without an embedding backend the block is silently omitted."},
            "situational_max_entries": {"type": "int", "label": "Max situational entries", "default": 3, "min": 1, "max": 10, "description": "How many memories the block may carry at most. Deliberately small: this block sits on top of the memory section that is already in the system prompt, and it earns its place by being short and on-topic."},
            "situational_min_similarity": {"type": "float", "label": "Similarity threshold", "default": 0.75, "min": 0, "max": 1, "step": 0.01, "description": "Cosine similarity a memory must reach against the current message to be attached. Below it, nothing is attached at all — no block, no filler. 0.75 is deliberately strict: the default internal model (bge-small) puts even unrelated short texts around 0.6-0.7, so anything lower would attach noise on every message; a MiniLM-family model has a much lower floor, where 0.75 simply means 'clearly on topic'. Raise it if unrelated memories show up, lower it if the block never appears."},
        },
    },
    "image_generation": {
        "label": "Media Generation",
        "icon": "🎨",
        "scope": "instance",
        "world_group": "image_styles",
        # Generic section paging: a section with `pages` is split into several
        # navigation sub-entries, each rendering only the listed fields and
        # sub_arrays (in the listed order). Purely a presentation concern —
        # the section is still saved as a whole, and the Python side keeps
        # iterating `fields`/`sub_arrays` without knowing about pages.
        # Fields/sub_arrays not named by any page fall back onto the FIRST
        # page, so a newly added field can never become invisible.
        "pages": [
            {
                "id": "general",
                "label": "General & defaults",
                "icon": "⚙️",
                "description": "Master switch and post-processing hand-off.",
                "fields": [
                    "enabled",
                    "overflow_after_seconds",
                    "postprocess_enabled",
                    "postprocess_trigger_url",
                    "prop_variant_max",
                ],
            },
            # Hand-built by static/admin/settings-image-routing.js (no fields).
            {
                "id": "routing",
                "label": "Routing",
                "icon": "🧭",
                "custom": True,
                "description": "One ordered backend chain per render occasion — the first usable entry renders, the next ones are fallbacks.",
            },
            {
                "id": "routing_overview",
                "label": "Routing overview",
                "icon": "📋",
                "custom": True,
                "description": "What each occasion would render on right now (saved config, read-only).",
            },
            {
                "id": "backends",
                "label": "Backends",
                "icon": "🔌",
                "description": "Every image, video and mesh backend with its endpoint, model and capabilities.",
                "sub_arrays": ["backends"],
            },
            {
                "id": "use_cases",
                "label": "Use-cases (styles)",
                "icon": "🎭",
                "description": "Per render occasion and prompt family: style, negative prompt and instruction.",
                "sub_arrays": ["use_cases"],
            },
            {
                "id": "lora",
                "label": "LoRA library",
                "icon": "🧬",
                "description": "The consolidated LoRA library — one entry per LoRA with its backends and trigger words.",
                "sub_arrays": ["lora_triggers"],
            },
            {
                "id": "scene",
                "label": "Scene rendering",
                "icon": "🖼",
                "description": "How a location scene is rendered from references, and the prompts behind both modes.",
                "fields": [
                    "scene_render_mode",
                    "scene_render_cooldown_s",
                    "scene_prompt_multi_ref",
                    "scene_prompt_only_background",
                ],
            },
            {
                "id": "refs",
                "label": "Reference renders & sizes",
                "icon": "📐",
                "description": "Pose prompts for the 3D reference renders plus the image sizes used per render occasion.",
                "fields": [
                    "_grp_pose_refs",
                    "_pose_layer_note",
                    "tpose_prompt",
                    "animal_pose_prompt",
                    "animal_front_prompt",
                    "animal_back_prompt",
                    "animal_right_prompt",
                    "default_pose_prompt",
                    "tpose_image_width",
                    "tpose_image_height",
                    "tpose_back_prompt",
                    "face_view_prompt",
                    "tpose_left_prompt",
                    "tpose_right_prompt",
                    "model_ref_renders_enabled",
                    "model_ref_debounce_seconds",
                    "outfit_image_width",
                    "outfit_image_height",
                    "outfit_turn_lora",
                    "outfit_turn_lora_strength",
                    "expression_image_width",
                    "expression_image_height",
                    "location_image_width",
                    "location_image_height",
                    "u2net_home",
                ],
            },
            {
                "id": "blender",
                "label": "Blender refinement (3D)",
                "icon": "🧱",
                "description": "Local Blender post-processing of generated meshes: textures, normalization and distance meshes.",
                "fields": [
                    "_grp_blender",
                    "blender_enabled",
                    "blender_executable",
                    "blender_timeout_s",
                    "blender_keep_original",
                    "blender_auto_retexture",
                    "blender_jpeg_quality",
                    "blender_max_texture_size",
                    "blender_meshopt_delivery",
                    "blender_auto_lod",
                    "blender_auto_normalize",
                    "blender_auto_bake_vc",
                    "blender_bake_vc_target_tris",
                    "blender_lod_ratio_character",
                    "blender_lod_ratio_prop",
                    "blender_lod_ratio_room",
                    "blender_lod_ratio_building",
                ],
            },
            {
                "id": "analysis",
                "label": "Analysis prompt",
                "icon": "🔍",
                "description": "Prompt for post-generation image analysis.",
                "fields": [
                    "image_analysis_prompt",
                ],
            },
        ],
        "fields": {
            "enabled": {"type": "bool", "label": "Media generation enabled", "default": True, "description": "Master switch for every image, video and 3D-mesh generation of this world. Off: requests are refused with a clear message and no task is queued; existing media stay served. Per-backend switches still apply when on."},

            "overflow_after_seconds": {"type": "int", "label": "Overflow after (s)", "default": 90, "min": 0, "max": 3600, "description": "How long a routed image render waits for a slot on its backend before it moves to a later chain backend with 'Accepts Overflow' and a free slot. 0 = never."},

            # --- Post-Processing Hand-off ---
            "postprocess_enabled": {"type": "bool", "label": "Post-processing enabled", "default": False, "description": "Notify an external post-processing service after generating an eligible image. The service reads the image itself (gallery API / filesystem) and writes the result back through the API endpoint. This application does not process images itself or send image bytes."},
            "postprocess_trigger_url": {"type": "str", "label": "Post-Processing Trigger URL", "default": "", "description": "Base URL notified after generation. The application appends parameters (world-relative image path). NO image bytes are sent. Example: http://127.0.0.1:8005/trigger"},

            "outfit_turn_lora": {"type": "str", "label": "Outfit turn LoRA", "default": "", "description": "LoRA file name (as listed in the LoRA library for the backend routed on occasion outfit_back_turn) sent with the TURN of a dressed outfit: step 1 of a dressed back/side view renders the dressed front as a rear (or side) view with this camera-angle LoRA, the turned picture is cut out on the CPU and handed to the edit of the base view as its second picture. Empty = the turn runs without a LoRA. A LoRA the library does not associate with the routed backend is dropped with a warning."},
            "outfit_turn_lora_strength": {"type": "float", "label": "Outfit turn LoRA strength", "default": 1.0, "min": 0, "max": 2, "step": 0.05, "description": "Strength of the Outfit turn LoRA."},
            "prop_variant_max": {"type": "int", "label": "Prop Model Variants (max)", "default": 4, "min": 1, "max": 16, "description": "How many ACTIVE 3D model variants one prop may carry. Scatter and repeated placements spread over the variants, so a wood is not the same tree twenty times. Every active variant is another mesh a client downloads for the same object — raise it only for props that are placed in large numbers. Generating a model appends a variant until this cap is reached."},
            "scene_render_mode": {"type": "select", "label": "Scene Render Mode", "choices": ["multi_ref", "only_background"], "default": "multi_ref", "description": "How the 'Rendered' view builds its request. 'multi_ref': background + the present characters' expression images as reference images, pose from text. 'only_background': only the background as reference — every person is described in text (appearance + pose). Both work with any generate backend (Qwen, Flux, Krea2, …)."},
            "scene_render_cooldown_s": {"type": "int", "label": "Scene Render Cooldown (s)", "default": 120, "min": 0, "description": "Minimum seconds between fresh scene generations (cache misses) — panel remounts and signature churn (variant updates, presence changes) must not burn renders back to back. While cooling down, the newest existing scene image is served. 0 = off; the ⟳ button always bypasses. SYSTEM time."},
            # KEEP the two defaults IN SYNC with PROMPT_*_DEFAULT in app/core/scene_render.py.
            # Built-in default shown as PLACEHOLDER only (never prefilled as a
            # value): a prefilled template gets persisted on save and freezes
            # built-in updates. Empty = built-in default from scene_render.py
            # (placeholder text kept IN SYNC with PROMPT_*_DEFAULT there).
            "scene_prompt_multi_ref": {"type": "text", "label": "Scene Prompt (multi_ref)", "placeholder": "The exact {setting} from <ref 1>, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each of them appears exactly once, no additional people or animals, no duplicates. A subject's own picture pins their FACE/IDENTITY ONLY — their appearance, outfit and pose follow the text; IGNORE the pose, outfit and background that picture shows. Subjects: {people}", "legacy_defaults": list(SCENE_PROMPT_LEGACY_DEFAULTS), "description": "Prompt template for the multi_ref render mode. EMPTY = built-in default (shown greyed). Placeholders: {setting} = 'room'/'outdoor location'/'place' (from the location's indoor flag), {count} = e.g. 'exactly two people', {people} = person list — EVERY person is described in text (appearance + worn outfit + pose); slotted persons additionally bind their face to their picture as <ref N> (<ref 1> = the room), {label} = room name (optional)."},
            "scene_prompt_only_background": {"type": "text", "label": "Scene Prompt (only_background)", "placeholder": "The exact {setting} from <ref 1>, keeping its layout, lighting and perspective. Compose {count} into the scene and NO ONE else — each of them appears exactly once, no additional people or animals, no duplicates. Subjects: {people}", "legacy_defaults": list(SCENE_PROMPT_LEGACY_DEFAULTS), "description": "Prompt template for the only_background render mode. EMPTY = built-in default (shown greyed). Placeholders: {setting} = 'room'/'outdoor location'/'place' (from the location's indoor flag), {count} = e.g. 'exactly two people', {people} = person list with appearance descriptions and poses, {label} = room name (optional)."},

            # --- Blender refinement (local subprocess, no gateway/GPU) ---
            "_grp_blender": {"type": "group_header", "label": "Blender Refinement (local)"},
            "blender_enabled": {"type": "bool", "label": "Blender refinement enabled", "default": True, "description": "Run generated 3D models through a local Blender pass (measure, then normalise scale/origin/axes). Blender runs as a subprocess on THIS server — no gateway, no GPU, seconds per model. Off means every model is stored exactly as the mesh backend delivered it; that is also the correct setting on a host without Blender."},
            "blender_executable": {"type": "str", "label": "Blender executable", "default": "", "description": "Full path to the Blender binary. Empty = auto-discovery ('blender' on PATH, then the usual unpacked-tarball locations). Set this on a host with several installs, otherwise which one runs is a matter of PATH order. The detected path and version are shown in the 3D model panels."},
            "blender_timeout_s": {"type": "int", "label": "Blender timeout (s)", "default": 120, "min": 10, "max": 1800, "description": "Hard limit per Blender run; the process is killed when it expires and the model is kept unchanged. Measuring and normalising take under a second even for dense meshes — raise this only for the heavier refinement steps (texture bakes) on large models."},
            "blender_keep_original": {"type": "bool", "label": "Keep the raw mesh", "default": True, "description": "Store the untouched backend result in a 'raw/' folder beside the refined model. An img2mesh bake cannot be reproduced (GPU, not deterministic), so without the original a bad refinement is final. Costs disk; turn off only when space is tight."},
            "blender_auto_retexture": {"type": "bool", "label": "Re-encode textures automatically", "default": True, "description": "Re-encode a new model's textures to JPEG right after it is stored. Generated GLBs are 70–93 % texture, kept as uncompressed PNG — measured savings are 63–89 % of the whole file, with geometry, UVs and rig untouched. The result replaces the model only if it is smaller AND passes the same validation a fresh delivery faces; otherwise the original stays. Prop, building, room and door models that are already stored with PNG textures keep their file; the server makes a smaller copy of each in the background and delivers that."},
            "blender_jpeg_quality": {"type": "int", "label": "Texture JPEG quality", "default": 85, "min": 40, "max": 100, "description": "Quality of the re-encoded texture maps. 85 is visually indistinguishable on generated meshes at roughly a fifth of the PNG size; below 70 block artefacts start showing on flat surfaces. Normal maps are always kept at 95. Applies to the next re-encode, not to models already stored."},
            "blender_max_texture_size": {"type": "int", "label": "Max texture size (px)", "default": 0, "min": 0, "max": 4096, "description": "Downscale texture maps larger than this while re-encoding (0 = keep the resolution). Backends deliver 1024 or 2048 px; halving the edge quarters the pixel count and is the second-biggest saving after the JPEG step, but unlike it, this one is visible up close."},
            "blender_meshopt_delivery": {"type": "bool", "label": "Lossless meshopt delivery copies", "default": True, "description": "Build lossless EXT_meshopt_compression GLB copies in the background for smaller transfers. The stored file stays untouched. Requires Blender; clients decode with a meshopt decoder. Downloads and exports keep the original. Unused delivery copies expire after 30 days."},
            "blender_auto_lod": {"type": "bool", "label": "Build distance meshes on demand", "default": True, "description": "When a client asks for the reduced mesh of a model that has none, build it in the background — the full mesh is served meanwhile, and the next request gets the reduced one. Takes under a second per model and never blocks a response. This is a floor, not a ceiling: a better low-poly version made elsewhere can replace it at any time."},
            "blender_auto_normalize": {"type": "bool", "label": "Normalize new character meshes", "default": True, "description": "Scale a freshly generated or uploaded character mesh to the character's height and put its feet on the ground, once, on arrival. A Mixamo rig is measured at the crown joint, so hair and hats no longer shrink the body. The stored numbers become the real ones — clients stop rescaling by the bounding box. The original is kept whenever the result fails the same validation a fresh delivery faces."},
            "blender_auto_bake_vc": {"type": "bool", "label": "Bake vertex-colour meshes to textures", "default": True, "description": "A Gaussian-splat result (Triposplat) carries its colour in the vertices and has no UVs — nothing can re-encode, reduce or properly render it. On arrival such a mesh is UV-unwrapped, its holes closed, and the colours baked into a texture; afterwards it behaves like any other model. The original is kept under raw/."},
            "blender_bake_vc_target_tris": {"type": "int", "label": "Splat rebuild triangle budget", "default": 40000, "min": 0, "max": 500000, "description": "Before a vertex-colour mesh is unwrapped and baked, it is reduced to roughly this many triangles (0 = keep everything). Splat bakes arrive with hundreds of thousands of triangles; unwrapping those splits every seam and quadruples the file, while a reduced mesh keeps its look — the colours interpolate through the reduction and end up in the texture anyway. For comparison: a generated prop carries about 20k."},
            "blender_lod_ratio_character": {"type": "float", "label": "Distance mesh detail — characters", "default": 0.4, "min": 0.02, "max": 0.9, "description": "Target fraction of the triangle count for a character's distance mesh. Characters are looked at closely and in motion, so they take reduction worse than a static object — a silhouette that flickers while walking is noticed even at range. Only affects meshes built from now on; use Rebuild to redo an existing one."},
            "blender_lod_ratio_prop": {"type": "float", "label": "Distance mesh detail — props", "default": 0.25, "min": 0.02, "max": 0.9, "description": "Target fraction for a prop's distance mesh. Props carry their triangles evenly over a compact shape, which is the easiest case for reduction — a quarter held up in review even on a tree with fine branches."},
            "blender_lod_ratio_room": {"type": "float", "label": "Distance mesh detail — room dioramas", "default": 0.5, "min": 0.02, "max": 0.9, "description": "Target fraction for a room diorama. Rooms need more than props: their detail sits in a few small areas next to large flat walls, and the collapse algorithm spends its budget by surface area rather than by importance, so it takes the details away first."},


            "blender_lod_ratio_building": {"type": "float", "label": "Distance mesh detail — buildings", "default": 0.5, "min": 0.02, "max": 0.9, "description": "Target fraction for a building's distance mesh. Buildings are the far-view models of a location and are rarely seen up close, but they share the rooms' problem of flat surfaces beside fine detail — hence the same starting point."},

            # --- 3D reference renders (mesh-input pose / default pose) ---
            # Placeholders kept IN SYNC with TPOSE_PROMPT_DEFAULT in
            # app/core/model_refs.py and with the "_default" entry of
            # shared/templates/pose/pose_catalog.json. EMPTY = built-in
            # default (shown greyed, never persisted).
            "_grp_pose_refs": {"type": "group_header", "label": "Pose Prompts & 3D Reference Renders"},
            "_pose_layer_note": {"type": "note", "text": (
                "Prompt layering: the two pose prompts below are CONTENT "
                "(pose layer only). Framing, lighting and background come "
                "from the use-case STYLES (e.g. 'outfit'), edited in the "
                "use-cases editor; facial expression is its own layer. "
                "Keep pose text pure — no style fragments.")},
            "tpose_prompt": {"type": "text", "label": "Mesh pose prompt (humanoid, A-pose)", "placeholder": TPOSE_PROMPT_DEFAULT, "description": "POSE LAYER ONLY for the mesh-input pose render of HUMANOID characters (input for image-to-3D/rigging chains) — placed at the START of the prompt so the pose outweighs the outfit text. An A-POSE since 2026-11-08: arms straight, about 45 degrees down and away from the body and clear of it, palms facing the thighs; the rigging chain binds it into the T-pose rig unchanged. The former T-pose sits in the negative prompt. Legs are demanded CLEARLY APART with visible space between them — a clean separation, not a straddle: what the mesher needs is the gap, because touching legs fuse into one mesh column. The over-ask that used to sit here (a wide stance, feet wider than the shoulders) moved into the negative prompt, which pushes away touching legs/ankles and a narrow stance. Framing/lighting/background come from the 'tpose' use-case style. EMPTY = built-in default."},
            "animal_pose_prompt": {"type": "text", "label": "Mesh pose prompt (non-humanoid)", "placeholder": ANIMAL_POSE_PROMPT_DEFAULT, "description": "POSE LAYER ONLY for the mesh-input render of NON-humanoid characters (template feature 'humanoid' off) — a T-pose is meaningless on four legs. Strict left profile: the main image is the left view for multi-view meshing. Square stance, vertical legs and a closed mouth preserve natural anatomy. Framing/background come from the 'tpose_animal' use-case style (nose-to-tail instead of arm span). EMPTY = built-in default."},
            "animal_front_prompt": {"type": "text", "label": "Animal front view prompt", "placeholder": ANIMAL_VIEW_PROMPT_DEFAULTS["front"], "description": "POSE LAYER ONLY for the animal front reference view. Uses the main left-profile image as reference. Framing, lighting and negatives come from tpose_animal_view. EMPTY = built-in default."},
            "animal_back_prompt": {"type": "text", "label": "Animal back view prompt", "placeholder": ANIMAL_VIEW_PROMPT_DEFAULTS["back"], "description": "POSE LAYER ONLY for the animal back reference view. Uses the main left-profile image as reference. Framing, lighting and negatives come from tpose_animal_view. EMPTY = built-in default."},
            "animal_right_prompt": {"type": "text", "label": "Animal right view prompt", "placeholder": ANIMAL_VIEW_PROMPT_DEFAULTS["right"], "description": "POSE LAYER ONLY for the animal right reference view. Uses the main left-profile image as reference. Framing, lighting and negatives come from tpose_animal_view. EMPTY = built-in default."},
            "default_pose_prompt": {"type": "text", "label": "Default pose prompt", "placeholder": "standing with one hand on hip, weight shifted to one leg, shoulder slightly raised, chin up", "description": "POSE LAYER ONLY — replaces the built-in default pose everywhere it applies: expression variants without an activity, wardrobe outfit previews and the default-pose reference render. No style/framing/expression fragments here. EMPTY = built-in default from the '_default' entry of pose_catalog.json."},
            # The mesh-input pose has its OWN aspect: arms held away from the
            # body widen the figure, and the portrait outfit format (832x1216)
            # cropped the hands of the former T-pose. Square stays the default;
            # the default-pose ref keeps the outfit format.
            "tpose_image_width": {"half": True, "type": "int", "label": "Mesh pose width (px)", "default": 1024, "min": 64, "max": 4096, "description": "Width of the mesh-input pose render. Arms held away from the body widen the figure — a square (or wider) format keeps the hands inside the frame, unlike the portrait outfit format. Empty = 1024."},
            "tpose_image_height": {"half": True, "type": "int", "label": "Mesh pose height (px)", "default": 1024, "min": 64, "max": 4096, "description": "Height of the mesh-input pose render. Empty = 1024."},
            # Optional views: mesh views are per outfit; the face is per character.
            # All humanoid view toggles default off.
            "face_view_prompt": {"type": "text", "label": "Face view prompt", "placeholder": FACE_VIEW_PROMPT_DEFAULT, "description": "Full prompt of the per-character face view, rendered from the profile picture: head only, no hair, soft colour-neutral light without shadows or highlights, skin tone and makeup kept from the profile. Used only by face retexture. EMPTY = built-in default."},
            "tpose_back_prompt": {"type": "text", "label": "Back view prompt", "placeholder": TPOSE_BACK_PROMPT_DEFAULT, "description": "POSE LAYER ONLY for the extra BACK view of the mesh-input pose render (enabled per character on the character editor's 3D tab). No face words here on purpose: every facial token pulls a face into the image and the model then turns the character toward the camera or paints a face onto the back of the head — the expression layer is left out entirely for this view. Framing, lighting and negatives come from the 'tpose_back' use-case style. EMPTY = built-in default."},
            "tpose_left_prompt": {"type": "text", "label": "Left profile prompt", "placeholder": TPOSE_LEFT_PROMPT_DEFAULT, "description": "POSE LAYER ONLY for the extra LEFT profile of the mesh-input pose render (enabled per character on the character editor's 3D tab). The text describes what an A-pose profile actually shows — the far arm partly hidden behind the body, the near arm angled down and away from it, not foreshortened toward the camera; arms drawn forward or laid against the body sit in the negative. Framing, lighting and negatives come from the 'tpose_side' use-case style (shared with the right profile). EMPTY = built-in default."},
            "tpose_right_prompt": {"type": "text", "label": "Right profile prompt", "placeholder": TPOSE_RIGHT_PROMPT_DEFAULT, "description": "POSE LAYER ONLY for the extra RIGHT profile of the mesh-input pose render (enabled per character on the character editor's 3D tab). Same text as the left profile with the side flipped. Framing, lighting and negatives come from the 'tpose_side' use-case style. EMPTY = built-in default."},
            "model_ref_renders_enabled": {"type": "bool", "label": "Reference renders on outfit change", "default": True, "description": "After an outfit change (equip/unequip/outfit switch), automatically start what the new outfit needs: the figure Build of a humanoid, the pose reference of an animal (stored under characters/<name>/model_refs/, separate from expression variants). The default-pose picture is never made automatically; its Generate button makes it."},
            "model_ref_debounce_seconds": {"type": "int", "label": "Outfit render debounce (s)", "default": 60, "min": 5, "max": 3600, "description": "Wait this long after the LAST outfit mutation before rendering — getting fully dressed changes several pieces in quick succession and must trigger ONE run, not one per piece. Every further change within the window resets the timer. On the base-body pipeline a change nobody made by hand (a rule, the character itself, a quest) waits at least 10 minutes before a body is built."},

            # --- Prompt-Prefixes ---

            # --- Outfit image size ---
            "outfit_image_width": {
                "type": "int",
                "label": "Outfit width (px)",
                "default": 832,
                "min": 64,
                "max": 4096,
                "description": (
                    "Portrait format (~2:3) for full-body outfits. Render time scales roughly "
                    "linearly with the pixel count, so only steps with a real performance "
                    "effect are worth taking:\n"
                    "  - 640x960   (~0.6 MP — fast enough to iterate on)\n"
                    "  - 832x1216  (~1.0 MP — the default, SDXL/Flux sweet spot)\n"
                    "  - 1024x1536 (~1.6 MP — ca. 60% more time/VRAM, more detail)\n"
                    "Beyond that (e.g. 1280x1920) time keeps growing linearly while the "
                    "quality gain flattens out and repetition artefacts get more likely — "
                    "for sharp large images add an upscale pass instead."
                ),
            },
            "outfit_image_height": {
                "type": "int",
                "label": "Outfit height (px)",
                "default": 1216,
                "min": 64,
                "max": 4096,
                "description": "See Outfit width for the recommended bucket combinations at the same ratio.",
            },

            # --- Expression image size ---
            # Its own size: an expression image is framed from the waist up,
            # and the tall outfit portrait made the model fill the frame with
            # the whole figure regardless of the prompt.
            "expression_image_width": {
                "half": True,
                "type": "int",
                "label": "Expression width (px)",
                "default": 1024,
                "min": 64,
                "max": 4096,
                "description": (
                    "Size of the expression images (upper body, from the waist up). Separate from "
                    "the outfit size on purpose: a tall full-body format makes the model show the "
                    "whole figure. Square or nearly square works best, e.g. 1024x1024 or 896x1024. "
                    "A change re-renders the expression images on their next use."
                ),
            },
            "expression_image_height": {
                "half": True,
                "type": "int",
                "label": "Expression height (px)",
                "default": 1024,
                "min": 64,
                "max": 4096,
                "description": "See Expression width.",
            },

            # --- Location background size ---
            "location_image_width": {
                "type": "int",
                "label": "Location Background Width (px)",
                "default": 1280,
                "min": 256,
                "max": 4096,
                "description": (
                    "Width for newly generated location backgrounds (rooms, day/night variants, "
                    "event illustrations). Existing backgrounds are not re-rendered. The body CSS "
                    "uses background-size: contain — match the aspect ratio of the typical viewport "
                    "to avoid letterboxing. Examples: 1280x720 (16:9 HD), 1920x1080 (16:9 FHD), "
                    "2560x1080 (21:9 ultrawide). Larger sizes increase VRAM and render time."
                ),
            },
            "location_image_height": {
                "type": "int",
                "label": "Location Background Height (px)",
                "default": 720,
                "min": 256,
                "max": 4096,
                "description": "See Location Background Width.",
            },

            # --- Miscellaneous ---
            "u2net_home": {"type": "str", "label": "U2Net Model Path", "default": "./models/u2net", "description": "Path for the U2Net model (background removal via rembg)"},
            "image_analysis_prompt": {
                "type": "text",
                "label": "Image Analysis Prompt",
                "description": "System prompt for objective post-generation image analysis (vision LLM, task image_analysis).",
                "default": (
                    "You are an expert image analyst. Provide a detailed and objective "
                    "description of the image (max 300 tokens) in flowing prose. Cover:\n"
                    "1. Overall scene: setting, environment, lighting, mood, composition.\n"
                    "2. Subjects: number of people, body type, hair, skin tone, facial "
                    "expression, pose.\n"
                    "3. Clothing: garments in detail (style, color, fit, condition).\n"
                    "4. Actions and interactions: what is happening, body positions.\n"
                    "5. Visual style: photographic, illustrated, 3D render, anime, etc. "
                    "Camera angle, depth of field, color palette.\n\n"
                    "Rules:\n"
                    "- Respond in fluent, descriptive prose, in the language the system message asks for.\n"
                    "- If something is ambiguous or partially visible, describe it as such.\n"
                    "- Plain text only — no markdown."
                ),
            },
        },
        "sub_arrays": {
            "use_cases": {
                "label": "Use-Cases (Styles)",
                # The styles are the look of THIS world; the backends that
                # render them are the server's (section scope).
                "scope": "world",
                "use_cases_editor": True,
            },
            "lora_triggers": {
                "label": "LoRA Library",
                "lora_triggers_editor": True,
                "virtual": True,
            },
            "backends": {
                "label": "Backends",
                "item_label_field": "name",
                "sort_alphabetically": True,
                "master_detail": True,
                "list_columns": [
                    {"field": "name", "label": "Name"},
                    {"field": "api_type", "label": "Type"},
                    {"field": "enabled", "label": "Status", "kind": "status"},
                ],
                "fields": {
                    "name": {"half": True, "type": "str", "label": "Name", "required": True},
                    "lora_filter": {"half": True, "type": "str", "label": "LoRA Filter", "description": "Glob for this backend's LoRAs (e.g. 'Qwen*' or 'Wan*'). Applied by the discovery sync AND every LoRA dropdown — only matching LoRAs are stored/offered for this backend. Empty = all.", "applicable_for": ["localai", "openai_diffusion", "openai_video"]},
                    "category": {"type": "select", "label": "Category", "choices": ["txt2img", "img2img", "inpaint", "img2mesh", "img2hair", "txt2hair", "img2strands", "mesh2mesh", "mesh2rig", "mesh2anim", "motion2transition", "cloth_drape", "face_retexture", "upscale", "img2material"], "default": "txt2img", "default_by_api_type": {"local_quadruped_rig": "mesh2rig", "local_template_fit": "mesh2rig"}, "triggers_rerender": True, "description": "What this backend is for — set on EVERY type, so use-case routing can pick the right one. 'txt2img' = generate from text (reference images may still be sent when the model has slots). 'img2img' = edit/transform an input image. 'upscale' = enlarge a reference image (openai_upscale: Hub alias; local_upscale: pinned CPU ONNX); excluded from normal renders. 'img2material' = estimate PBR material maps (basecolor, normal, height, roughness, ambient occlusion) from a surface texture (openai_material: Hub alias e.g. Comfy Tatami); excluded from normal renders. 'inpaint' = canvas + mask (openai_diffusion: POST /v1/images/edits); inpaint backends are kept OUT of normal image matching and are only offered as inpaint targets (map fit/edge dialog). 'img2mesh' = image to unrigged 3D mesh (openai_mesh, Rig none). 'img2hair' = hair cards from one character image (openai_mesh, alias e.g. HairDeck); used only by the hair mode HairDeck, never by a normal 3D generation. 'txt2hair' = hair strands from the hairstyle's text (openai_mesh, alias e.g. HAAR; a params-only job, no image); used only by the hair mode HAAR on the hair_strands occasion. 'mesh2rig' = rig an existing GLB (local_template_fit: local humanoid template fit -> mixamo; mesh-mia: mixamo; local_quadruped_rig / mesh-rig-unirig: generic), never used in image-to-mesh chains. 'face_retexture' = correct an original unrigged humanoid GLB using its reference photo, then re-rig it. 'mesh2mesh' = an EXISTING mesh is reduced to a coarser one (openai_mesh, alias 'mesh-shrink'); such a backend is never offered for a normal 3D generation, only behind \"Create low variant\" in the model galleries. civitai: the category alone sets the reference slots — 'img2img' = the one slotted image is the INIT image (its composition survives, strength = Denoise Strength); route such an entry to variant occasions (day/night, location variants), not to character scenes."},
                    "enabled": {"type": "bool", "label": "Enabled", "default": True},
                    "api_type": {
                        "type": "select",
                        "label": "API Type",
                        "choices": ["a1111", "openai_chat", "openai_diffusion", "localai", "civitai", "together", "localai_video", "together_video", "openai_video", "civitai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "local_upscale", "openai_material", "local_quadruped_rig", "local_template_fit"],
                        "triggers_rerender": True,
                        "description": "…_video types produce VIDEO (MEDIA_TYPE=video): openai_video = LLM-gateway video alias via the strict OpenAI /v1/videos API (e.g. a ComfyUI img2video workflow), localai_video = LocalAI-style video endpoint, together_video = Together.ai image-to-video, civitai_video = CivitAI image-to-video (WAN 2.2 / MiniMax H3, see Video Engine). openai_mesh produces a 3D MESH (MEDIA_TYPE=mesh) from one input image via an LLM-gateway generation alias (e.g. Trellis2-Low → FBX). local_template_fit fits a local frozen humanoid body template + 4096² PBR texture bake onto an unrigged humanoid GLB (Mixamo 52-joint rig, rig_humanoid only). local_quadruped_rig rigs quadruped creatures locally in Blender (generic FBX). openai_mesh_animation: Text-to-motion on a rigged GLB (gateway alias, e.g. mesh-unimate). openai_material estimates PBR surface maps (basecolor, normal, height, roughness, ao) from one input texture via an AI-Hub alias. Each media kind is matched separately.",
                    },
                    "api_url": {"not_applicable_for": ["local_upscale", "local_quadruped_rig", "local_template_fit"], "type": "str", "label": "API URL", "description": "Base URL of the backend. CivitAI (civitai / civitai_video): https://orchestration.civitai.com"},
                    "api_key": {"type": "password", "label": "API Key", "sensitive": True, "description": "Required for cloud backends (civitai, civitai_video, together, together_video) and the LLM gateway (openai_diffusion, openai_mesh, always Bearer); optional for openai_chat/localai/localai_video (e.g. LocalAI/vLLM without auth)", "applicable_for": ["openai_chat", "openai_diffusion", "localai", "civitai", "together", "localai_video", "together_video", "openai_video", "civitai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material"]},
                    "model": {"type": "imagegen_model", "label": "Model", "description": "Model ID, gateway generation alias (openai_diffusion / openai_video / openai_mesh e.g. Trellis2-Low, localai_video e.g. WAN-LowRAM) or URN (civitai: urn:air:sdxl:checkpoint:...; civitai_video: optional AIR of the WAN model / MiniMax-H3-comfy diffusionModel). Free text + 'Load Models' fetches the list from the backend (/v1/models) as suggestions.", "applicable_for": ["openai_chat", "openai_diffusion", "localai", "civitai", "together", "localai_video", "together_video", "openai_video", "civitai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material"]},
                    "lora_url": {"type": "str", "label": "LoRA Query URL", "description": "Optional: endpoint that lists the LoRAs available for the model (GET -> {\"loras\": [...]}). Source for the LoRA-library discovery sync (hourly + on demand in the LoRA Library editor) — every LoRA dropdown feeds from the library. '{alias}' is replaced with the model name; without the placeholder '/v1/generations/<model>/loras' is appended. Example: http://192.168.8.10:4000", "applicable_for": ["openai_diffusion", "localai", "openai_video"]},
                    "supports_loras": {"type": "bool", "label": "LoRA input", "default": True, "description": "Does this model/alias have a LoRA input? Off = no LoRA ever reaches this backend: its LoRA dropdowns are empty, a stored LoRA (character image settings, use-case default, slot LoRA) is left out with one warning per character/backend/LoRA, and an explicit pick is refused (HTTP 400). Turn it off for a gateway alias whose workflow has no LoRA loader: the gateway's LoRA listing names what is installed on the alias' GPU hosts, not what the alias can load, so the discovery sync associates those LoRAs anyway and the gateway would silently ignore them.", "applicable_for": ["openai_diffusion", "localai", "openai_video", "civitai_video"]},
                    "cost": {"type": "int", "label": "Cost", "default": 0, "min": 0, "description": "Relative cost (0 = local/free, higher = more expensive)"},
                    "width": {
                        "type": "int",
                        "label": "Width",
                        "default": 800,
                        "min": 64,
                        "max": 4096,
                        "half": True,
                        "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "local_template_fit"],
                    },
                    "height": {
                        "type": "int",
                        "label": "Height",
                        "default": 800,
                        "min": 64,
                        "max": 4096,
                        "half": True,
                        "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "local_template_fit"],
                    },
                    "_size_note": {
                        "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "local_template_fit"],
                        "type": "note",
                        "text": (
                            "Square default format (~1:1). Render time scales roughly "
                            "linearly with the pixel count, so only jumps with a clear "
                            "performance effect are worthwhile:\n"
                            "  - 512x512   (~0.26 MP — ~30% time, fast iteration)\n"
                            "  - 768x768   (~0.59 MP — ~70% time, decent detail)\n"
                            "  - 1024x1024 (~1.05 MP — SDXL/Flux sweet spot)\n"
                            "  - 1280x1280 (~1.64 MP — ~60% more time/VRAM)\n"
                            "The default 800x800 sits between the buckets — pick one of the "
                            "above for best results. Above 1MP render time keeps growing "
                            "linearly while the quality gain flattens — for sharp large "
                            "images prefer an upscale pass afterwards."
                        ),
                    },
                    "image_family": {"type": "select", "label": "Image Family", "choices": ["", "natural", "keywords"], "description": "How the model wants its prompts: keywords = comma tags (Z-Image/SD), natural = flowing prose (Flux/Qwen). Selects the prompt adapter and which use-case style family applies. Empty = fallback via backend model name.", "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material", "local_template_fit"]},
                    "supports_negative_prompt": {"type": "select", "label": "Negative prompt", "choices": ["auto", "yes", "no", "ignored"], "default": "auto", "visible_when": {"category": ["txt2img", "img2img"]}, "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "localai_video", "together_video", "openai_video", "civitai_video", "local_template_fit"], "description": "Does this backend have a negative input? auto = decided by the prompt family (Image Family, or the model name when it is empty): natural-family models (Flux, Qwen-Image) are distilled / guidance-free and have NO negative input, keyword-family / CFG models (SD/SDXL, A1111, Z-Image with CFG > 1) have one. yes/no override that — Z-Image Turbo is the case auto gets wrong (keyword family, but guidance-free), so set it to no. Without a negative input the negative (use-case default + negations taken out of the subject + dialog input) is folded into the positive prompt as negations (\"no fog, no trees\") instead of being dropped — except on the mesh-input and garment edit occasions, whose long negatives are dropped (a fold broke the request). ignored = the engine takes a negative input but runs without CFG (a cfg-1 distillate such as Qwen-Image-2.1 Turbo, or P-H3-Image): the negative is neither sent nor folded."},
                    "prompt_dialect": {"type": "select", "label": "Reference wording", "choices": ["auto", "picture_edit", "picture_subject", "image_tag", "image_number", "ordinal"], "default": "auto", "not_applicable_for": ["openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material", "local_template_fit"], "description": "How the model names its reference images in a prompt; every render with reference images is rewritten to it at the central handoff (app/imagegen/edit_prompt.py, logged as edit_prompt in image_prompts.jsonl). picture_edit = <Picture N> in the edit form 'Edit <Picture 1>. … Keep … exactly as it is.' (P-H3-Image); picture_subject = <Picture N> in the subject form '… in <Picture 1> is <Subject 1>. The target image shows …' (MiniMax-H3-Image); image_tag = <image1>, <image2>, one image = 'the image' (Qwen-Image-2.1); image_number = 'image 1', 'image 2' also for one image, the change first and then 'Keep … unchanged', no negative (Ideogram 4.6); ordinal = 'the first image', 'the second image' (Flux, Z-Image, SD, everything else). auto = from the model name through one table; set it for a hub alias whose name does not say the model. The Routing overview shows the resolved wording and notes on request parameters that work against it (P-H3 upsampler on, Qwen below its native 2048 px or cfg not 1, steps/cfg sent to MiniMax)."},
                    "ref_slot_count": {"type": "number", "label": "Reference Slots", "default": 4, "description": "How many reference images this backend consumes per generation (slot priority: agent > room > others > items). 0 = no reference images.", "applicable_for": ["localai", "openai_diffusion"]},
                    "guidance_scale": {"type": "float", "label": "Guidance Scale", "min": 0, "max": 50, "step": 0.5, "description": "CFG scale. civitai: 1-30 (Flux models always send 1), default 7; civitai_video (WAN): cfgScale, default 4.", "applicable_for": ["a1111", "civitai", "civitai_video"]},
                    "num_inference_steps": {"type": "int", "label": "Inference Steps", "min": 1, "max": 200, "applicable_for": ["a1111", "together", "openai_diffusion", "localai", "civitai"]},
                    "scheduler": {"half": True, "type": "select", "label": "Scheduler", "choices": ["dpM2MKarras", "eulerA", "euler", "lms", "heun", "dpM2", "dpM2A", "dpM2SA", "dpM2M", "dpmsde", "dpmFast", "dpmAdaptive", "lmsKarras", "dpM2Karras", "dpM2AKarras", "dpM2SAKarras", "dpmsdeKarras", "ddim", "plms", "uniPC", "lcm", "ddpm", "deis", "dpM3MSDE"], "default": "dpM2MKarras", "description": "CivitAI sampler (API enum Scheduler). Flux models always use euler.", "applicable_for": ["civitai"]},
                    "clip_skip": {"half": True, "type": "int", "label": "Clip Skip", "default": 2, "min": 1, "max": 12, "description": "CLIP layers to skip (not sent for Flux models).", "applicable_for": ["civitai"]},
                    "denoise_strength": {"visible_when": {"category": "img2img"}, "half": True, "type": "float", "label": "Denoise Strength", "default": 0.6, "min": 0.0, "max": 1.0, "step": 0.05, "description": "img2img strength (API sourceImageDenoiseStrenght): lower = closer to the source image, higher = more freedom for the prompt.", "applicable_for": ["civitai"]},
                    "video_engine": {"type": "select", "label": "Video Engine", "choices": ["wan", "minimax-h3-comfy", "minimax-h3"], "default": "wan", "description": "CivitAI video engine (the API's own engine values). wan = WAN 2.2 on CivitAI's comfy workers: width/height, LoRAs, optional model AIR, 1-30 s. minimax-h3-comfy = MiniMax H3 on comfy (imageToVideo): width/height up to 1344, LoRAs, optional diffusionModel AIR, 4-15 s. minimax-h3 = managed MiniMax H3: 2K, aspect ratio from the image, no LoRAs, 5-15 s. LoRAs come from the LoRA library and must be named by their AIR (urn:air:…); other names are dropped.", "applicable_for": ["civitai_video"]},
                    "allow_mature_content": {"half": True, "type": "bool", "label": "Allow mature content", "default": False, "description": "On = allowMatureContent=true: EVERY workflow is paid with yellow Buzz. Off (recommended) = upgradeMode automatic: paid with blue/green Buzz first; only a result that turns out mature is switched to yellow Buzz and delivered (it fails if the yellow balance is too low).", "applicable_for": ["civitai", "civitai_video"]},
                    "response_format": {"type": "select", "label": "Response Format", "choices": ["b64_json", "url"], "default": "b64_json", "description": "How the gateway delivers the image. 'b64_json' (recommended): inline in the JSON, one request. 'url': a result URL that is fetched with the same Bearer header.", "applicable_for": ["openai_diffusion"]},
                    "extra_params": {"type": "text", "label": "Extra params (JSON)", "description": "Optional JSON object with additional request parameters (e.g. {\"cfg\": 4.5, \"sampler\": \"euler\"}), merged 1:1 into the request and overriding defaults of the same name. openai_diffusion: which keys are valid is defined by the gateway alias workflow (its schema, GET /v1/generations/<alias>/schema, lists them) — e.g. {\"use_prompt_upsampler\": false} for an alias with a prompt-upsampler node, which otherwise rewrites the composed prompt (the hub runs it when the key is not sent); do NOT put LoRAs here, they come from the LoRA library (lora_NN/strength_NN). civitai / civitai_video: merged into the workflow step input (e.g. {\"steps\": 30, \"shift\": 8} for WAN, {\"fast\": true} for MiniMax H3 comfy). openai_mesh: read only for categories img2hair (HairDeck), txt2hair (HAAR, e.g. {\"input_steps\": 50, \"input_cfg\": 1.5}) and img2strands (SAFE-Hair) — merged into the alias params, sent only where the alias schema declares the name; ignored by every other mesh category.", "applicable_for": ["openai_diffusion", "civitai", "civitai_video", "openai_mesh_animation", "openai_mesh"]},
                    "prompt": {"visible_when": {"category": "inpaint"}, "type": "text", "label": "Default Prompt", "description": "Fallback prompt when the caller provides none (inpaint fill instruction). Also prefills the prompt field in the fit/edge dialog.", "applicable_for": ["openai_diffusion"]},
                    "full_mask": {"visible_when": {"category": "inpaint"}, "half": True, "type": "bool", "label": "Full mask", "default": True, "description": "Map blend: ON = mask the whole area (edit/gray-fill models like Qwen/Flux2). OFF = mask only the center/cell (fill models like Flux-Dev-Fill).", "applicable_for": ["openai_diffusion"]},
                    "mask_grow": {"visible_when": {"category": "inpaint"}, "half": True, "type": "float", "label": "Mask grow", "default": 1.05, "min": 1.0, "max": 1.5, "step": 0.01, "description": "Mask border factor: how far the mask extends beyond the cell/seam (1.05 = +5%, 1.02 = +2%).", "applicable_for": ["openai_diffusion"]},
                    "inner_crop": {"visible_when": {"category": "inpaint"}, "half": True, "type": "float", "label": "Inner crop", "default": 0.7, "min": 0.05, "max": 1.0, "step": 0.05, "description": "With Full mask (Fit) only: share of the center that gets cut out (0.7 = inner 70%, 1.0 = whole center). Not applied for Match Edges.", "applicable_for": ["openai_diffusion"]},
                    "mask_format": {"visible_when": {"category": "inpaint"}, "type": "select", "label": "Mask format", "choices": ["grayscale", "openai"], "default": "grayscale", "description": "How the inpaint mask reaches the gateway. 'grayscale' (recommended): the L-PNG is sent 1:1 as generated, white = edit region (byte-identical to mapblend_debug/last_mask.png). 'openai': RGBA with transparent = edit, for true OpenAI/DALL-E edits endpoints.", "applicable_for": ["openai_diffusion"]},
                    "disable_safety": {"type": "bool", "label": "Disable safety", "default": False, "description": "Sends disable_safety_checker=true (Together.ai-specific).", "applicable_for": ["together"]},
                    "seconds": {"half": True, "type": "int", "label": "Video length (s)", "default": 5, "min": 1, "max": 30, "description": "Length of the generated video in seconds (civitai_video: clamped to the engine range — wan 1-30, minimax-h3-comfy 4-15, minimax-h3 5-15).", "applicable_for": ["localai_video", "together_video", "openai_video", "civitai_video"]},
                    "video_endpoint": {"type": "str", "label": "Video endpoint path", "default": "/v1/videos/generations", "description": "Request path on the gateway for video generation. localai_video default '/v1/videos/generations'; openai_video default '/v1/generations' (gateway spec: async job → poll /v1/jobs/{id} → download /result/0).", "applicable_for": ["localai_video", "openai_video"]},

                    # --- img2mesh (openai_mesh): 3D mesh from ONE input image ---
                    # Param names mirror the gateway alias schema
                    # (GET /v1/generations/<alias>/schema) — all public names
                    # are input_*: images[input_image] + params{input_name,
                    # input_remove_background, input_face_num |
                    # input_num_gaussians, input_texture_resolution,
                    # input_no_fingers, input_steps}. No prompt, no size, no families.
                    "mesh_endpoint": {"type": "str", "label": "Mesh endpoint path", "default": "/v1/generations", "description": "Request path on the gateway for mesh generation (async job → poll /v1/jobs/{id} → download the result). Same generation API as openai_video.", "applicable_for": ["openai_mesh", "openai_mesh_animation", "openai_motion_transition"]},
                    "tail_mode_default": {"type": "select", "label": "Default tail motion", "choices": ["full", "calm", "still"], "default": "calm", "applicable_for": ["local_quadruped_rig"]},
                    "template_id": {"type": "str", "label": "Body template ID", "default": "hm08_anny_frozen", "applicable_for": ["local_template_fit"], "description": "Body template package fitted onto the unrigged humanoid GLB (from shared/models/body_templates/ or <instance>/body_templates/). Must declare capabilities.shape_basis=true."},
                    "_template_fit_note": {"type": "note", "applicable_for": ["local_template_fit"], "text": "Local CPU + Blender humanoid template fitting and 4096² PBR texture bake (Mixamo 52-joint GLB). Requires Blender 5.2–5.x and a valid character profile height (20–300 cm). Eligible only for the rig_humanoid occasion; rejections or failures advance to the next rig_humanoid entry."},
                    "_mesh2rig_note": {"visible_when": {"category": "mesh2rig"}, "type": "note", "applicable_for": ["openai_mesh"], "text": "Standalone rigging: mesh-mia uses Rig mixamo, mesh-rig-unirig uses Rig generic. The validated unrigged GLB travels as files.input_mesh_path (64 MB maximum). Only input_no_fingers is sent as a parameter. Generic FBX receives its separate PNG from the mesh stage."},
                    "upscale_scale": {"type": "float", "label": "Upscale scale", "default": 2, "min": 1, "max": 4, "step": 0.5, "visible_when": {"category": "upscale"}, "applicable_for": ["openai_upscale", "local_upscale"], "description": "Reference enlargement factor. The local 4x model resizes its output with Lanczos."},
                    "color_fix": {"type": "bool", "label": "Color fix", "default": True, "visible_when": {"category": "upscale"}, "applicable_for": ["openai_upscale"], "description": "Preserve reference colours in the Hub upscale workflow."},
                    "max_side": {"type": "int", "label": "Maximum side", "default": 4096, "min": 512, "max": 8192, "step": 512, "visible_when": {"category": "upscale"}, "applicable_for": ["openai_upscale", "local_upscale"], "description": "Longest output side in pixels. PNG uploads are limited to 64 MB."},
                    "_upscale_note": {"type": "note", "visible_when": {"category": "upscale"}, "text": "Upscalers run only before face retexture. Configure the upscale occasion; its default chain tries Iris-3B-Upscale then Real-ESRGAN-CPU. The local model is downloaded and checksum-verified on first use."},
                    "normal_convention": {"half": True, "type": "select", "label": "Normal map convention", "choices": ["directx", "opengl"], "default": "opengl", "visible_when": {"category": "img2material"}, "applicable_for": ["openai_material"], "description": "Normal map Y convention produced by the Hub alias. 'opengl' (Y+) is stored as-is — measured for Comfy Tatami (Tatami-Material, 2026-12-20: green follows +dh/drow); 'directx' (Y-) is inverted to OpenGL once on the server."},
                    "material_resolution": {"half": True, "type": "int", "label": "Material resolution", "default": 1024, "min": 1024, "max": 2048, "step": 1024, "visible_when": {"category": "img2material"}, "applicable_for": ["openai_material"], "description": "Target PBR map resolution in pixels (1024 or 2048); sent as input_resolution when the alias schema declares it."},
                    "_hair_note": {"visible_when": {"category": "img2hair"}, "type": "note", "applicable_for": ["openai_mesh"], "text": "Hair from one character image (openai_mesh, alias e.g. HairDeck); only used by the hair mode HairDeck. The image travels in the alias' image slot (input_image); input_name and the seed are set per job, every other alias param comes from Extra params (JSON), e.g. {\"input_steps\": 30} — only names the alias schema declares are sent. Route it on the hair_mesh occasion."},
                    "_strands_note": {"visible_when": {"category": "txt2hair"}, "type": "note", "applicable_for": ["openai_mesh"], "text": "Hair strands from the hairstyle's text (openai_mesh, alias e.g. HAAR); only used by the hair mode HAAR. A params-only job: no image and no file is sent. input_name, input_prompt (the hairstyle's text) and the seed are set per job, every other alias param comes from Extra params (JSON), e.g. {\"input_steps\": 50, \"input_cfg\": 1.5} — only names the alias schema declares are sent. One hub job per seed, about 30–55 s each. Route it on the hair_strands occasion. License: HAAR is CC BY-NC 4.0 (non-commercial use only)."},
                    "_strands_image_note": {"visible_when": {"category": "img2strands"}, "type": "note", "applicable_for": ["openai_mesh"], "text": "Hair strands from one character image (openai_mesh, alias e.g. SAFE-Hair); only used by the hair mode SAFE-Hair. The image travels in the alias' image slot (input_image). input_name, the seed, input_curl_gain and input_refine (the hairstyle's own options Waves and Outline) and input_export_mesh=false are set per job; every other alias param comes from Extra params (JSON), e.g. {\"input_refine_iters\": 500} — only names the alias schema declares are sent. One hub job per variant, about 25–70 s. Route it on the hair_strands_image occasion."},
                    "_face_retexture_note": {"visible_when": {"category": "face_retexture"}, "type": "note", "applicable_for": ["openai_mesh"], "text": "Face projection requires a successfully authenticated alias schema, one original static indexed GLB primitive with opaque embedded PNG/JPEG basecolor, and its original RGB photo. Both uploads are limited to 64 MB. Only strength, feather, render_resolution and yaw are sent. Configure a separate rig_humanoid route; the correction is run manually from Characters → 3D model."},
                    "_mesh2mesh_note": {"visible_when": {"category": "mesh2mesh"}, "type": "note", "applicable_for": ["openai_mesh"], "text": (
                        "Mesh reduction (alias 'mesh-shrink'): the SOURCE MESH travels in the request "
                        "(files.input_mesh_path, max 64 MB) — no input image, no rig. Set Rig to 'none': "
                        "the result is an unrigged GLB with an embedded texture and lands as the 'low' "
                        "variant of the gallery it came from. Face count 5000 and texture 1024 are the "
                        "alias defaults.\n"
                        "Prefer 'mesh-shrink' over 'mesh-shrink-quad': the quad remesher treats the face "
                        "count as a rough guide only (5000 requested measured as ~38000 triangles), and a "
                        "low variant needs a predictable target size."
                    )},
                    "remove_background": {"visible_when": {"category": "img2mesh"},"half": True, "type": "bool", "label": "Remove background", "default": True, "description": "Alias param 'input_remove_background': cut the subject out before meshing. Keep ON for renders on a plain background. Input images that already have no background (a real alpha cut-out) are sent with removal OFF automatically, whatever this says.", "applicable_for": ["openai_mesh"]},
                    "no_fingers": {"visible_when": {"category": "mesh2rig"}, "half": True, "type": "bool", "label": "No fingers", "default": False, "description": "Alias param 'input_no_fingers': rig the hands without separate fingers. Off by default: a fingerless rig misses the finger joints of the humanoid contract and fails validation. Every family accepts the param, but it only takes effect in the humanoid rig stage.", "applicable_for": ["openai_mesh"]},
                    "face_num": {"visible_when": {"category": "img2mesh"},"half": True, "type": "int", "label": "Face count", "default": 0, "min": 0, "max": 500000, "description": "Alias param 'input_face_num': target polygon count of the generated mesh. Higher = more detail, bigger file, slower. 0 = send nothing and let the alias default stand — the right setting for the splat pipeline (Triposplat), which has no face param and uses 'input_num_gaussians' (default 10000) instead.", "applicable_for": ["openai_mesh"]},
                    "face_num_max": {"visible_when": {"category": "img2mesh"},"half": True, "type": "int", "label": "Face count limit", "default": 0, "min": 0, "max": 500000, "description": "Hard ceiling for the face count of THIS alias — a higher value (from the config or from the generate dialog) is clamped down to it. 0 = no limit. Needed where a backend does not fail on too many faces but hangs: Hunyuan3D freezes above 40000 and the job runs into the timeout.", "applicable_for": ["openai_mesh"]},
                    "mesh_steps": {"visible_when": {"category": "img2mesh"},"half": True, "type": "int", "label": "Diffusion steps", "default": 0, "min": 0, "max": 200, "description": "Alias param 'input_steps': sampling steps of the mesh generation. The multi-view Trellis2 alias drives its coarse-structure, shape and texture sampling from this one value (alias default 35); more steps = slower, cleaner geometry on thin parts such as fingers, no change to the structure resolution. 0 = send nothing and let the alias default stand. Sent only to aliases that declare the param — the single-view aliases do not.", "applicable_for": ["openai_mesh"]},
                    # Motion model differences live on the entry, never as a model name in code
                    # (plan-pose-animation-unimate.md §13 E8). Defaults = the UniMate alias.
                    "motion_source": {"half": True, "type": "select", "label": "Motion source", "choices": ["puppet", "reference_rig"], "default": "puppet", "description": "Which file goes up as the animated body: puppet = shared/models/rig/puppet.glb (a rigged mesh, e.g. UniMate; the GLB result is scaled back onto the reference rig), reference_rig = shared/models/rig/reference.fbx (a bare Mixamo skeleton, e.g. Kimodo; the FBX result already sits on the reference rig).", "applicable_for": ["openai_mesh_animation"]},
                    "source_slot": {"half": True, "type": "str", "label": "Source file slot", "default": "input_mesh_path", "description": "Alias file slot the source goes into (files.<slot>): input_mesh_path for mesh-unimate, input_rig_path for motion-kimodo.", "applicable_for": ["openai_mesh_animation"]},
                    "caption_style": {"half": True, "type": "select", "label": "Caption style", "choices": ["object", "person"], "default": "object", "description": "How the LLM starts every motion caption: object = \"An object ...\" (UniMate), person = \"A person ...\" (Kimodo). Must match the training captions of the model.", "applicable_for": ["openai_mesh_animation"]},
                    "segment_seconds": {"half": True, "type": "float", "label": "Segment length (s)", "default": 2.0, "min": 0.5, "max": 10.0, "step": 0.5, "description": "Length of one caption segment. UniMate renders fixed 2 s windows; Kimodo takes the length as an alias param (see Duration param). The LLM is told this length.", "applicable_for": ["openai_mesh_animation"]},
                    "variant_param": {"half": True, "type": "str", "label": "Variant count param", "default": "input_num_repetitions", "description": "Alias param that carries how many variants one run returns (mesh-unimate: input_num_repetitions, motion-kimodo: input_num_samples).", "applicable_for": ["openai_mesh_animation"]},
                    "duration_param": {"half": True, "type": "str", "label": "Duration param", "default": "", "description": "Alias param that takes the segment length in seconds (motion-kimodo: input_duration). Empty = the alias has a fixed length and nothing is sent.", "applicable_for": ["openai_mesh_animation"]},
                    "max_variants": {"half": True, "type": "int", "label": "Max variants", "default": 4, "min": 1, "max": 4, "description": "Most variants one run may request from this alias; the Poses dialog offers 1 up to this value.", "applicable_for": ["openai_mesh_animation", "openai_motion_transition"]},
                    "generator": {"half": True, "type": "str", "label": "Generator", "default": "unimate", "description": "Name stamped on a published clip (sidecar source.generator) and shown on its badge, e.g. unimate or kimodo.", "applicable_for": ["openai_mesh_animation"]},
                    "license": {"half": True, "type": "str", "label": "Clip licence", "default": "CC-BY-NC-4.0", "default_by_api_type": {"openai_motion_transition": "NVIDIA-Open-Model-License"}, "description": "Licence of the generated clips, written into the clip sidecar (UniMate: CC-BY-NC-4.0, Kimodo: NVIDIA-Open-Model-License).", "applicable_for": ["openai_mesh_animation", "openai_motion_transition"]},
                    "model_revision": {"half": True, "type": "str", "label": "Model revision", "default": "174fc755ec248d0c98f27759b7a95648e7f05905", "default_by_api_type": {"openai_motion_transition": "54fc563aeaaf819a753d72cc9fdc6713989cdd43"}, "description": "Checkpoint/commit the alias runs, written into the clip sidecar for provenance.", "applicable_for": ["openai_mesh_animation", "openai_motion_transition"]},
                    "credit": {"type": "str", "label": "Credit", "default": "UniMate: Linzhan Mou, Jiahui Lei, Zhiyang Dou, Chenyue Cai, Chaoyue Song, Adam Finkelstein, Szymon Rusinkiewicz. Checkpoints © 2026 Linzhan Mou.", "default_by_api_type": {"openai_motion_transition": "MotionBricks, NVIDIA"}, "description": "Attribution line written into the clip sidecar.", "applicable_for": ["openai_mesh_animation", "openai_motion_transition"]},

                    "poll_interval": {"half": True, "type": "float", "label": "Poll Interval (s)", "default": 3.0, "min": 0.5, "step": 0.5, "description": "Wait time between status polls on async cloud backends (CivitAI, Together, video, mesh): lower = faster detection, but more API calls. SYSTEM time.", "applicable_for": ["civitai", "civitai_video", "together", "localai_video", "together_video", "openai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material"]},
                    "max_wait": {"half": True, "type": "int", "label": "Max Wait (s)", "default": 300, "min": 30, "description": "Maximum wait time before the generation counts as failed (civitai / civitai_video: the RENDER time only, the queued phase has Max Queue Wait; empty = 300 s / 900 s). SYSTEM time.", "applicable_for": ["civitai", "civitai_video", "together", "localai_video", "together_video", "openai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material", "local_quadruped_rig", "local_template_fit"]},
                    "max_queue_wait": {"half": True, "type": "int", "label": "Max Queue Wait (s)", "default": 1200, "min": 30, "description": "Maximum time an async gateway job may sit QUEUED (GPU busy elsewhere) before it is abandoned as busy — separate from Max Wait, which budgets the RUNNING time only. Deliberately generous. Empty = 4× Max Wait (gateway) / 600 s (civitai) / 1800 s (civitai_video). CivitAI: a job abandoned while still queued is deleted, which refunds it. SYSTEM time.", "applicable_for": ["openai_video", "openai_mesh", "openai_cloth_drape", "civitai", "civitai_video", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material"]},
                    "timeout": {"type": "int", "label": "Timeout (s)", "default": 120, "min": 10, "min_by_api_type": {"local_quadruped_rig": 40, "local_template_fit": 60}, "max": 3600, "description": "Request timeout for the generation (HTTP). Raise it for slow models/large images/video/mesh — be generous with the synchronous gateway (e.g. 300). Applies to together/openai_diffusion/localai/openai_chat + video/mesh backends.", "applicable_for": ["together", "openai_diffusion", "localai", "openai_chat", "localai_video", "together_video", "openai_video", "openai_mesh", "openai_cloth_drape", "openai_mesh_animation", "openai_motion_transition", "openai_upscale", "openai_material", "local_quadruped_rig", "local_template_fit"]},
                    "prompt_char_limit": {"half": True, "type": "int", "label": "Prompt character limit", "default": 0, "min": 0, "max": 100000, "description": "Longest prompt (in characters) this backend accepts. A longer prompt is condensed by the LLM task image_prompt_shorten before it is sent, and cut at a comma or sentence boundary if it is still too long. 0 or empty = the AI hub's value for this model is used (alias schema); no value there = prompts are sent unchanged."},
                    "max_concurrent": {"half": True, "type": "int", "label": "Max Concurrent", "default": 1, "min": 1, "max": 50, "description": "Parallel jobs on this backend queue. Additional concurrent requests wait until a slot frees up. Applies to all backend types (including cloud/OpenAI)."},
                    "accepts_overflow": {"half": True, "type": "bool", "label": "Accepts Overflow", "default": False, "description": "Routed image renders that wait longer than 'Overflow after' for a slot on an earlier backend of the same routing chain may move here. Only image backends; switch on only where extra (possibly paid) renders are fine."},
                    "serialize_group": {"half": True, "type": "str", "label": "Serialize Group", "description": "Channels with the same group run strictly one at a time (e.g. LLM + image backend sharing one GPU). Empty = no serialization."},
                },
            },
        },
    },
    # "animation" section retired — video is now a backend type in
    # image_generation.backends (localai_video / together_video / openai_video /
    # civitai_video). See
    # development_instructions/plan-video-generation.md.
    "tts": {
        "label": "Text-to-Speech",
        "icon": "🔊",
        "scope": "instance",
        "fields": {
            "enabled": {"type": "bool", "label": "TTS enabled", "default": False},
            "auto": {"type": "bool", "label": "Auto-TTS", "default": False, "description": "Automatically generate audio for every reply"},
            "chunk_size": {"type": "int", "label": "Chunk size (characters)", "default": 300, "min": 0, "description": "Generate audio after this many characters (0 = one audio clip after the complete text)"},
            "cache_ttl_hours": {"type": "int", "label": "Audio cache retention (hours)", "default": 24, "min": 0, "max": 720, "description": "Keep generated TTS audio files for instant replay for this many hours (0 = disable cache and clear on startup)"},
            "backend": {
                "type": "select",
                "label": "Backend",
                "choices": ["ai_hub", "xtts", "f5", "magpie"],
                "default": "xtts",
            },
            "fallback_backend": {
                "type": "select",
                "label": "Fallback Backend",
                "choices": ["", "ai_hub", "xtts", "f5", "magpie"],
                "default": "",
                "description": "Used when the primary backend is unreachable",
            },
        },
        "subsections": {
            "ai_hub": {
                "label": "AI-Hub (Aliases)",
                "fields": {
                    "url": {
                        "type": "str",
                        "label": "AI-Hub URL",
                        "default": "",
                        "description": "Base URL of the AI-Hub (e.g. http://192.168.8.10:4000). Leave empty to reuse the configured AI-Hub gateway.",
                    },
                    "api_key": {
                        "type": "password",
                        "sensitive": True,
                        "label": "API Key",
                        "default": "",
                        "description": "Optional Bearer token for AI-Hub (stored in secrets.json). Leave empty to reuse the configured AI-Hub key.",
                    },
                    "default_alias": {
                        "type": "tts_alias_select",
                        "label": "Default TTS Alias",
                        "default": "",
                        "description": "TTS alias used when a character names none. The list comes from the AI-Hub (saved URL and key). Empty = first discovered local TTS alias.",
                    },
                    "extra_aliases": {
                        "type": "tts_alias_list",
                        "label": "Extra Aliases",
                        "default": [],
                        "description": "Additional AI-Hub TTS aliases offered to characters — typically cloud aliases while 'Include cloud TTS aliases' is off. Local aliases are always offered.",
                    },
                    "include_cloud": {
                        "type": "bool",
                        "label": "Include cloud TTS aliases",
                        "default": False,
                        "description": "Also auto-discover cloud TTS aliases from AI-Hub (off = local TTS aliases + Extra Aliases only).",
                    },
                    "mode": {
                        "type": "select",
                        "label": "Generation Mode",
                        "choices": ["sync", "async"],
                        "default": "sync",
                        "description": "sync = lowest latency for chat; async = job polling via /v1/jobs.",
                    },
                    "timeout": {
                        "type": "int",
                        "label": "Timeout (s)",
                        "default": 120,
                        "min": 5,
                        "max": 600,
                    },
                },
            },
            "xtts": {
                "label": "XTTS v2",
                "fields": {
                    "url": {"type": "str", "label": "XTTS URL", "default": "http://localhost:8020"},
                    "speaker_wav": {"type": "str", "label": "Speaker WAV", "description": "Custom WAV or built-in: calm_female, female, male"},
                    "language": {"type": "str", "label": "Language", "default": "de"},
                },
            },
            "magpie": {
                "label": "Magpie (NVIDIA Riva)",
                "fields": {
                    "url": {"type": "str", "label": "Magpie URL", "default": "http://localhost:9000"},
                    "voice": {"type": "str", "label": "Voice", "description": "Format: Magpie-Multilingual.{LANG}.{Name}[.{Emotion}]"},
                    "language": {"type": "str", "label": "Language", "default": "de-DE"},
                },
            },
            "f5": {
                "label": "F5-TTS",
                "fields": {
                    "url": {"type": "str", "label": "F5 URL", "default": "http://localhost:7860"},
                    "ref_audio": {"type": "str", "label": "Reference audio", "description": "Path to the WAV file for voice cloning (5–8 seconds recommended)"},
                    "ref_text": {"type": "str", "label": "Reference text", "description": "Transcript of the reference audio (empty = auto-detect)"},
                    "speed": {"type": "float", "label": "Speed", "default": 1.0, "min": 0.1, "max": 3.0, "step": 0.1, "description": "1.0 = normal"},
                    "remove_silence": {"type": "bool", "label": "Remove silence", "default": False},
                    "nfe_steps": {"type": "int", "label": "NFE Steps", "default": 32, "min": 1, "max": 64, "description": "More = better quality, slower"},
                    "custom_cfg": {"type": "text", "label": "Custom Config (JSON)", "description": "Base architecture configuration for all custom models"},
                },
            },
        },
    },
    "skills": {
        "label": "Skills",
        "icon": "🛠",
        "scope": "mixed",
        "world_group": "skills",
        "subsections": {
            # SearX lives in plugins/searx/plugin.yaml — the core names no
            # skill package (plan-skill-plugin-architecture.md R1), and a
            # package carries its own admin section so deleting the folder
            # takes the settings with it.
            "outfit_change": {
                "label": "Outfit Change",
                "scope": "world",
                "fields": {
                    "generate_image": {"type": "bool", "label": "Generate image", "default": True},
                    "language": {"type": "select", "label": "Language", "choices": ["de", "en"], "default": "en"},
                    "max_outfits": {"type": "int", "label": "Max outfits", "default": 10, "min": 1, "max": 100, "description": "Maximum number of stored outfits per character (oldest are removed)"},
                },
            },
        },
    },
    "knowledge": {
        "label": "Knowledge System",
        "icon": "📚",
        "scope": "instance",
        "fields": {
            "daily_summary_days": {"type": "int", "label": "Daily summary days", "default": 7, "min": 1, "description": "Number of past days shown in the system prompt. SYSTEM time (real days)."},
            "batch_size": {"type": "int", "label": "Batch Size", "default": 5, "min": 1},
            "max_input_tokens": {"type": "int", "label": "Max Input Tokens", "default": 12000, "min": 100},
            "max_output_tokens": {"type": "int", "label": "Max Output Tokens", "default": 1500, "min": 100},
            "search_max_candidates": {"type": "int", "label": "Search Max Candidates", "default": 50, "min": 1},
            "search_max_return": {"type": "int", "label": "Search Max Return", "default": 8, "min": 1},
        },
    },
    "relationships": {
        "label": "Relationships",
        "icon": "❤",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "summary_enabled": {"type": "bool", "label": "Analyse sentiment after conversations", "default": True, "description": "After every exchange a small LLM call rates how both sides felt about it (and whether it was romantic). Those ratings move the relationship's feeling, its romantic value and thereby its type. Off: no extra call — a conversation then only adds the fixed default deltas (closeness +2, feeling +0.05 for both)."},
        },
    },
    "social_reactions": {
        "label": "Social Reactions",
        "icon": "👥",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "enabled": {"type": "bool", "label": "Enabled", "default": True, "description": "When a character posts, other characters react to it (runs in the task queue)."},
        },
    },
    "thoughts": {
        "label": "Thoughts",
        "icon": "🧠",
        "scope": "world",
        "world_group": "npcs",
        "fields": {
            "min_turn_gap_seconds": {"type": "int", "label": "Min Turn Gap (s)", "default": 30, "min": 0, "max": 600, "description": "Minimum pause (seconds) between two consecutive thought turns. Keeps the AgentLoop from over-pacing with few characters. Does not apply to in_chat_skip / errors (those have their own backoffs). SYSTEM time."},
            "min_per_char_cooldown_minutes": {"type": "int", "label": "Min Per-Char Cooldown (min)", "default": 5, "min": 0, "max": 240, "description": "Minimum wait (minutes) before the same character gets another real thought turn. Bumps (external triggers like avatar room entry) bypass the cooldown. SYSTEM time."},
            "rut_rest_minutes": {"type": "int", "label": "Rut Rest (min)", "default": 20, "min": 0, "max": 240, "description": "When a character's last 3 thought turns were the same (same tools at the same place, or narration without any tool) and it is alone in its room, its next regular thought turn waits this long. Bumps (a message, a plan falling due, someone entering) bypass the rest, a changed place ends it. 0 = off. SYSTEM time."},
        },
    },
    "intents": {
        "label": "Plans & Tasks",
        "icon": "📌",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "max_active_self": {"type": "int", "label": "Maximum active own plans", "default": 6, "min": 0, "max": 50, "description": "How many of its OWN plans ([INTENT:] markers without by=player) a character keeps open at once. A new plan beyond the limit expires the weakest open one: lowest priority first, then the oldest. Admin-created intents, reflection goals and travel plans do not count. Also enforced on the periodic tick, so existing plans are trimmed too. 0 = unlimited."},
            "max_active_player": {"type": "int", "label": "Maximum active player tasks", "default": 4, "min": 0, "max": 50, "description": "How many tasks the player gave (markers with by=player) a character keeps open at once; beyond it the weakest open task expires (lowest priority, then oldest). Admin-created intents do not count. 0 = unlimited."},
            "player_task_now_ttl_days": {"type": "int", "label": "Immediate player tasks expire after (game days)", "default": 1, "min": 0, "max": 365, "description": "A task the player gave for right now (by=player, when=now) expires after this many GAME days unless it is finished before. 0 = never. Applies to tasks created from now on."},
            "player_task_ttl_days": {"type": "int", "label": "Player tasks expire after (game days)", "default": 7, "min": 0, "max": 365, "description": "An ongoing task the player gave (by=player, standing or on arriving at a place) expires after this many GAME days unless it is finished before. Timed tasks expire one game hour after their time. 0 = never. Applies to tasks created from now on."},
            "self_intent_ttl_days": {"type": "int", "label": "Own plans expire after (game days)", "default": 3, "min": 0, "max": 365, "description": "A plan a character sets itself through an [INTENT:] marker (standing or on arriving at a place) expires after this many GAME days unless it is finished before. 'now' plans expire after one game hour, timed plans one game hour after their time. Player tasks have separate lifetimes; admin-created intents have no automatic lifetime. 0 = own plans never expire. Applies to intents created from now on. GAME time (follows the game clock/factor)."},
        },
    },
    "random_events": {
        "label": "Random events",
        "icon": "🎲",
        "scope": "world",
        "world_group": "story",
        "fields": {
            "enabled": {"type": "bool", "label": "Enabled", "default": True, "description": "Automatic event generation at occupied locations"},
            "base_probability": {"type": "int", "label": "Base probability %", "default": 5, "min": 0, "max": 50, "description": "Probability per hour per location; overridable per location. The generator rolls on a SYSTEM-time hourly tick (real hours, independent of the game-clock factor)."},
            "entry_roll_enabled": {"type": "bool", "label": "Roll-on-Entry", "default": True, "description": "Roll immediately when an avatar/character enters a location, in addition to the hourly tick. Allows events to happen on arrival."},
            "entry_roll_cooldown_minutes": {"type": "int", "label": "Entry Cooldown (min)", "default": 10, "min": 0, "max": 120, "description": "Minimum distance between two roll-on-entry rolls per (character, location). Prevents dice spam on quick in-and-out. SYSTEM time (real minutes)."},
            "entry_roll_jitter_seconds": {"type": "int", "label": "Entry Jitter (s)", "default": 3, "min": 0, "max": 30, "description": "Random delay of 0–N seconds before the event pops up after entry. 0 = immediately; otherwise it feels like something 'happens' after arrival. SYSTEM time."},
            "resolution_proactive": {"type": "bool", "label": "Proactive event resolution", "default": True, "description": "Characters at the affected location automatically try to resolve open disruption/danger events (every 5 minutes)."},
            "resolution_cooldown_minutes": {"type": "int", "label": "Resolution Cooldown (min)", "default": 15, "min": 1, "max": 240, "description": "Minimum distance between two resolution attempts on the same event. SYSTEM time (real minutes)."},
            "resolved_image_linger_minutes": {"type": "int", "label": "Resolved-Image Linger (min)", "default": 30, "min": 0, "max": 240, "description": "How long the 'after' illustration of a resolved disruption/danger event keeps overriding the normal location background before reverting. SYSTEM time (real minutes)."},
        },
    },
    "quests": {
        "label": "Quests",
        "icon": "📜",
        "scope": "world",
        "world_group": "story",
        "fields": {
            "judgement_min_interval_s": {
                "type": "int",
                "label": "Judgement: minimum seconds between checks",
                "default": 30,
                "min": 5,
                "max": 3600,
                "description": "Minimum SYSTEM-time seconds before an open llm_judgement step may ask the judge again after new lines arrive.",
            },
            "judgement_max_per_minute": {
                "type": "int",
                "label": "Judgement: max checks per minute",
                "default": 6,
                "min": 1,
                "max": 120,
                "description": "In-process cap over all open runs on how many llm_judgement checks may be submitted per minute.",
            },
            "auto_enabled": {
                "type": "bool",
                "label": "Automatic quests",
                "default": False,
                "description": "An awake NPC standing next to a player avatar may offer an LLM-written quest (checked every 5 minutes).",
            },
            "max_open_auto_quests": {
                "type": "int",
                "label": "Max open automatic quests",
                "default": 2,
                "min": 0,
                "max": 20,
                "description": "Open automatic quest runs at most (0 = none).",
            },
            "auto_expiry_game_hours": {
                "type": "int",
                "label": "Automatic quest expiry (game hours)",
                "default": 48,
                "min": 1,
                "max": 720,
                "description": "GAME hours after which an automatic quest expires and fails.",
            },
            "max_running_stories": {
                "type": "int",
                "label": "Max running stories",
                "default": 1,
                "min": 0,
                "max": 10,
                "description": "Stories that may run (or stand halted) at once (0 = none). Story quests do not count against the automatic-quest cap.",
            },
        },
    },
    # Temporary NPCs — the automatic half (plan-npc-auto-spawn.md). The manual
    # "+ New NPC" dialog needs none of this; these are the limits the world
    # fills itself within.
    "npc": {
        "label": "NPCs (automatic)",
        "icon": "🧑‍🌾",
        "scope": "world",
        "world_group": "npcs",
        "fields": {
            "auto_spawn_enabled": {
                "type": "bool", "label": "Automatic NPCs", "default": True,
                "description": "Fill a location's NPC slots when the avatar comes near, "
                               "and keep wanderers on the roads. Off = temporary NPCs are "
                               "created by hand only."},
            "max_alive": {
                "type": "int", "label": "Max living NPCs", "default": 10,
                "min": 0, "max": 100,
                "description": "Hard cap on temporary NPCs that are in the world at once. "
                               "Reached = no spawn until the TTL sweep pools one."},
            "max_pool_size": {
                "type": "int", "label": "Max pooled NPCs", "default": 50,
                "min": 0, "max": 500,
                "description": "Size of the recycling pool (FIFO). When it overflows, the "
                               "longest-pooled sheet is deleted for good — with its images "
                               "and 3D model."},
            "wanderer_quota": {
                "type": "int", "label": "Wanderer quota", "default": 3,
                "min": 0, "max": 50,
                "description": "How many travelling NPCs are kept walking between known "
                               "places. They count towards the cap above."},
            "spawn_radius_m": {
                "type": "int", "label": "Approach radius (m)", "default": 150,
                "min": 5, "max": 5000,
                "description": "How close the avatar has to come to a place for its NPC "
                               "slots to be filled. World metres."},
            "spawn_cooldown_game_minutes": {
                "type": "int", "label": "Per-place cooldown (game min)", "default": 10,
                "min": 0, "max": 1440,
                "description": "Minimum GAME time between two spawn checks of the same "
                               "place — walking in and out again does not re-trigger it."},
            "slot_ttl_game_hours": {
                "type": "int", "label": "Slot NPC lifetime (game h)", "default": 12,
                "min": 0, "max": 2400,
                "description": "GAME hours a slot NPC stays before the sweep pools it. "
                               "0 = it stays until an admin removes it."},
            "wanderer_ttl_game_hours": {
                "type": "int", "label": "Wanderer lifetime (game h)", "default": 24,
                "min": 0, "max": 2400,
                "description": "GAME hours a wanderer stays alive even if it never "
                               "arrives anywhere. 0 = no lifetime."},
            "require_assets": {
                "type": "bool", "label": "Only finished NPCs enter the world",
                "default": True,
                "description": "An NPC is placed only once it has a profile image, a "
                               "3D model for its worn outfit and an outfit description. "
                               "Until then it waits out of sight while a background job "
                               "renders the missing pieces. Off = it appears at once, "
                               "possibly without a face or a figure."},
            "body_source": {
                "type": "select", "label": "Body of new NPCs from",
                "choices": ["picture", "sliders"],
                "choice_labels": {"picture": "Picture (views, mesh and rig on the hub)",
                                  "sliders": "Sliders (from the description, on this server)"},
                "default": "picture",
                "description": "Where the unclothed body of a new temporary NPC comes from. "
                               "Sliders: set from gender, age, height and the appearance text, "
                               "ready in about half a minute without a hub job. The dressed "
                               "figure is made from the portrait either way. Undressed, a "
                               "slider body is bald. NPCs under 18 or without an age keep "
                               "the picture way; existing NPCs stay as they are."},
            "action_tick_enabled": {
                "type": "bool", "label": "NPC action tick", "default": True,
                "description": "Let living NPCs change room and activity on their own, "
                               "guided by a small LLM turn. Off = they keep doing their "
                               "standing task where they were placed."},
            "action_interval_game_minutes": {
                "type": "int", "label": "Action interval (game min)", "default": 30,
                "min": 1, "max": 1440,
                "description": "Minimum GAME time between two action turns of the SAME "
                               "NPC. Lower = a livelier place and more LLM calls."},
            "action_batch": {
                "type": "int", "label": "NPCs per action tick", "default": 2,
                "min": 1, "max": 20,
                "description": "How many NPCs at most get an action turn in one check. "
                               "The cap on how much the tick can cost per minute."},
            "conversation_mode": {
                "type": "select", "label": "NPC conversations",
                "choices": ["off", "turns", "scene"], "default": "turns",
                "description": "How temporary NPCs talk to each other at a place the "
                               "avatar is at. turns: the action tick may open a "
                               "conversation and the replies run one turn at a time "
                               "(task npc_talk). scene: one small director call writes a "
                               "short exchange per room (task npc_scene). off: NPCs only "
                               "answer when addressed."},
            "scene_interval_game_minutes": {
                "type": "int", "label": "Scene interval (game min)", "default": 45,
                "min": 1, "max": 1440,
                "description": "Minimum GAME time between two director scenes in the "
                               "SAME room (scene mode)."},
            "scene_batch": {
                "type": "int", "label": "Rooms per scene tick", "default": 1,
                "min": 1, "max": 10,
                "description": "How many rooms at most get a director scene in one check."},
            "scene_max_npcs": {
                "type": "int", "label": "NPCs per scene", "default": 3,
                "min": 2, "max": 5,
                "description": "Participants of one director scene."},
        },
    },
    "game": {
        "label": "Game",
        "icon": "🎮",
        "scope": "world",
        "world_group": "gameplay",
        "fields": {
            "travel_speed_m_s": {
                "type": "float",
                "label": "Travel speed (m/s)",
                "default": 1.5,
                "min": 0.1,
                "max": 20,
                "step": 0.1,
                "description": "Walking speed in world metres per REAL second on "
                               "neutral ground (1.5 m/s ≈ a human walking pace); "
                               "the game clock's speed factor does not change it. "
                               "The terrain type scales it: a journey segment is "
                               "walked at speed × the terrain's speed_factor. "
                               "Existing journeys keep the speed they started with.",
            },
            "max_step_height_m": {
                "type": "float",
                "label": "Max step height (m)",
                "default": 0.4,
                "min": 0.05,
                "max": 5,
                "step": 0.05,
                "description": "How high a single step up or down may be "
                               "before the ground stops a walker, in world "
                               "metres (0.4 m ≈ a high kerb). It applies to "
                               "height changes over less than a metre — a "
                               "wall, a ledge, the rim of a crater. Longer "
                               "rises are judged by the slope limit instead.",
            },
            "max_slope_deg": {
                "type": "float",
                "label": "Max slope (degrees)",
                "default": 40.0,
                "min": 10,
                "max": 89,
                "step": 1,
                "description": "How steep the ground may get before a walker "
                               "cannot climb it any more, in degrees from the "
                               "horizontal (40° is a scramble, still "
                               "walkable). It applies to height changes over "
                               "a metre or more; shorter ones are judged by "
                               "the step height instead.",
            },
            "default_terrain_kind": {
                "type": "str",
                "label": "Default terrain kind",
                "default": "grass",
                "description": "Ground of the unpainted world — a kind from the "
                               "terrain-type catalog.",
            },
            "hearing_radius_m": {
                "type": "float",
                "label": "Hearing radius (m)",
                "default": 20.0,
                "min": 1,
                "max": 500,
                "step": 1,
                "description": "How far a spoken line carries OUTSIDE every "
                               "location, in world metres (20 m ≈ calling "
                               "across a clearing). Everyone in the open within "
                               "that circle hears it; a whisper still reaches "
                               "its addressee only. Inside a location the walls "
                               "decide instead — this value is ignored there.",
            },
            "discovery_range_m": {
                "type": "float",
                "label": "Discovery range (m)",
                "default": 50.0,
                "min": 0,
                "max": 1000,
                "step": 1,
                "description": "How close a traveller has to come to a location "
                               "before it is discovered and added to their known "
                               "places, in world metres. 0 switches discovery "
                               "off — locations then only become known by other "
                               "means.",
            },
            # --- Far backdrop (mountains and skylines at the horizon, § A17) ---
            "backdrop_enabled": {
                "type": "bool",
                "label": "Far backdrop",
                "editor": "atmosphere",
                "default": False,
                "description": "Draw the backdrop sections at the horizon of "
                               "the 3D world. PURE OPTICS — they block nothing "
                               "and are never walked to; what keeps a traveller "
                               "out of the distance is painted impassable "
                               "terrain. The silhouettes follow the camera at a "
                               "fixed distance, so they look the same in a "
                               "200 m world and a 16 km one.",
            },
            "backdrop_sections": {
                "type": "json_str",
                "label": "Backdrop sections",
                "editor": "atmosphere",
                "default": [],
                "description": "What stands at the horizon, one section per "
                               "part of it (app/core/backdrop.py, contract "
                               "§ A17): its directions, a mountain ridge or a "
                               "city skyline, height, seed and the skyline's "
                               "dials. A direction belongs to at most one "
                               "section, free ones stay empty; the only "
                               "section may stand all around.",
            },
        },
    },
    "ui": {
        "label": "UI / Image Downscaling",
        "icon": "🎨",
        "scope": "instance",
        "fields": {
            "_grp_downscale": {"type": "group_header", "label": "Image Downscaling"},
            "downscale_enabled": {
                "type": "bool",
                "label": "Downscale enabled",
                "default": True,
                "description": "Re-encode generated item images at a lower resolution after the backend returns them. Location backgrounds (day/night/scene) keep their full resolution; only the on-disk copy shrinks.",
            },
            "downscale_item_max_dim": {
                "type": "int",
                "label": "Item max dimension (px)",
                "default": 512,
                "min": 128,
                "max": 4096,
                "description": "Longest side after downscale for item images (shared/items/). Aspect ratio preserved, PNG/alpha intact (rembg output not damaged).",
            },
            "_grp_migrate": {"type": "group_header", "label": "Migrate existing images"},
            "_action_dryrun_items_current": {
                "type": "button",
                "label": "Dry-run (items, this world + shared)",
                "endpoint": "/admin/image-postprocess/dryrun?scope=item&world_scope=current",
                "method": "POST",
                "description": "Scan shared/items/ + the active world's worlds/<w>/items/ without writing. Outfit-pieces and other items both live there.",
            },
            "_action_dryrun_items_all": {
                "type": "button",
                "label": "Dry-run (items, ALL worlds + shared)",
                "endpoint": "/admin/image-postprocess/dryrun?scope=item&world_scope=all",
                "method": "POST",
                "description": "Scan shared/items/ + every per-world items dir.",
            },
            "_action_migrate_items_current": {
                "type": "button",
                "label": "Migrate items now (this world + shared)",
                "endpoint": "/admin/image-postprocess/migrate?scope=item&world_scope=current",
                "method": "POST",
                "confirm": "Re-encode item images in shared/items/ + the active world's items dir. Originals are not kept. Continue?",
            },
            "_action_migrate_items_all": {
                "type": "button",
                "label": "Migrate items now (ALL worlds + shared)",
                "endpoint": "/admin/image-postprocess/migrate?scope=item&world_scope=all",
                "method": "POST",
                "confirm": "Re-encode item images across shared/ AND every per-world items dir. Continue?",
            },
        },
    },
    "content_marketplace": {
        "label": "Content Marketplace",
        "icon": "📦",
        "scope": "instance",
        "fields": {
            "cache_ttl_minutes": {
                "type": "int",
                "label": "Cache TTL (minutes)",
                "default": 60,
                "min": 0,
                "max": 1440,
                "description": "How long each catalog response is cached locally. 0 = always re-fetch. SYSTEM time.",
            },
            "max_pack_mb": {
                "type": "int",
                "label": "Max pack size (MB)",
                "default": 500,
                "min": 1,
                "max": 4096,
                "description": "Size cap for a single pack download. The pack streams into a temp file under the world's .cache dir, never into memory, and a larger download is aborted mid-stream. Raise this for big location or collection packs.",
            },
            "allow_install_url": {
                "type": "bool",
                "label": "Allow ad-hoc URL install",
                "default": False,
                "description": "Permit installing a pack from any URL (not just catalog entries). Off by default.",
            },
        },
        "sub_arrays": {
            "catalogs": {
                "label": "Catalogs",
                "item_label_field": ["name", "url"],
                "fields": {
                    "name": {
                        "type": "str",
                        "label": "Display name",
                        "default": "",
                        "description": "Shown in the marketplace dropdown.",
                    },
                    "url": {
                        "type": "str",
                        "label": "Catalog URL",
                        "default": "",
                        "description": "Catalog repository URL — the packs live in the repository's RELEASES (one 'packs-<type>' release per pack type, managed by Publish). Examples: https://github.com/<org>/<repo> (must be public) — or Forgejo: http(s)://<host>/<owner>/<repo> (may be private, with a token).",
                    },
                    "auth_token": {
                        "type": "password",
                        "label": "Auth token",
                        "sensitive": True,
                        "default": "",
                        "description": "Needed to PUBLISH (write access to the repository's releases; GitHub fine-grained PAT: Contents read and write) and to read a private Forgejo catalog. Bare token gets prepended with 'token '; an already-prefixed value (e.g. 'Bearer xyz') is used as-is.",
                    },
                    "enabled": {
                        "type": "bool",
                        "label": "Enabled",
                        "default": True,
                    },
                },
            },
        },
    },
    "messaging_frame": {
        "label": "Messaging frame (phone chat layout)",
        "icon": "📱",
        "scope": "world",
        "world_group": "messaging",
        "fields": {
            "prompt": {
                "type": "text",
                "label": "Image prompt",
                "default": "photorealistic modern smartphone, isolated on white, screen is pure chroma green, centered, no person, no reflection, top-down product photo",
                "description": "Description of the frame. Important: 'pure green screen' / 'chroma green' for the display area — otherwise the chroma key cannot detect it. Fantasy example: 'ornate magical mirror, gold frame, mirror surface pure green, no reflection'",
            },
            "_grp_actions": {"type": "group_header", "label": "Action"},
            "_action_generate": {
                "type": "button",
                "label": "Generate frame",
                "endpoint": "/world/messaging-frame/generate",
                "method": "POST",
                "body_from": ["prompt"],
                "preview_url": "/world/messaging-frame.png",
                "description": "Generates the frame image (~30-90s). Rendered on the 'frame' chain (Media Generation → Routing). The old image is overwritten. On failure (green region not detectable) adjust the prompt and try again.",
            },
            "_preview": {
                "type": "image_preview",
                "label": "Current frame",
                "url": "/world/messaging-frame.png",
                "meta_url": "/world/messaging-frame",
                "description": "The currently stored frame (the transparent display area may show as a checkerboard in the browser).",
            },
            "_action_delete": {
                "type": "button",
                "label": "Remove frame",
                "endpoint": "/world/messaging-frame",
                "method": "DELETE",
                "confirm": "Really remove the frame? The phone chat layout then falls back to the default CSS frame.",
            },
        },
    },
    "game_calendar": {
        "label": "Game calendar",
        "icon": "🗓️",
        "scope": "world",
        "world_group": "calendar",
        "fields": {
            "_calendar_note": {"type": "note", "text": (
                "Game time is a WORLD calendar of seasons and days — there are "
                "no real dates, no months and no timezone in it. A point in "
                "game time is a count of seconds since Year 1, Day 1, 00:00, "
                "and season/day/hour are derived from the calendar below.\n"
                "Changing season lengths therefore RE-LABELS existing "
                "timestamps: the stored seconds stay untouched, so every "
                "distance (travel times, flag lifetimes, memory windows) is "
                "preserved — but an old stamp may now read as a different "
                "season or day.")},
            "week_days": {
                "type": "str",
                "label": "Weekday names",
                "default": "",
                "description": "Comma-separated weekday names, e.g. "
                               "'Moonday, Sunday, Fireday'. Empty = the world "
                               "has no weeks: no weekday in labels or prompts, "
                               "and schedules cannot use a weekday field. The "
                               "week length is simply the number of names.",
            },
            "year_label": {
                "type": "str",
                "label": "Year label",
                "default": "Year {n}",
                "description": "Display pattern for the year, '{n}' is the "
                               "1-based year number. Empty = the year is "
                               "hidden everywhere (labels then read "
                               "'Summer, day 17 · 14:23').",
            },
            "day_bucket_noon": {
                "type": "int",
                "label": "Morning ends at (hour)",
                "default": 12,
                "min": 0,
                "max": 23,
                "description": "Boundary morning → afternoon INSIDE daylight. "
                               "Night is decided first, by the season's "
                               "sunrise/sunset — these two hours only split "
                               "the lit part of the day into morning / "
                               "afternoon / evening.",
            },
            "day_bucket_evening": {
                "type": "int",
                "label": "Afternoon ends at (hour)",
                "default": 17,
                "min": 0,
                "max": 23,
                "description": "Boundary afternoon → evening inside daylight. "
                               "Should be later than 'Morning ends at'; from "
                               "the season's sunset onwards the bucket is "
                               "'night' regardless.",
            },
        },
    },
    "game_seasons": {
        "label": "Game calendar — seasons",
        "icon": "🗓️",
        "scope": "world",
        "world_group": "calendar",
        "nav_sub": True,
        "is_array": True,
        "item_label_field": "name",
        "description": (
            "A season defines how long it lasts, when the sun is up — and what "
            "the world feels like while it lasts. Temperature and weather are "
            "the ATMOSPHERE OF THE SEASON, not of the world: there is no "
            "world-wide weather switch, the season in effect decides. The LLM "
            "receives them together with the game time, as the "
            "<code>game_weather</code> prompt variable, and they are soft "
            "hints only — no code reacts to them, the model decides how to "
            "play them."
        ),
        "fields": {
            "key": {
                "type": "str",
                "label": "Key",
                "required": True,
                "description": "Stable id referenced by rules and schedules "
                               "(e.g. 'summer'). Renaming it breaks every "
                               "rule that names the season — change the "
                               "display name instead.",
            },
            "name": {
                "type": "str",
                "label": "Name",
                "required": True,
                "description": "Display name shown in labels and prompts. "
                               "Localizable via name_<lang> fields.",
            },
            "days": {
                "type": "int",
                "label": "Days",
                "default": 30,
                "min": 1,
                "max": 1000,
                "description": "Length of this season in game days. The year "
                               "length is the sum over all seasons.",
            },
            "sunrise": {
                "type": "str",
                "label": "Sunrise (HH:MM)",
                "default": "06:00",
                "description": "Start of daylight in this season — used by "
                               "night/day rules, the day bucket and the 3D "
                               "lighting. Invalid values fall back to 06:00.",
            },
            "sunset": {
                "type": "str",
                "label": "Sunset (HH:MM)",
                "default": "18:00",
                "description": "End of daylight in this season. From this "
                               "time on it is night again. Invalid values "
                               "fall back to 18:00.",
            },
            "temperature": {
                "type": "select",
                "label": "Temperature",
                "choices": list(TEMPERATURE_LEVELS),
                "default": "mild",
                "description": "How cold or warm the world is during this "
                               "season. Reaches the chat LLM with the game "
                               "time; the model decides what that means for "
                               "clothing and behaviour.",
            },
            "weather": {
                "type": "select",
                "label": "Weather",
                "choices": list(WEATHER_KINDS),
                "default": "dry",
                "description": "The season's prevailing weather. A hint for "
                               "the LLM, not a simulation — there is no "
                               "per-day weather roll.",
            },
            "weather_note": {
                "type": "str",
                "label": "Weather note",
                "default": "",
                "placeholder": "e.g. often fog in the morning, thunderstorms "
                               "in the afternoon",
                "description": "Free text appended to the atmosphere line "
                               "verbatim — use it for anything the two "
                               "dropdowns cannot say. Empty = nothing extra.",
            },
        },
    },
}


def get_schema() -> dict:
    """Return the full schema for the admin API.

    Skill packages contribute their own subsections under ``skills`` —
    injected at read time, so a removed package takes its settings
    section with it (no orphaned config UI).
    """
    # Lazy (the app.plugins package __init__ pulls in the loader and
    # app.skills.base, far too much for this data module at import time)
    # but NOT swallowed: a broken registry import must fail loudly instead of
    # silently dropping every package's settings section.
    from app.plugins.registry import config_subsections
    subs = config_subsections()
    if not subs:
        return SECTIONS
    schema = copy.deepcopy(SECTIONS)
    schema.setdefault("skills", {}).setdefault("subsections", {}).update(
        copy.deepcopy(subs))
    return schema


_PSEUDO_FIELD_TYPES = ("note", "group_header")


def field_default(section: str, *keys: str) -> Any:
    """The schema default of one field — the ONE source for its fallback.

    The path is section > optional subsection > field, e.g.
    ``field_default("thoughts", "min_per_char_cooldown_minutes")`` or
    ``field_default("tts", "xtts", "url")``. Covered are a section's
    ``fields``, its ``subsections.<x>.fields`` and the skill packages'
    subsections that ``get_schema()`` injects under ``skills``.

    Raises ``KeyError`` when the field is missing, has no ``default``, or is a
    pseudo field (name starting with ``_`` or type ``note``/``group_header``).
    The value is a copy, so a caller can never mutate the schema.
    """
    if not keys:
        raise KeyError(section)
    *subs, name = keys
    node = SECTIONS.get(section)
    if not isinstance(node, dict):
        raise KeyError(section)
    for sub in subs:
        subsections = dict(node.get("subsections") or {})
        if section == "skills":
            # Package subsections win on collision, as in get_schema().
            # Lazy for the same reason as there, and just as loud.
            from app.plugins.registry import config_subsections
            subsections.update(config_subsections())
        node = subsections.get(sub)
        if not isinstance(node, dict):
            raise KeyError(".".join((section,) + tuple(keys)))
    fdef = (node.get("fields") or {}).get(name)
    if (name.startswith("_") or not isinstance(fdef, dict)
            or fdef.get("type") in _PSEUDO_FIELD_TYPES or "default" not in fdef):
        raise KeyError(".".join((section,) + tuple(keys)))
    return copy.deepcopy(fdef["default"])


def iter_restart_required_paths() -> list:
    """Collect all schema paths marked ``requires_restart: true``.

    Return dotted paths corresponding to a loaded config dict, e.g.
    ``server.cors_origins`` or ``providers[*].api_url`` (a wildcard for
    every array item).
    """
    paths = []

    def _walk_fields(fields: dict, prefix: str) -> None:
        for fkey, fdef in (fields or {}).items():
            if not isinstance(fdef, dict):
                continue
            if fdef.get("requires_restart") is True:
                paths.append(f"{prefix}.{fkey}" if prefix else fkey)

    for skey, sdef in get_schema().items():
        if not isinstance(sdef, dict):
            continue
        if sdef.get("is_array") or sdef.get("is_dict"):
            _walk_fields(sdef.get("fields"), f"{skey}[*]")
            for arrkey, arrdef in (sdef.get("sub_arrays") or {}).items():
                _walk_fields(arrdef.get("fields"), f"{skey}[*].{arrkey}[*]")
        else:
            _walk_fields(sdef.get("fields"), skey)
            for arrkey, arrdef in (sdef.get("sub_arrays") or {}).items():
                _walk_fields(arrdef.get("fields"), f"{skey}.{arrkey}[*]")
    return paths
