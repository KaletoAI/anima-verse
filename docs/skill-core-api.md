# Core-Schnittstellen für Skill-Pakete

Kuratierte Referenz der Core-APIs, die Skill-Pakete aufrufen dürfen. Gegenstück zu
`docs/plugins.md` (deklaratives Paketformat): Dieses Dokument beschreibt die
**imperative** Seite — was ein Verb zur Laufzeit rufen kann.

Regeln (`development_instructions/done/plan-skill-plugin-architecture.md`):
- **Richtung:** Pakete rufen Core — das Core referenziert niemals ein Paket (R1).
- **Nur öffentliche Namen.** Ein `_privater_name` aus einem Core-Modul ist kein
  Vertrag. Wer einen braucht, lässt ihn zuerst öffentlich machen und hier eintragen.
- **Pflege-Pflicht:** Jede Migration ergänzt hier die Schnittstellen, die sie nutzt
  oder neu schafft. Jeder R5-Entscheid „bleibt Core-Engine" bekommt hier seinen
  Eintrag. Die Liste ist kuratiert, nicht automatisch vollständig.
- Skills interagieren untereinander NIE direkt, nur über dieses Core-Vokabular (R6).

Die Signaturen unten sind gegen den Code geprüft; `scripts/smoke_docs_skill_core_api.py`
importiert jeden genannten Namen und vergleicht die dokumentierten Parameternamen mit
`inspect.signature`.

Status-Legende: ✅ = von Paketen genutzt und stabil · ⚠ = existiert, wird von
Built-ins genutzt, aber noch nicht als Paket-API gehärtet.

## Deklarativ (Manifest, kein Code)

Siehe `docs/plugins.md`: Verben (`skills`), LLM-Templates (`templates.llm`),
Character-Template-Fragmente (`templates.character` + `apply_to`), Admin-Config
(`config_schema`), Flag-Lebenszyklen (`state_flags`), UI-Bündelung
(`capability_label`), Default-Aktivierung (`default_enabled`), Spezies-Inhalte
(`body_slots`/`piece_slots`/`silhouette`), Abhängigkeiten (`requires`/`conflicts`).

## Tool results and ordering — `app.skills.base`

Plugins may import `ToolRefusal` from `app.skills.base` and return it when a
tool refuses the requested action. Its constructor is
`ToolRefusal(reason: str, *, correction_tools: tuple[str, ...] = ())`.
The result is a `str` subclass: ordinary tool consumers receive readable
`Error: <reason>` text, while the room-chat dispatcher can inspect its
`correction_tools` tuple without interpreting prose.

`correction_tools` contains public tool names that could correct this refusal;
derive optional capability names from the existing provider registry rather
than naming another package in core code. The dispatcher offers only declared
tools that are actually available, for at most one intent-LLM correction round.
It does not repeat any tool already attempted in the original batch, including
terminal refusals. Inferred solo pose markers and state extraction cannot undo
an active pair interaction; an explicit new action can still end it. An unavailable
correction or a refused correction remains visible through the existing failure
feedback; returning this result is not a guarantee that another tool will run.
Declare nonempty `correction_tools` only when the refused call made **no side
effects**. A terminal refusal may have recorded bookkeeping (such as a failed
invitation row); it must leave `correction_tools` empty and is not retried.
Do not report a successfully completed requested action as a refusal.

`ToolSpec.run_before: tuple[str, ...] = ()` declares public peer-tool names
that must execute after this tool when both occur in the same room-chat reply.
The dispatcher stably orders matching calls; it does not suppress either action
or carry the ordering into later turns. Resolve optional peer names through the
existing capability provider rather than hardcoding package dependencies.

## Sperren — `app.core.keyed_lock` ✅ (Pflicht für Profil-Schreiber)

`save_character_profile` schreibt den **ganzen** `profile_json`-Blob. Seit die Routen
im Threadpool laufen, serialisiert nichts mehr zwei Threads im selben Handler — ein
ungesichertes Read-Modify-Write verschluckt stillschweigend die Felder, die ein
anderer Thread dazwischen geschrieben hat.

```python
from app.core.keyed_lock import keyed_lock

with keyed_lock("character_profile", name):
    profile = get_character_profile(name)
    profile["is_training"] = True
    save_character_profile(name, profile)
```

`keyed_lock(namespace, key)` liefert eine **re-entrante** `threading.RLock` pro
(Namespace, Key). Derselbe Thread darf denselben Key erneut betreten, ein anderer
wartet weiter. Re-Entranz macht zwei VERSCHIEDENE Keys nicht sicher — deshalb die
**Lock-Reihenfolge**:

1. Plätze vor Profil: `keyed_lock("places", location_id)` wird VOR
   `keyed_lock("character_profile", name)` genommen, nie umgekehrt.
2. Zwei Charakter-Profile nur in **sortierter Namensreihenfolge** — und dafür gibt es
   genau einen sanktionierten Weg: `app.core.interaction_engine.pair_profile_locks(a, b)`.
3. Ein Profil-Lock wird **nie über einen LLM-/HTTP-/Bild-Call oder ein `sleep`**
   gehalten. Wer danach noch schreiben muss, nimmt das Lock erneut.

Durchgesetzt von `scripts/smoke_profile_rmw_lock.py` (reiner AST-Check, keine DB):
ein `get_character_profile(X)` mit folgendem `save_character_profile(X, …)` in
derselben Funktion muss innerhalb eines `with keyed_lock("character_profile", …)`
stehen. Ausnahmen stehen dort in einer `ALLOWLIST`, jede mit Begründung.

## Zustands-Flags — `app.models.character` ✅

| Funktion | Semantik |
|---|---|
| `set_state_flag(character_name, flag, value)` | Generischer Setter; stempelt `state_flag_since[flag]` (Basis für TTL-Zerfall) |
| `get_state_flags(character_name) -> Dict[str, bool]` | Alle Kern-Flags als Dict (is_sleeping/is_wet/is_intimate/decency_exempt) |
| `stamp_state_flag_since(character_name, flag)` | Baseline-Stempel für ein bereits gesetztes Flag |
| `set_is_wet / set_is_intimate / set_decency_exempt(character_name, value)` | Flag-spezifische Delegates (Kern-Vokabular; auch von Rules/Routen genutzt) |
| `set_is_sleeping(character_name, value, *, _prop_execution="")` | The same delegate for `is_sleeping`; with value True an awake character may go to bed instead (`take_bed_to_sleep`, below). `_prop_execution` is core-internal: the bed's sleep action passes its execution id so the flag is set in place — no go-to-bed detour, no interruption of its own run, and the bed place it holds is kept. Packages never pass it |
| `enter_offmap_sleep(character_name) -> bool` / `wake_from_offmap(character_name) -> bool` | Sleep-Paket: Off-Map-Übergang (Rückkehr zum Vor-Schlaf-Ort beim Wecken). Auto-Sleep im Agent-Loop und die B1-Wake-Regel schreiben dasselbe Vokabular — das Paket ist nur ein Auslöser |

Lebenszyklus (Prompt-Zeile, TTL, Location-Reset) NICHT selbst bauen — deklarativ über
`state_flags` im Manifest; der Executor (`app/core/flag_lifecycle.py`) ruft zum
Auto-Clear das `cleared_by`-Verb des Pakets.

## Stats — `app.core.stat_effects` + Template-Deklaration ✅

Stats sind vollständig template-getrieben (`store=status_effects`-Felder; Pakete
steuern eigene Stats per Character-Template-Fragment bei). Der Core kennt keinen
Stat-Namen.

| Mechanismus | Semantik |
|---|---|
| Feld-Deklaration `bar_hourly` (+`bar_hourly_sleeping`) | Natürliche Steigung/Senkung pro Stunde — führt der stündliche Status-Tick aus (`app.core.activity_engine.apply_hourly_status_tick(character_name)`) |
| Feld-Deklaration `hint` / `hint_thresholds` | Semantik für den LLM-Evaluator und Prompt-Hinweise |
| `evaluate_stat_effects(character_name, situation_text, *, source, per_hour=False, elapsed_min=0.0) -> Dict[str, int]` | EINE LLM-Runde gegen alle deklarierten Stats; der Text ist Paket-Policy. `per_hour=True` skaliert auf die verstrichene Zeit |
| Aktivitäts-Tick (automatisch) | Der Agent-Loop bewertet die LAUFENDE Freitext-Aktivität gegen alle Stats — kein Library-Lookup; für jedes Paket nutzbar (Workout ⇒ Stamina-Deklaration + Hints genügen) |
| `app.models.character.adjust_status_effects(character_name, deltas, source='')` | Direkte Deltas ohne LLM-Runde (clamped 0–100) |
| `build_stat_list(character_name, *, profile=None, config=None, excluded=frozenset()) -> (enabled, text)` | All status values of a character as prompt bullets (`- key, currently N/100, rests at B — hint`) from its template — for a package prompt that lets the values matter without naming any. `(False, "")` when the feature is off or there are none |

RP chat uses a separate, event-addressed contract: `stat_results`, documented
in [LLM templates](llm-templates.md#chat-state-extraction-contract). The generic
`stat_effects` task still returns flat `{"stats": {"<key>": delta}}` for
activity/nonchat situations. Hourly drift, activity ticks, item effects, rewards
and skill costs do not acquire Influence multipliers or the chat budget.

## Character effects — `app.core.effect_application` ⚠

| Function | Contract |
|---|---|
| `apply_character_effects(name, effects, now, *, source='') -> dict` | Apply typed effects to one character's profile under its `keyed_lock("character_profile", name)` (takes the lock itself; re-entrant, so a caller may already hold it). `effects` is a list of dicts with `id` and `type`: `stat_delta` (`stat`, `amount`; only an existing template stat, clamped 0–100), `mood` (`mood`), `condition_add` (`condition_id`, `duration_game_s` — 0 = never expires on its own, `repeat` `refresh`/`ignore`, `source`) and `condition_remove` (`condition_id`). `now` is the `GameTime` stamped into a new condition. An effect naming an unknown stat or a condition id that is not an enabled prompt filter (`load_filters`) is silently dropped. Returns `{profile, changes, results}` (`results` keyed by effect `id`, each with `applied`); the state-change record and sync are delivered after all locks are released |

## Stat rules — `app.core.stat_rules` ⚠

Rules resolve template seeds, whole-entry world overrides and character config.
Only keys declared by the character's template are returned. Character config
`<key>_hourly` and `<key>_baseline` numbers (numeric strings accepted) override the corresponding values;
empty or null baseline values keep the resolved default. Settings use the shared
`shared/stats/settings.json` seed and whole-value world overrides.

| Function | Semantics |
|---|---|
| `field_rule(field) -> dict` | Normalize `bar_hourly`, `bar_baseline`, `bar_pull` (clamped 0..1), `bar_rates`, and `hint_thresholds` |
| `template_rules(template) -> dict` | Template seeds keyed by stat |
| `rules_for_template(template) -> dict` | Seeds replaced by world entries for declared keys |
| `rules_for_character(name, *, profile=None, config=None) -> dict` | Effective rules including character config |
| `seed_rule(key) -> dict | None` | Seed from the first declaring template, sorted by name |
| `world_stat_overrides() -> dict` | Normalized world entries |
| `save_stat_override(key, rule) -> bool` | Save a complete replacement entry |
| `delete_stat_override(key) -> bool` | Restore the template seed |
| `shipped_settings() -> dict` | Shared settings seed |
| `get_setting(name)` | Effective setting; unknown names raise `ValueError` |
| `settings_with_source() -> dict` | Each setting's `value`, `shipped`, and `source` (`shared` or `world`) |
| `save_setting(name, value) -> bool` | Save a whole-value override; reject unknown names |
| `delete_setting(name) -> bool` | Restore the shared setting; reject unknown names |
| `round_half_away(x) -> int` | Nearest integer, ties away from zero |
| `invalidate()` | Clear the storage-directory/shared-file snapshot; saves and deletes call this automatically |

## Active states — `app.core.prompt_filters` ⚠

| Function | Semantics |
|---|---|
| `is_state_active(name, state_id, *, profile=None) -> bool` | Enabled state active through its profile tag OR expression, using the same evaluator as triggered filters. A ContextVar guard returns false for a state already being evaluated, including indirect cycles. |

Condition expressions also accept `at_home`, `offmap`, `travelling`,
`location_danger>N` (also `<` and `=`), `state:<id>`, and `exposed:<group id>` /
`covered:<group id>` (an extension group under the worn pieces, `extension_rig.cover_state_for`: `exposed:` only
uncovered, `covered:` covered or hidden; a group the character does not have even unclothed —
`rig_groups_unclothed` — is false for both). Location atoms read the
character's own current location/position, even during target access checks.

A state never fires on a stat the character does not have (inside
`app.core.activity_engine.missing_stats_fail()` a missing stat is "not met"); rule
conditions keep "missing counts as 100".

## Field overrides — `app.core.field_overrides` ✅

A template field with `"state_override": true` (a `select` stored in the profile, see
`docs/plugins.md` → Character-Template-Fragmente) can be overridden by a state's
`field_overrides`. Packages read such a field ONLY through these calls, never as
`profile[key]` — the stored value is not what is in effect while a state sets it.

| Function | Semantics |
|---|---|
| `effective_field(profile, key, *, strict=False)` | `(value, source)`: the override of the latest-started active state, else the stored value, else the template default. `source` is the override info `{value, state, label, icon}` or `None`. A key that is no overridable field yields the stored value. |
| `active_overrides(profile, *, strict=False, fields=None)` | `{key: {value, state, label, icon}}` for every field some active state overrides. Ties on the start go to the alphabetically first state id; a value the field no longer offers is ignored. |
| `app.core.stat_boosts.active_states(profile, *, now=None, strict=False)` | Yields `(state, entry, remaining_hours)` for every enabled, unexpired state carried as a tag in `active_conditions` — the one loop stat boosts and field overrides both read. Expression-triggered states are not listed. |
| `app.models.character_template.state_override_fields()` | The overridable fields of all templates as `{key, label, label_de, options: [{value, label, label_de}]}` (first template by file name wins a key), for labels in a package's own texts. |
| `app.models.character_template.template_field_keys(name)` | The field keys of one template, package fragments merged, cached with the template cache — the cheap "does this character have field X" for per-poll callers. |

## Name badges — capability `character.name_badges` ✅

Small icons behind a character's name: in the chat's address chips
(`/play/scene` → `present_badges {name: [badge]}`) and in the 3D name tag
(worldmap row `badges`, `docs/schnittstellen-3d.md`). The core names no badge;
a package contributes with
`register_provider("character.name_badges", fn, owner="<package id>", multiple=True)`,
called as `fn(name, profile) -> [{"icon": str, "title": str, "title_<lang>"?: str}]`.
`app.core.name_badges.badges_for(name, *, profile=None, lang="en")` collects
them in registration order and resolves the title with `i18n.localized` in the
avatar's language; a contributor that raises or answers no list is skipped, an
entry without an icon dropped. Answer `[]` for a character the badge does not
concern — this runs on every 3-second poll for every character, so keep it to
profile reads (no DB query per call).

## Client features — capability `client.features` ✅

Client behaviour the core ships but offers only when a package switches it on.
The core keeps a closed catalogue of feature words (`app.core.client_features.KNOWN`,
today `section_view`: the native client's section view window on key `X`) and
names no package; a package contributes with
`register_provider("client.features", fn, owner="<package id>", multiple=True)`,
called as `fn() -> iterable[str]`. `app.core.client_features.enabled()` collects
every contributor and answers the catalogue words named, sorted and
de-duplicated; a contributor that raises counts as nothing (logged), a word
outside the catalogue is ignored with one warning. The list reaches the native
client as the worldmap root field `client_features`
(`docs/schnittstellen-3d.md`, § A1.3). It runs on every 3-second poll, so
answer a constant list.

## Section view drawings — capability `section_view.art` ✅

What the native client's section view draws for a channel and the part in it.
The core draws a neutral tube and capsule and names no package or channel; a
package contributes data with
`register_provider("section_view.art", fn, owner="<package id>", multiple=True)`,
called as `fn() -> {"channels": [entry, ...], "parts": [entry, ...]}` — a channel
entry is matched by its `ids` (channel ids as declared), a part entry by its `ops`
(chain op names). Layers are polygons, lines and ellipses in normalised coordinates
that the client stretches onto the scene's real measures every frame.
`app.core.section_art.payload()` collects every contributor, keeps only what the
schema allows (one warning per contributor for what it drops; a raising contributor
counts as nothing) and `GET /play/section-art` serves it with an ETag. Schema and
coordinates: `docs/schnittstellen-3d.md` § A1.10. Called on request, so reading a
data file per call is fine.

## World item actions — capability `item.actions` ✅

Extra actions offered in the world-item click menu alongside the core actions
(`look`, `take`, `read`). The core names no package (R1); a package contributes
with `register_provider("item.actions", fn, owner="<package id>", multiple=True)`.
The provider is called as `fn(viewer, item, placement) -> list[dict]` where each
entry carries `{"id": str, "label": str}` and an optional callable `"run"` key
(alternatively, the provider function may expose a callable `run` attribute).
Provider errors are logged and skipped; ids that collide with core actions
(`look`, `take`, `read`) or an earlier provider are dropped with a warning.

When a player executes a package action via `POST /play/room-item/action`,
`app.core.item_actions.run_action(viewer, item, placement, action_id, location_id, room_id)`
invokes the runner with `(viewer, item_id, location_id, room_id)` and expects a
result `dict` (merged into `{"ok": True, **result}`).
`app.core.item_actions.actions_for(viewer, item, placement, lang="de")` strips
`"run"` before returning public `{"id", "label", "source"}` dicts.

## Clip contact relations — capability `clip_contact_target_defaults` ✅

Ruling A139. A pair/group clip says which place's attached part aims at which
target of which other place: `[{"part": "b", "at": "a", "target": t}]`,
`t` ∈ `channel` (a declared channel) · `mouth` (the mouth opening every
humanoid figure carries on its head, Ruling A159 — the built mouth channel of
Ruling A203 where the model has one, else a channel built from the head
bones) · `hand_left` · `hand_right` · `none`. A package defaults its own kinds with
`register_provider("clip_contact_target_defaults", fn, owner="<package id>", multiple=True)`,
`fn() -> {kind: relations | target word}` (a bare word = one relation B → A).
The clip's own `contact_relations` in its `<kind>.json` (Poses tab → Alignment)
wins; nothing declared = the A126 auto-detection. Core:
`app.core.animation_clips.clip_contact_target(meta, kind)`,
`validate_contact_relations(value, roles)`.

## Contact clips without relations — capability `contact.default_requirement` ✅

Owner decisions 2026-11-25 (`app/core/contact_clothing.py`). A contact clip may start only once the clothes in the
way are off (`contact_free` of the anatomy package's part groups and channel regions, docs/plugins.md). Which roles
need what comes from the clip's effective contact relations (above). A clip WITHOUT any is checked by a default when a
package declares it a contact clip: `register_provider("contact.default_requirement", fn, owner="<package id>",
multiple=True)`, `fn(pose_key="", kind="") -> bool` (`True` = contact clip; the pose key is given wherever the
caller knows it, else only the kind; a raising contributor counts as `False`). The default checks every participant
by its OWN anatomy — a body with an attached part needs the part free, a body without a part but with a channel the
channel — which is deliberately a little strict for a third person in a group who only watches or uses hands or
mouth; an authored relation on the clip is exact and wins. No contributor = no default: nothing without relations is
gated. Core: `app.core.contact_clothing.refusal(pose_key, names, *, kind, roles, profiles)` (the one gate, `{}` or
`{reason: "clothing", message, blockers}`), `app.core.contact_clothing.default_applies(pose_key, kind)`,
`app.core.contact_clothing.default_needs(name, profile)`. `intimacy`: every intimate pair/group
pose (its poses in the catalog, `requires_package`); solo poses never (no channel engages outside a pair interaction).

## Clip bend limits — capability `clip_bend_limit_defaults` ✅

Ruling A145 (owner decision 2026-11-20). Every frame in both renderers the attached part bends
toward its contact target once its tip is near the opening (none from 8 cm before it, the full
limit from 3 cm); Auto-align never bends it (it lays the rigid shaft on the axis instead). The limit is ONE value per state, the TOTAL turn of the
chain (`total_deg`, the sum of every joint's angle): `raised` (the chain's straightened state) and
`resting`, blended by how far the chain is raised. WHERE it bends follows the state: a raised part
bends only at its root, the shaft rigid; a resting one at every joint, shared evenly; in between
the joints past the root use at most (1 − raised) of the total (`chainBend.ts` THE DISTRIBUTION).
Core default raised 15°, resting 120°. A package defaults its kinds
with `register_provider("clip_bend_limit_defaults", fn, owner="<package id>", multiple=True)`,
`fn() -> {kind | "*": {"raised": {"total_deg"}, "resting": {"total_deg"}}}` (partial = completed
from the core default; `"*"` = every kind without its own entry; any other key, the old `joint_deg`
included, is refused). The clip's own `bend_limits` in its `<kind>.json` (Poses tab → Alignment →
Contacts) wins; sidecars that still carried `joint_deg` were rewritten once at boot (raised total =
min(old joint, old total), resting total = old total). Core:
`app.core.animation_clips.clip_bend_limits(meta, kind)`, `validate_bend_limits(value, base)`.
Ruling A158: the part's ROOT is not a limit but a direct per-clip angle, `root_angle`
`{pitch_deg: −60..60 (+ up toward the belly), yaw_deg: −30..30 (+ the figure's right)}` in the same
`<kind>.json` (Poses tab sliders, PATCH `root_angle`); every renderer applies it before the bend,
which turns on top of it (the two compose). Auto-align (Ruling A212, procedure of 2026-11-20) WRITES it: at the
deepest and the shallowest frame of the stroke it solves the root angle together with the partner's shift and
tilt/roll so that the part's root joint and tip lie on the target axis (the root outside, the tip inside at the
deepest), into the dials — Save stores it together with the partner dials and the contact pivot `pair_pivot_cm`, the point real figure heights are scaled about (`scene-render` `pairAlign.ts`, `pairScale.ts`). A package has no say in it. Core: `clip_root_angle(meta)`, `validate_root_angle(value)`.

## Strict conditions and held snapshots — `app.core.activity_engine`

| Function / value | Semantics |
|---|---|
| `validate_condition_expression(condition) -> list[ConditionIssue]` | Validate the existing OR/AND/NOT grammar without world reads; each immutable issue has `code` and `message` |
| `evaluate_condition_strict(condition, character_name, location_id="", room_id="", *, profile=None) -> ConditionResult` | Immutable `available`, `passed`, `reason`; reuse a held profile instead of loading it again |

Strict evaluation distinguishes available/true, available/false and unavailable.
It checks the whole expression: an unknown stat/reference, failed storage read,
missing required context or cyclic state is unavailable, including beneath NOT
or in another OR branch. Negation cannot turn a read failure into permission,
and a true OR branch cannot hide it. An empty expression is available/true.
This opt-in path does not change ordinary `evaluate_condition` or the legacy
missing-value defaults described above.

## Quest catalog — `app.core.quest_catalog`

The types a quest expression is made of (reference: [`docs/quests.md`](quests.md)). One capability,
`quest.types`: a package registers ONE contributor per owner from its `on_load` module; the contributor answers
the LIST of all that owner's types. The core names no package (R1); the plugin loader's
`unregister_owned_providers` removes a package's types with it.

| Name | Contract |
|---|---|
| `QuestType(id, kind, label, description, params, signals, validate, evaluate, needs_open_run, step_only, apply, object_kind, object_kind_for, object_kind_when)` | Frozen dataclass. `kind` is one of `KINDS` (`condition`, `prerequisite`, `effect`); `params` a tuple of parameter dicts (default empty), `signals` a tuple of hook event names (default empty); `validate`, `evaluate` and `apply` are optional callables (default `None`) — see "Type hooks" below. `needs_open_run` (default `False`): the type can only be read once the run has opened (it counts from `started_game_ts`), so `validate_template` refuses it in a start condition (code `not_allowed_here`). `step_only` (default `False`): the type may only stand in a step condition, never in a start condition, the prerequisites or under a `not`; `validate_template` refuses it there (code `not_allowed_here`). `apply` runs an effect on the effects worker; `object_kind` (default `""`) is the kind of the first object the effect records, which a `target` parameter resolves to (`""` = none); `object_kind_for` (default `None`) is an optional callable `params -> object kind`, for an effect whose first object's kind depends on its params (target resolution and `Scope` use it when set); `object_kind_when` (default `()`) is a tuple of `(param key, object kind)` pairs whose first pair with a non-blank string param decides the kind (declarative so `public_descriptor` can send it to the admin client) |
| `Scope(roles, objects, later)` | Frozen dataclass of what is reachable at one template position (D4): `roles` maps role key → role kind, `objects` maps reachable effect key → its type's `object_kind`, `later` (default empty `frozenset`) holds effect keys defined later in the template |
| `register(owner, contributor) -> None` | Register the contributor of `owner` — a function without arguments that returns `list[QuestType]`. A second call by the same owner replaces the first (a `hooks` provider of `CAPABILITY` with `owner` and `multiple=True`) |
| `types(*, strict=False) -> Dict[str, QuestType]` | id → type of every type registered NOW, rebuilt from the registry on every call (never cached). A raising contributor is skipped (with `strict=True` it re-raises instead — the tick's reference check uses that, so a hiccup skips the run rather than reading as "type gone"), an entry that is not a `QuestType` with an id and a known kind is dropped, of two equal ids the first registered wins (each logged) |
| `get(type_id) -> Optional[QuestType]` | One type, or `None` |
| `public_descriptor(t) -> Dict[str, Any]` | The JSON-safe part of a type (`id`, `kind`, `label`, `description`, `params`, `signals`, `needs_open_run`, `step_only`, `object_kind`, `object_kind_when`) |
| `catalog_payload() -> Dict[str, List[Dict[str, Any]]]` | `{"conditions", "prerequisites", "effects"}` of public descriptors, sorted by label (`GET /quests/catalog`) |
| `walk(expr) -> Iterator[Tuple[str, dict]]` | `(path, leaf)` of every `{"type", "params"}` leaf, paths relative to `expr` (`""` = the root); malformed parts are skipped |
| `check_expression(expr, scope, *, allowed_kinds) -> List[Dict[str, str]]` | Every issue `{"path", "code", "message"}` of `expr`, paths relative to it (the caller prefixes its position). `scope` is the reachable `Scope`, `allowed_kinds` the type kinds this position accepts. Codes `shape`, `unknown_type`, `wrong_kind`, `missing_param`, `bad_param`, `unknown_role`, `wrong_role_kind`, `unknown_target`, `not_yet_created`, plus whatever a type's own validate hook names (reported at `.type`) |
| `check_effects(effects, scope_for, *, path, reward, props_before=0, setup=False, non_permanent=()) -> List[Dict[str, str]]` | Every issue of one effect list (D2), with absolute paths prefixed by `path`. `scope_for` is a callable returning the reachable `Scope` for entry index `i`; `reward=True` refuses `permanent: False`; `props_before` carries the `create_prop` count from earlier lists of the template; `setup=True` refuses leaving any `avatar_default` parameter empty; `non_permanent` names the setup/on_done effect keys that are not permanent, and a reward target naming one is issue `not_permanent` |
| `evaluate_expression(expr, ctx) -> ConditionResult` | Three-state value; never raises. Unavailable is contagious through `all` / `any` / `not`; a type that is not registered, has no evaluate hook, raises or answers no `ConditionResult` is unavailable |
| `signals_of(expr) -> set[str]` | The union of the signals of every registered leaf type |
| `CAPABILITY`, `KINDS`, `ROLE_KINDS`, `PARAM_TYPES` | `"quest.types"`; the type kinds; `character`, `location`, `room`, `item`; `str`, `text`, `int`, `float`, `bool`, `select`, `role`, `target` (`target` accepts a role key in `role_kinds` or a reachable effect key whose `object_kind` is in `object_kinds`) |
| `app.core.quest_types.check_binding(kind, binding) -> list[ConditionIssue]` | The issues of one role binding (D6 shapes). RAISES on a storage error; an issue only when the binding is malformed or the entity is definitely gone |
| `app.core.quest_types.build_context(avatar, run) -> QuestContext \| None` | The evaluation context of an avatar for a run: `avatar` (acting body), `mind`, `profile`, `location_id`, `room_id`, `now` (`GameTime`), `bindings`, `run`, `objects` (effect key → ref of the run's first live object, markers excluded). `None` when the profile, clock or run objects cannot be read |
| `app.core.quest_effects.EffectContext(run, bindings, objects, avatar, position, effect_key, permanent, previous=(), …)` | Frozen dataclass passed to an effect's apply hook (D12): `run` (run row), `bindings` (role bindings), `objects` (effect key → ref of its first live object), `avatar` (acting body, `""` for setup), `position` (`setup` / `step:<i>` / `reward`), `effect_key`, `permanent`, `previous` (existing pending/live object rows for this `(run, effect_key)` in id order). Methods: `app.core.quest_effects.EffectContext.mint(prefix) -> str` (fresh id for a pending row) and `app.core.quest_effects.EffectContext.record_pending(kind, ref, label="") -> None` (writes or updates the pending object row before the external write) |
| `app.core.quest_effects.CreatedObject(kind, ref, label="", status="live")` | Frozen dataclass returned in a list by an effect's apply hook: `kind` (a core object kind), `ref` (JSON-safe dict), `label`, `status` (`"live"` or `"pending"`) |
| `app.core.quest_effects.EffectFailed(message, retryable=False, code="effect_failed")` | Exception an effect's apply hook raises when it cannot complete. `retryable=True` leaves the payout pending for a later pass with no issue; `retryable=False` marks the payout (or preparing run) failed with `message` and `code` |

**Type hooks.** The evaluate hook is called with `(params, ctx)` and returns a `ConditionResult` of
`app.core.activity_engine` — unavailable, never false, when a read fails. The optional validate hook is called with
`(params, bindings)` and returns a list of `ConditionIssue`; `bindings` is `None` at template time (check only
what needs no world entity) and the run's bindings at start and at every tick. The apply hook of an effect type is
called on the effects worker with `(params, ctx)` (where `ctx` is an `EffectContext`, and `{role}` placeholders in
text parameters are already rendered) and returns `list[CreatedObject]` (or raises `EffectFailed`). All three receive
CLEANED parameters: the generic checks passed, declared defaults filled in, and an absent parameter without a default
DROPPED — read them with `params.get`. A validate hook may raise: at start that refuses the run (a `bad_param` issue),
at the tick the run is skipped for that tick, never marked broken. Location, room and inventory are read for
`ctx.avatar` (the acting body); facts for `ctx.mind`. Object kinds live in a core registry (`app/core/quest_objects.py`)
and are not package-extensible in stage 2.

## Skill gate — `app.core.skill_gate` ⚠

Rules of type `block` with `target.scope = "skill"` and the world setting
`skill_costs` decide whether a character may use a skill right now. The core
applies the gate to the tool list and every execution path; a package only needs
it for its own direct calls.

| Function | Semantics |
|---|---|
| `blocked_reason(name, skill_id, *, profile=None, rules=None) -> str` | Rule message or cost shortfall; `""` = allowed |
| `blocked_skills(name, skill_ids) -> dict` | Reasons for the blocked ids only (one rules load) |
| `run_gated(name, skill_id, call, *, tool_input="", source="", tool_name="") -> result` | Recheck, run, charge the cost after a non-error result; blocked → `"Error: <reason>"`. The keywords feed the tool-call log |
| `charge(name, skill_id) -> dict` | Deduct the configured cost (source `skill:<id>`) |
| `stat_costs_shortfall(profile, costs) -> str|None` | Generic "needs N <stat>" check; stats the character lacks are free |

The shared `streaming.is_error_result` boundary recognizes legacy
`Error`/`Fehler` prose and dictionary/serialized-JSON failures: explicit
`success:false`, `ok:false`, a nonempty `error`, or `status` equal to
`refused`, `failed`, or `error`. Structured tools may retain their machine-readable
contract without paying success-only costs on refusals. Cancellation is not
classified as failure merely because its status is terminal.


## Modifiers — `app.core.modifiers` ⚠

Rules of type `modify` (`{"modify": {"quantity", "factor"}}`, factor 0.1..5)
scale a registered quantity while their condition holds; matching rules multiply.
Core quantities: `travel_speed`, `discovery`, `spell_success`, `thought_frequency`.

| Function | Semantics |
|---|---|
| `register_quantity(qid, label, description)` | Register a package quantity (call in `on_load`); appears in the Rules tab |
| `factor(name, qid, *, profile=None, rules=None) -> float` | Product of matching rules (1.0 without); a missing stat never fires; cached 30 s, cleared on every rule change |
| `modify_rules() -> list` | Load once when asking about many characters |

## RP Influence — `app.core.stat_influence`

Influence is a subtype of the existing Rules library, not a modifier quantity
or a separate store. Its persisted discriminator is `type: "influence"`:

```json
{
  "id": "encouragement",
  "name": "Trusted encouragement",
  "type": "influence",
  "condition": "",
  "actor_condition": "",
  "pair_conditions": [
    {"kind": "relationship", "op": ">", "value": 40},
    {"kind": "attraction", "observer": "recipient"}
  ],
  "influence": {
    "actor": "",
    "recipient": "",
    "stat": "<template-declared stat key>",
    "direction": "increase",
    "factor": 2
  }
}
```

`actor` and `recipient` are exact names or empty strings for any eligible actor
or recipient; both fields are present. `condition` binds only the recipient,
`actor_condition` only the actor, using strict evaluation. Pair conditions are
ANDed: `relationship` compares the exact actor/recipient pair's strength with
`>`, `<` or `=` and a number from 0 to 100 (a successful no-row read means 0);
`attraction` asks whether its selected observer is attracted to the other role.
These are structured pair tests, not legacy "any partner" condition searches.
Unavailable references/providers leave a stored rule intact but inactive.

`direction` is `increase`, `decrease` or `both`, selected from the original
base delta's sign. Factors are finite numbers from 0.1 to 5, not booleans.
Each matching rule ID contributes once, matching factors multiply, and only
the final product is clamped to 0.1..5. Traces are sorted by ID. Self/unattributed
effects, zero deltas and missing/undeclared recipient stats have factor 1.
Stat names and authoring choices come from character templates, never core lists.

| Function | Semantics |
|---|---|
| `validate_influence_rule(rule) -> list[dict]` | Shape/syntax errors as `{path, code, message}`; missing current-world references are diagnostics, not destructive rewrites |
| `influence_rule_status(rule) -> dict` | `{available, reasons}` for current references/capabilities; a valid but false condition is not an availability error |
| `influence_options() -> dict` | Template stats, pair-condition availability, directions and factor bounds |
| `influence_factor(actor, recipient, stat, base_delta, *, rules, profiles) -> dict` | Local `{factor, rules: [{id, name, factor}]}` from held profiles and rules; no write, model call or network request |
| `project_stat_metadata(metadata, *, include_rule_details=False) -> dict` | Copy metadata; default removes root `event_id` and private per-stat rule traces while retaining valid numeric cause fields, observed actor and unrelated root metadata |

`app.models.rules.load_rules(*, strict=False)` keeps ordinary permissive loading;
`strict=True` raises `RuleWriteError` for a failed/malformed layer instead of
exposing a partial shared/world ruleset. Authoring uses the existing admin Rules
surface. `GET /rules/influence-options` supplies choices;
`POST /rules/influence-validate` with `{"rule": ...}` returns
`{errors, warnings, available}`. Definition reads/exports are admin-only for
Influence. Shared baselines and whole-entry world overrides retain their existing
Rules semantics; cross-layer Influence import overwrite is refused rather than
silently moving a private rule.

The shared RP application owns this order: validate all source/target results,
snapshot profiles/config/rules and the current apply clock, compute local
factors, reserve the recipient/stat/current-game-hour budget against the ORIGINAL
base delta, multiply the admitted base, round half away from zero, then clamp
stored values to 0..100. Both signs consume the same absolute BASE budget;
`chat_cap_per_hour = 0` disables it. Turning points are classified by the
ORIGINAL `abs(base_delta) >= 30` and bypass that budget even when damped.
An amplified ordinary change may exceed the base budget; amplification never
creates a turning-point exemption. The budget is current-hour RAM state.

Each canonical `(event_id, recipient)` commits status, actual-change history
and a durable receipt atomically. Empty, zero and fully clamped valid results
also commit receipts; failed/duplicate commits spend no budget. A receipt
survives history trimming, so re-reading context cannot reapply an old event.
Independent pairs apply in canonical source order and can fail independently.
History `cause[stat]` captures `actor`, `base_delta`, `capped_base_delta`,
`modified_delta` (uncapped potential), `capped_delta` (admitted base × factor,
rounded), `factor` and matched `rules`; `changes` records actual clamped old/new
values. Historical records without `capped_base_delta` retain their original
post-influence cap interpretation; no stored history is rewritten. Hourly
history supplies `stat_labels` from each stat's own contributions, not a
combined explanation from unrelated values. Admin Mind shows event/rule snapshots. Player
history, debug and ZIP exports retain only their own permitted numeric effects
and observed actor, never private rule names/IDs or canonical event IDs.

## Rewards — `app.core.stat_rewards`

| Function | Semantics |
|---|---|
| `apply_reward(name, occasion) -> dict` | Apply the world setting `rewards[occasion]` (fixed deltas) |

## Body-Slots — `app.core.body_slots` ✅ (Spezies-Pakete)

| Funktion | Semantik |
|---|---|
| `slots_for_character(character_name, profile=None)` | Anwendbare Slot-Deklarationen (Spezies-Template + `applies_to`) |
| `slot_values(character_name, *, profile=None)` / `set_slot_value(character_name, slot_id, attr, value)` | Stored attribute values; a held `profile` avoids a second character read |
| `prompt_fragments(character_name, face_only=False, profile=None, back_view=False, mesh_input=False, neutral_state=False, portrait_only=False, base_body=False, appearance_reference=False, without_face=False)` | `{general, exposed}` fragments; `face_only` selects face slots, `portrait_only` the slots declared `portrait` (waist-up expression images), `back_view` selects rear-view text, `mesh_input` uses T-pose text, and `neutral_state` ignores state-driven modifiers; `base_body` keeps only slots declared `base_body` and renders only their `always` text, in the neutral state (the unclothed base body); `appearance_reference` (the full-body references) leaves out every slot that declares a `mesh_part` — an uncovered one contributes its `mesh_part.reference_prompt` as an exposed fragment instead; `without_face` leaves out the texts of the slots declared `face` (a render that slots a picture of the person), their `mesh_input_prompt` line stays |
| `appearance_suffix(character_name, face_only=False, profile=None, back_view=False, mesh_input=False, include_exposed=True, neutral_state=False, portrait_only=False, appearance_reference=False, without_face=False) -> str` | Combined appearance text from the same fragment policy; `include_exposed=False` leaves exposed fragments to a caller that already renders them, and `neutral_state` ignores state-driven modifiers; `appearance_reference` / `without_face` as in `prompt_fragments` |
| `is_slot_exposed(spec, profile) -> bool` | Unbedeckt? Piece-Garderobe: kein Piece in `covered_by`; Freitext-Garderobe: `outfit_worn` aus |
| `attribute_default(decl, profile) -> Optional[str]` | Template-gebundener Fallback eines Attributs (`default`), `None` = keiner |
| `piece_slots_for_character(character_name) -> Tuple[str, ...]` | Kleidungs-Slot-Topologie der Spezies (Fallback `inventory.VALID_PIECE_SLOTS`). Konsumenten: Paper-Doll/Belongings, `inventory.equip_piece`-Validierung, `CreateOutfit`-Slot-Liste, Decency-required-Slots |
| `declared_piece_slots(character_name)` | `(slots, labels)` NUR wenn eine Spezies deklariert, sonst `None` — Aufrufer behalten dann ihren Core-Default |
| `silhouette_for_character(character_name)` | Silhouetten-Deklaration des Spezies-Pakets (UI) |
| `interest_alias_tables(character_name, *, profile=None)` | Declarative body-slot `interest_aliases` tables from the held subject profile |
| `slot_attr_values(character_name, *, profile=None, config=None) -> Dict[str, str]` | Flat lowercased `slot.attr` values; held profile/config preserve the subject snapshot and humanoid feature policy |

`app.core.height.height_word(profile, character_name="", *, config=None)`
uses the same held config for humanoid resolution and returns the existing
height descriptor (empty when unavailable/non-humanoid). Directed matching must
pass its strict profile/config snapshots through these public helpers; it must
not perform permissive hidden rereads or import private core helpers.

Deklaration ausschließlich über das Manifest (`body_slots`/`piece_slots`/
`silhouette` + `apply_to`) — siehe `docs/plugins.md`. UI-Endpunkte:
`GET/POST /characters/<c>/body-slots[/<slot>]` (generischer Editor im
WardrobeTab), `GET /characters/<c>/silhouette` (Paket-Asset); Belongings
liefert `slot_order`/`slot_labels`/`slot_anchors`/`silhouette_url` spezies-getrieben.

## Extension groups under clothing — `app.core.extension_rig` ✅

| Function | Semantics |
|---|---|
| `cover_state(group, pieces, items, *, open_ids=()) -> str` | `EXPOSED` / `COVERED` / `HIDDEN` of a group or region (`covered_by`, optional `hide_under`) under `pieces` (`{clothing slot: item id}`). No piece touches `covered_by` → exposed; without `outfit_piece.exposed_detail`, a piece on a declared `hide_under` slot (without the key: on or `covers`-ing any `covered_by` slot) → hidden, and for a group with `drape_collider` also a piece fully covering a `covered_by` slot in a mode outside `garment_set.BODY_COLLIDER_MODES`; else covered (a `covers` of a declared `hide_under` slot or a partial cover is never hidden). Slot names compared after `strip().lower()`. |
| `cover_state_for(group, profile, *, pieces=None, items=None) -> str` | The same on a character: its worn pieces (or `pieces`), open pieces skipped, a free-text wardrobe covered while dressed (never hidden). Every caller with a profile uses this. |
| `pieces_of(item_ids, items) -> Dict[str, str]` | `{slot: item id}` from the pieces' `outfit_piece.slots`. |
| `rig_groups_unclothed(character_name, profile=None)` | The groups the character has unclothed (every active mesh part on). |

The model paths (outfit variant, assembly part nodes, channels, drape colliders, motion) read only this; the image
paths keep `body_slots.is_slot_exposed`.

## Outfit / Decency — `app.core.outfit_compliance` ✅

| Funktion | Semantik |
|---|---|
| `apply_outfit_compliance(character_name, *, is_intimate=None, is_wet=None, is_sleeping=None, notify=True) -> Dict` | Decency/Style des aktuellen Raums gegen `equipped_pieces` abgleichen — nach JEDER Zustandsänderung rufen, die die Kleiderordnung beeinflusst. Die drei Kwargs geben den Zustand mit, wenn er gerade geschrieben wurde und noch nicht im Profil steht |
| `app.core.outfit_renderer.is_outfit_worn(profile) -> bool` | Binärer „angezogen?"-Zustand für Freitext-Garderoben (undress-Paket) |
| `app.core.outfit_renderer.set_outfit_worn(character_name, worn) -> bool` | Setzt `outfit_worn` einer Freitext-Garderobe wie der Editor (String "true"/"false", unter dem Profil-Lock, Sync-Signal, Compliance-Runde); True = Zustand ist danach `worn` (auch wenn er es schon war), False = kein Profil, Piece-Garderobe (unangetastet) oder Speichern fehlgeschlagen |
| `app.core.outfit_renderer.is_free_text_wardrobe(profile) -> bool` | Template ohne Outfit-System (`outfit_system_enabled: false`) — Kleidung = `outfit_description` + `outfit_worn` |
| `app.core.outfit_renderer.undressed_text(profile) -> str` | Was ein Ausgezogener trägt: `undressed_prompt` eines passenden Spezies-Pakets, sonst „no clothes" |
| `app.core.outfit_renderer.undressed_line(character_name="", profile=None) -> str` | LLM-Zeile eines AUSGEZOGENEN Freitext-Charakters: `undressed_text` + unbedeckte Body-Slot-Fragmente, ohne Kleidungsbeschreibung; "" für Angezogene und Piece-Garderoben |

## Beziehung — `app.models.relationship` ⚠

| Funktion | Semantik |
|---|---|
| `get_relationship(char_a, char_b, *, strict=False) -> Optional[Dict]` | Exact pair data; strict storage/decoding failures propagate, while a successful absent row remains `None` |
| `record_interaction(char_a, char_b, …)` | Eine Interaktion verbuchen (Sentiment/Stärke). A linked body's OWN delta goes to its leader row (leader, other) and touches that row's `last_interaction_game`; everything else stays on the body row. No-op between two members of one family |
| `own_sentiment(speaker, other, *, rel=None) -> float` | How `speaker` feels about `other` (-1..1, `0.0` without a row). THE reader of "my own direction" — never pick `sentiment_a_to_b`/`_b_to_a` by hand: a linked body's feeling lives on its leader row. `rel` = the (speaker, other) row when already held. Only the speaker is mapped to its mind |
| `visible_to(rel, name) -> bool` | Whether a row is a relationship of `name`: a `mind_only` leader row (created because a body acted) belongs to that mind's family only |
| `get_address(speaker, addressee) -> str` | Anrede-Freitext DIESER Richtung des Paares (`""` wenn nichts gesetzt); a linked body's own direction is its leader's |
| `address_line(speaker, addressee) -> str` | Dieselbe Angabe als fertige Prompt-Zeile `Form of address: …` (`""` wenn nichts gesetzt) |
| `get_romantic_interests(character_name) -> str` | Freitext-Interessen aus dem Profil |
| `are_romantically_compatible(char_a, char_b) -> bool` | Fragt den Capability-Provider `romantic_compatibility` (siehe „Hooks"); ohne Paket immer `True` |
| `interest_aliases`-Feld-Property | Attraction-Matching liest Alias-Blöcke aus Body-Slot-Attributen — vollständig deklarations-getrieben |

Die **LLM-Extraktion** der romantischen Interessen ist NICHT im Core: sie lebt im
attraction-Paket (Provider `romantic_interests_help`, siehe „Hooks").

## Inventar — `app.models.inventory` ✅ (consume_item) / ⚠ (Rest)

Used by the **consume_item package** and stable: `resolve_item_id(token, *, strict=False)` (token to item ID),
`get_item(item_id, *, strict=False)`, `has_item(character_name, item_id, *, strict=False)`,
`consume_item(character_name, item_id)` (Konsum-Pipeline: qty-Decrement + effects +
apply_condition; liefert `{success, changes, condition_applied}`). `consume_item` ist
Core-Vokabular — Routen rufen sie direkt, ohne Skill-Bezug.

Weiter (⚠, heute nur Built-ins): `equip_piece`/`unequip_piece`,
`equip_item`/`unequip_item`, `add_to_inventory`,
`find_inventory_piece_by_name_slot`, `VALID_PIECE_SLOTS`.

Inventory and equipment calls for packages (stable):

| Function | Contract |
|---|---|
| `app.models.inventory.get_carried_item_ids(character_name) -> set[str]` | IDs of the items the character holds (quantity > 0), in ONE query, without profile reads or item enrichment — for "does she carry the power item" checks on hot paths |
| `app.models.inventory.get_item_quantity(character_name, item_id, *, strict=False) -> int` | How many of the item the character holds, in ONE query; `0` when it holds none. A read failure answers `0`, or propagates with `strict=True` |
| `app.models.inventory.add_to_inventory(character_name, item_id, quantity=1, obtained_from="", obtained_method="manual", locked=None) -> bool` | Add a world item to the inventory; `False` for an unknown item, a full inventory or a failed write. A durable write emits `inventory.changed` (see „Hooks"). Passive: effects apply only through `consume_item`. `locked=True` protects it from removal without `force`. Takes `keyed_lock("character_profile", name)` itself, like every inventory writer (re-entrant) |
| `app.models.inventory.remove_from_inventory(character_name, item_id, quantity=1, force=False) -> bool` | Remove (part of) a stack; a locked entry only with `force=True`. `False` when nothing was removed or the write failed: of two parallel removals of one unit exactly one is `True`, so act on the return value. A durable write emits `inventory.changed` |
| `app.models.inventory.move_item(from_character, to_character, item_id, quantity=1, *, force=False, obtained_from=None, obtained_method="manual", locked=False) -> str` | Move up to `quantity` units between two inventories as one step under both profile locks. `""` = moved, `"partial"` = the receiver had room for some only (a stack takes up to `max_stack`), `"not_taken"` = the sender could not give them (not held, or locked without `force`), `"not_received"` = the receiver could not take any (stack full, an item that does not stack is held already, inventory full). What does not go over stays with the sender. Use it instead of an add followed by a remove |
| `app.models.inventory.move_units(from_character, to_character, item_id, quantity=1, *, force=False, obtained_from=None, obtained_method="manual", locked=False) -> tuple[str, int]` | `move_item` with the number of units that moved |
| `app.models.inventory.remove_item_everywhere(item_id) -> dict` | Remove a world item everywhere in order: equipment (`equipped_items`, `equipped_pieces`, `equipped_mesh_pieces`), every inventory (under `character_profile` lock, emitting `inventory.changed` per holder via `remove_from_inventory`), room placements (`remove_item_from_room`), leftover `item_discoveries`, and the item row/media (`delete_item`). Shared library items are untouched. Returns `{item_id, shared, found, deleted, unequipped, inventories, placements, discoveries}` |
| `app.models.inventory.apply_equipped_pieces(character_name, *, pieces=None, items=None, remove_slots=None, source="") -> dict` | Atomic equip change with diff detection. `pieces` = COMPLETE target state of the piece slots (slot → item ID; occupied slots missing from it are cleared), `items` = target list of the non-piece items, `None` = untouched; `remove_slots` clears explicitly. Returns `{status, changed, applied, cleared, skipped, pieces_before, pieces_after, items_before, items_after}`. A profile read-modify-write: call it under `keyed_lock("character_profile", name)` |

Public discovery helpers (stable):

| Function | Contract |
|---|---|
| `discovery_value(viewer: str, *, profile=None) -> int` | Effective stat selected by world config `inventory.discovery_stat` (default `"attention"`). A missing stat counts as 0. An existing profile can be passed to avoid another load. |
| `placement_visible_to(viewer: str, location_id: str, room_id: str, placement: dict, *, profile=None) -> bool` | Visible placements return True. Hidden placements return True if already found by this viewer, or if the discovery value meets their integer difficulty (0–999). The first find records game time in `item_discoveries` and creates a personal, localized `item_discovered` notice after releasing locks. Repeated reads do not notify again. Call without holding the world lock. Changes neither world generation nor scene fingerprints. |
| `discovered_by(location_id: str, room_id: str, item_id: str) -> list[str]` | Alphabetically sorted names that found this placement. Full removal through `remove_item_from_room` clears these rows; partial removal and edits retain them. Moving an item by removing and placing it in another room requires discovering it again. |

Public item placement helpers (stable):

| Function | Contract |
|---|---|
| `add_item(name, ..., item_id="", owner="", pages_source="", portable=True, extra_fields=None, world_placeable=False, world_size_m=None, origin="", make_assets=True) -> dict` | Create a world item. `document` is a valid category. Reading fields persist in meta; `extra_fields` accepts localized `name_<lang>` and `description_<lang>` fields only. `update_item` accepts those fields and `owner`, `pages_source`, `portable`, `world_placeable`, `world_size_m`. A world-placeable item without a mesh gets its image and mesh generated automatically, unless `make_assets=False` (the item editor). Nonportable items fail pickup with translated `That cannot be taken`. Pass `origin="play"` when play itself creates the item (a character's skill, an event) and nobody authored it: it then stays out of a build export. |
| `add_item_to_room(location_id, room_id, item_id, quantity=1, hidden=False, discovery_difficulty=0, note="", anchor=None, play_quantity=0) -> bool` | Place an item in a room; difficulty is clamped to 0–999. Uses the world write lock. Pass `play_quantity=quantity` when play creates these pieces; leave it at 0 for a piece that is only moved (dropped, put back). |
| `find_item_location(item_id, exclude_character="") -> dict \| None` | Search inventories first (excluding the named holder), then room placements. Returns `{kind: "character", character}` or `{kind: "room", location_id, room_id}`, or None. |

## Item reading — `app.core.item_reading` ✅

Provider contract:

```python
hooks.register_provider("item_pages.<source>", fn)
# fn(item: dict, reader: str) -> list[dict]
```

Pages are chronological (oldest first),
with `{ref: str, heading: str, text: str, secret_id: str = ""}`. A missing provider
or a provider exception makes the item unreadable; an empty list is a readable
empty book. Providers may perform blocking work and are called without locks.
Optional presentation fields: `date_label: str` and `image: str | Callable[[], str]`
(empty by default). An image is a data URI; a lazy image loader is evaluated only
for the selected human page, after room visibility and owner-catching checks.
Images never reach NPC responses. Providers must not publish private images under
public static URLs. Neither `secret_id` nor `ref` is included in the public page.
The shared reader keeps headings to one line (ellipsis with the full title on hover),
renders date separately and scrolls image/text above fixed page controls.
The image opens in the shared zoom lightbox. Sources may offer regeneration by
registering `item_page_image.<source>` alongside their page provider. Each
regenerable page supplies `image_ref` (an immutable identity, not an array index)
and `image_regenerable: bool | Callable[[], bool]`. The selected human page exposes
the token and resulting boolean; NPC responses contain neither these fields nor
image bytes. Preparation must receive the token of the already displayed page.

```python
hooks.register_provider("item_page_image.<source>", provider)
# provider(item, reader, page, *, action, page_ref="", prompt="", backend="",
#          loras=None, negative_prompt="", pose_check=None, task_id="", admit=None) -> dict
```

`pose_check` is the dialog's override of the LLM pose check (True/False; None =
the routing switch of the render's occasion decides). A source that renders
people runs `app.imagegen.pose_check.apply(occasion, prompt, override=pose_check, character=…)`
on the subject before routing (see "Image pose check" below).

For `action="prepare"`, return `{prompt, subjects, available, page_ref, backend_options}`;
the core adds `avatar`. Resolve `backend_options` with the actual scene references,
so Auto and its LoRA list match the render. For `action="enqueue"`, preflight
outside access/profile locks, then invoke the provided `admit` callback with a
short persistence operation. The core rechecks the original reader/session,
item source and exact page before admission. Return `{task_id, page_ref,
status: "queued"}` once the durable task exists; never render in that callback.

An admitted job is independent of the read session: closing the book, moving or
reopening does not cancel its render or deny publication. The source-owned worker
must still guard immutable entry identity, deletion/reset and atomic image/meta
replacement, retaining the previous image on failure. Private scene/prompt
snapshots belong in source-owned world storage, not globally visible queue
payloads, labels, results or errors. Preserve the minimal submitter identity at
the GPU handoff, so background work does not bypass the existing user limit.

For `action="status"`, verify that the opaque `task_id` belongs to this reader,
item and immutable page. Return `{status, detail?}`; the core supplies `reading`
only after completion and a fresh authorized read. Pending/running/failed/
cancelled status contains no image bytes.

`POST /play/read/image-prepare {item_id, index, page_ref}` requires an active
authorized session. `POST /play/read/image-regenerate` accepts
`{item_id, index, page_ref, prompt, backend?, loras?, negative_prompt?, pose_check?}` and returns
HTTP 202 `{task_id, page_ref, status: "queued"}` without waiting for generation.
`POST /play/read/image-status {item_id, index, page_ref, task_id}` returns
`{status, detail?, reading?}` only for the authorized reader/page/job. Its completed
`reading` includes `avatar` and the selected page, never an image after closing,
moving or being caught. Admission errors remain HTTP errors; background failures
are reported by status while the existing image remains readable. Poll only
while the reader is mounted and authorized; never block page or game controls.
The shared dialog offers backend-scoped LoRAs with global `scene_view` Auto routing;
an explicit backend choice has no fallback. Existing person reference images stay
part of the render, independently of changing the prompt or backend.



| Function | Contract |
|---|---|
| `has_pages(item: dict) -> bool` | A provider is registered for the item's `pages_source`; does not call it (used by the polled room listing). |
| `pages_of(item: dict, reader: str) -> list[dict] \| None` | Get pages; None for absent source/provider or a logged provider failure. |
| `readable_here(reader: str, item_id: str) -> bool` | Requires a placement in the reader's current room, `placement_visible_to` (stable above), and non-None pages. Carried items do not qualify. |
| `read_page(reader: str, item_id: str, index: int, *, opening: bool = False) -> dict` | Returns `{avatar, item_name, index, total, page: {heading, date_label, text, image, image_regenerable, image_ref}}`, or `{error}` / `{caught_by}`. Index clamps to the book; an empty book has index 0 and page None. Learns the returned page. `opening=True` starts a session; later pages extend it. A pending owner catch returns no page and learns nothing. |
| `npc_read(reader: str, item_id: str) -> dict` | Once daily, returns `{item_name, pages}` with up to two newest unknown linked secrets (newest first), otherwise the newest page; returned text is at most 600 characters per page. Invalid/missing secrets and pages without a secret ID are not unknown. Repeat calls that day return `{error}`. Starts a full-duration session without changing pose; a catch returns `{caught_by}` before learning. |
| `npc_read_today(reader: str, item_id: str) -> bool` | Whether the NPC path was used on this GameTime day. |
| `start_session(reader: str, item_id: str, location_id: str, room_id: str) -> dict` | Replaces this reader's session; started=now, until=now + world `inventory.reading_minutes` (int, default 10). Callers invoke `reading_watch.on_session_started` after return, outside locks. |
| `extend_session(reader: str, item_id: str) -> dict \| None` | Matching live session gets until=now + duration; otherwise None. |
| `active_session(reader: str) -> dict \| None` | Live means not caught, until >= game now, reader still in the stored location/room. Deletes dead rows on read. |
| `sessions_in_room(location_id: str, room_id: str) -> list[dict]` | Live sessions only, with dead rows pruned. |
| `end_session(reader: str, reason: str) -> None` | Deletes the reader's session. |
| `heartbeat(reader: str, item_id: str) -> dict` | Returns `{caught_by: owner}` for a matching pending catch, otherwise `{caught_by: ""}` and extends a live matching session. Does not start a session. |
| `prepare_page_image(reader: str, item_id: str, index: int, *, page_ref: str) -> dict` | Prepare a regenerable page only in the reader's current authorized session and with the displayed immutable page token. A shifted index never selects a different page. Does not load image bytes or learn another secret. |
| `enqueue_page_image(reader: str, item_id: str, index: int, *, page_ref: str, prompt: str, backend: str = "", loras=None, negative_prompt: str = "", pose_check: bool \| None = None) -> dict` | Validate current read authority and admit a durable, source-owned replacement. Returns `{task_id, page_ref, status: "queued"}` or an access/catch result; it never waits for the image. |
| `page_image_status(reader: str, item_id: str, index: int, *, page_ref: str, task_id: str) -> dict` | Check reader/item/page/job ownership and current read permission, then return job status and, only on completed authorized reads, the refreshed selected page. |

Sessions persist in `item_reading_sessions(reader PRIMARY KEY, item_id,
location_id, room_id, started_game_ts, until_game_ts, session_id, caught DEFAULT 0,
noticed_by DEFAULT '[]')`. Every start gets a fresh UUID `session_id`, including
when the game clock is frozen; old watcher callbacks cannot match a reopened
session by timestamp. Admitted image jobs deliberately outlive that session.
Returned dictionaries decode `noticed_by` to a list.
Caught rows are inactive but remain available to heartbeat/page turns until
`active_session` prunes them or they are replaced/closed. Room/tick scans leave caught rows available for heartbeat.

`app.core.location_gallery.build_imagegen_options(occasion: str = "", character: str = "", *, use_source_as_reference: bool = False, has_reference: Optional[bool] = None) -> dict`
returns the existing backend/LoRA options and effective Auto resolution. A prepared
historical scene supplies `has_reference` from its actual people rather than
borrowing the avatar's photo routing or assuming no references.
Queued user-initiated media may read the submitter through
`app.core.auth_dependency.get_current_user_from_ctx()`. Persist only the minimal
user identity/role needed for the GPU limit, not session tokens, profiles or
permission lists. A worker restores that identity with the module's
`current_user_ctx` ContextVar and resets its token in a finally block.



`app.core.reading_watch.on_session_started(session: dict) -> dict` is the
watcher entry point called by both read paths after starting a session and before
learning. Returns `{caught_by: owner}` when the owner catches, otherwise `{}`.

`app.core.reading_watch.register() -> None` idempotently registers room entry,
world tick and `respond_finished` handlers. Startup calls it once.
`app.core.reading_watch.check_session(session: dict, watchers: list[str]) -> dict` checks live room
presence, distraction and `inventory.notice_reading_difficulty` (default 60),
claims each notice once, then dispatches effects outside locks/transactions.
`app.core.reading_watch.watching_owner(reader: str, item: dict) -> str` returns the present owner when
a same-day catch blocks reopening, otherwise an empty string.

Owner catches mark sessions caught and narrate in the reader's language. The
primary key (reader, item_id, game_day) of the `item_caught_today` table limits memories,
relationship changes and reply chains to once per game day. Owner sentiment
toward reader drops by 0.3. NPC owners reply first; `respond_finished` (except
`superseded`) triggers the NPC reader's free response. Avatars never get LLM
turns. Witnesses silently remember and discover one reader secret per item
(`source_ref=caught_reading:<item_id>`); avatar witnesses also get a notice.
Reopening while the owner remains present returns the localized watching error.

`MEMORIES_PER_DAY = 2`, `NPC_PAGES = 2`, `NPC_PAGE_CHARS = 600`.
Both read paths share learning: for a valid, newly learned secret of another
owner, `app.models.secrets.add_known_by(..., discovered=True)` records knowledge. At most two
memories per reader/item/game day are reserved atomically in `item_reads`
(`reader, item_id, game_day, memories, npc_read`; day keys such as `Y0002-D109`).
Memory text goes through the translation helper with a
localized item name:

```python
t("Read in {item}: {secret}", reader_lang)
```

Memories use episodic type, importance 3, tags `["item", "read"]`,
related_character=owner and extra_meta `{item_id, owner, secret_id, ref}`.
Owners learn nothing from their own pages. Call these helpers without holding
any lock: providers and `add_memory` execute outside every lock/transaction.

`POST /play/read` accepts `{item_id, index, opening}` for the active avatar
(409 without one). Room items expose `readable` and `portable`; avatars can read
with other characters present. `POST /play/read/heartbeat {item_id}` extends the avatar session and returns
`{caught_by}` (empty string when not caught). `POST /play/read/close {item_id}`
ends the matching session and returns `{ok: true}`. Both require an active
avatar (409 without one) and an object body (400 otherwise). A stale close for
another item does not end a newer book session. Modal heartbeat wiring is a
separate task.

## Welt & Ortskenntnis — `app.models.world` / `app.models.rules` ⚠

| Funktion | Semantik |
|---|---|
| `list_locations(*, strict=False)` / `get_location(identifier)` / `get_location_by_id(location_id, *, strict=False)` | All locations or one location; strict readers propagate actual storage/decoding failures |
| `list_locations_for_character(character_name)` | Nur die Orte, die dieser Charakter KENNT — dieselbe Quelle wie der Prompt-Block. Ein Verb, das einen Ortsnamen annimmt, prüft hiergegen und lehrt nie neues Wissen |
| `get_location_rooms(location)` / `get_room_by_name(location, room_name)` / `get_room_name(...)` | Räume eines Ortes |
| `get_entry_room_id(location)` / `get_arrival_room_id(location)` | Betret- bzw. Ankunftsraum |
| `get_location_name(location_id) -> str` | Anzeigename |
| `location_visible_to_character(character_name, location, context=None)` / `room_visible_to_character(character_name, location, room, context=None)` | Sichtbarkeit (Fog of War, `docs/schnittstellen-3d.md` § A12) |
| `app.models.rules.check_access(character_name, location_id, room_id='', action='enter') -> (bool, str)` | Zugangsregel |
| `app.models.rules.check_leave(character_name, *, room_only=False, target_location_id='', target_room_id='') -> (bool, str)` | Verlass-Regel |
| `app.core.danger_system.check_location_access(character_name, location) -> (bool, str)` | Event-gekoppelte Gefahren-Sperre |
| `app.core.worldmap_payload.conditions_pass(conditions, character_name, location_id) -> bool` | Generischer Bedingungs-Evaluator (Rules/Intents) |

## Reise — `app.core.travel_engine` ✅ (movement-Paket)

Cross-location NPC movement is normally a timed journey. Do not write a position to
simulate travel. Ordinary SetLocation preserves direct avatar movement and initial
placement; destination-bound shared trips always use timed cross-location travel.

| Funktion | Semantik |
|---|---|
| `start_journey(character_name, target_id, target_room="", target_pose="", journey_id="", execution_ref="", execution_kind="", route_priority="interactive", route_plan=None) -> (journey \| None, reason)` | Start a timed journey to a named location. `target_room` / `target_pose` apply on arrival, subject to access checks. Optional `journey_id` / `execution_ref` link it to the owning execution; `execution_kind` names that execution's registered owner (`register_execution_owner`) and only counts together with an `execution_ref` — empty means the party owner `party_intent`. `route_priority` is the route worker's request class (`"background"` for wanderers and forced-rule journeys, so a worker stays free for players); `route_plan` is a route searched ahead by `plan_journey_route`, adopted only when every input still matches (otherwise the route is searched again) — a package leaves it `None`. `reason`: `''` = started · `unknown_target` (missing or unknown to this character) · `unplaced_target` (not on the map) · `no_route` · `route_unavailable` (no route search could run — the route worker was unavailable, closing, crashed, hung or its queue wait ran out; says nothing about the way: store nothing and try again later) |
| `get_journey(character_name, profile=None)` | Die laufende Reise vom Profil (oder `None`) |
| `journey_state(waypoints, started_at_s, now_s) -> Dict` | Pure polyline position from the journey's `started_at_s` and the MOTION clock (`timeutils.motion_time()` — real seconds the world has run unfrozen; the game-speed factor never changes walking pace); returns `pos`, `seg`, `arrived`, `remaining_s`, `progress_m`, `total_m`. No state/tick, so all clients derive the same position |
| `journey_eta(st) -> GameTime` | Projected arrival of a `journey_state` answer on the game calendar: exact game now + `remaining_s` × the configured factor |
| `cancel_journey(character_name, *, journey_id=None, execution_ref=None, execution_kind=None, reason="cancelled", at=None, snap=False, quiet=False, write_pos=True, drop_now=False)` | Cancel travel; supplied ownership selectors (`journey_id`, `execution_ref`, `execution_kind`) must all match the current journey. `reason` is passed to the owner's `cancelled` callback, the `travel_cancelled` state event and an owned journey's `last_journey_result` (`"arrived"` records it as arrived and skips the owner's `cancelled`). Since plan E6 the end of the journey's `travel` order runs through `travel_orders.dropped` (`docs/schnittstellen-3d.md` § A11b): the figure is written onto `at`, by default the journey's pure point now (in the target's footprint the standoff point); `write_pos=False` when the caller writes the position itself, `quiet=True` publishes no `cancel` order (a successor order follows), `drop_now=True` takes the order out of the index at once instead of its 10 s tail, `snap` marks the `cancel` as a teleport |
| `get_travel_speed_m_s() -> float` | Welt-Tempo in Metern pro ECHTER Sekunde (`game.travel_speed_m_s`, Default 1.5 m/s, geklemmt 0.1…20); beim Start auf die Reise geschrieben |
| `app.models.character.list_active_journeys() -> List[Dict]` | EINE Query über alle reisenden Charaktere (`{name, journey, movement_target, current_location}`) — nie über alle Profile iterieren |

## Authoritative movement — `app.core.movement_authority`

| Function | Semantics |
|---|---|
| `movement_allowed(character_name, location_id, room_id="") -> (bool, reason)` | Shared leave, danger, destination condition, location access and room access gates; no denial-history side effects |
| `move_character(character_name, location_id, room_id="", target_pose="", *, participants=None, journey_id="", execution_ref="", timed=True) -> Dict` | Validate every explicit participant before moving. Start timed cross-location travel or set the local room. Outcomes: `travelling`, `arrived`, `blocked`; rule denial includes its gate and participant. `timed=False` is only for the ordinary caller's existing direct-placement policy, never shared trips |


## Charakter-Profil & Ort — `app.models.character` ✅/⚠

| Funktion | Semantik |
|---|---|
| `get_character_profile(character_name, *, strict=False) -> Dict` | Profile with runtime state and metadata; strict storage/decoding failures propagate and missing required profile/state rows raise `LookupError` |
| `get_character_config(character_name, *, profile=None, strict=False) -> Dict` | Reuse a held profile; strict mode never repairs/writes failed config reads. Valid empty config gets defaults in memory; malformed/null/non-object JSON or missing rows fail |
| `save_character_profile(character_name, profile, create_new=False) -> bool` | Schreibt den GANZEN Blob. **Wirft nie** — `False` heißt: nichts gespeichert (reservierter/unbekannter Name oder fehlgeschlagener Write). Rückgabe prüfen. Bei Neuanlage `create_new=True` Pflicht — der Name muss dann die Namensregel erfüllen, sonst `False`. Nur unter `keyed_lock("character_profile", name)` (siehe „Sperren") |
| `app.core.character_name.validate_character_name(name) -> str` | Die EINE Namensregel für NEUE Charaktere: Buchstaben jeder Schrift, Ziffern, einfache Leerzeichen, `-`, `'`, `.`, `_` (nicht am Anfang), 1–60 Zeichen. Gibt den NFC-normalisierten Namen zurück oder wirft `CharacterNameError` (Feld `code`). Gilt nur beim Anlegen/Import — bestehende Namen werden nie geprüft, nie umbenannt |
| `app.core.character_name.localized_message(err, lang='') -> str` | The text of a `CharacterNameError` in the UI language (its English template through `i18n.t`, then its params filled in) — for an editor that shows the name rule's refusal |
| `save_character_current_location(character_name='', location='', …)` | ZENTRALE Bewegung — löst Entry-Room, Compliance, Party-Drag, Flag-Location-Resets, Discovery aus. Nie umgehen |
| `get_character_current_location(character_name='', profile=None) -> str` / `get_character_current_room(character_name, profile=None) -> str` | Aufenthaltsort/-raum. Bei laufender Reise ist das die NÄCHSTE Position, nicht das Reiseziel; unterwegs im freien Gelände ist `current_location` leer |
| `is_character_sleeping(character_name, profile=None) -> bool` | Schläft der Charakter? (nicht erreichbar) |
| `is_temporary_npc(character_name, profile=None) -> bool` | Temporary NPC (its template's `temporary_npc` feature) — gets no thought turns, `bump` refuses it; `profile` = the caller's already loaded profile (no second read) |
| `list_available_characters(include_pooled=False, *, include_dormant=False, strict=False) -> List[str]` | Available character names — the roster gate: pooled and dormant characters (`is_out_of_world`) stand nowhere and are left out. `include_dormant=True` adds the dormant ones (editors), `list_existing_characters(*, strict=False)` the retired ones of a world variant as well (existence questions); `include_pooled=True` returns every row (pool bookkeeping, name collisions). Strict mode propagates roster read failures |
| `character_exists(name) -> bool` | Whether the character exists (case-insensitive). A DORMANT or RETIRED character exists — relationships with and memories of it stay in prompts; a pooled NPC does not |
| `is_out_of_world(status) -> bool` | Whether a `characters.status` value (`DORMANT_STATUS` `"dormant"`, `POOLED_STATUS` `"pooled"`, `RETIRED_STATUS` `"retired"`: no accepted age in a world variant; the set is `OUT_OF_WORLD_STATUSES`) keeps the character out of the world. In the world = the empty status |
| `get_character_language(character_name, *, profile=None) -> str` | Sprache des Charakters (für Texte, die er selbst schreibt) |
| `get_character_dir(character_name, *, create=False) -> Path` | Per-Charakter-Storage-Verzeichnis — für Pakete mit eigenen Dateien (markdown_writer schreibt nach `<dir>/documents/<folder>/`) |
| `get_character_skill_config(character_name, skill_name) -> Dict` / `save_character_skill_config(character_name, skill_name, config)` | Per-Charakter-Skill-Config. Normalerweise nicht direkt rufen — `BaseSkill._get_effective_config` liefert Defaults + Overrides typisiert |
| `record_access_denied(character_name, location_id, location_name, reason, rule_name='', action='enter')` | Abgewiesenen Zutritt vermerken (Gedächtnis + UI-Hinweis) |
| `record_state_change(character_name, change_type, value, metadata=None) -> bool` | Eine Zustandsänderung (Ort, Raum, Outfit, Entdeckung, fehlgeschlagene Reise …) in die `state_history` schreiben — die Quelle des Tagebuchs und der „Zuletzt erlebt"-Zeilen; `False` heißt: nichts geschrieben (Rückgabe prüfen), Ringpuffer 200 Einträge pro Charakter |
| `is_outfit_locked(character_name) -> bool` / `set_outfit_locked(character_name, locked)` | The outfit lock (`outfit_intent.locked`): while set, nothing changes the outfit automatically (compliance, wardrobe intents). The setter is its own profile read-modify-write under `keyed_lock("character_profile", name)` (re-entrant). A package that locks for its own reason remembers the value it found and restores it |

**Viele Leser nehmen `profile=`.** Wer das Profil ohnehin geladen hat, reicht es durch
und spart den zweiten DB-Zugriff: `get_character_current_location`,
`get_character_current_room`, `get_movement_target`, `get_character_pose_key`,
`get_effective_pose_key`, `get_effective_activity`, `is_character_sleeping`,
`get_character_profile_image`, `travel_engine.get_journey`,
`interaction_engine.get_interaction`, `body_slots.slots_for_character`.

### Optional strict reader leaves

All strict flags below are keyword-only and default to `False`. Existing
permissive callers, normal defaults and successful empty/absent data semantics
remain unchanged; strict mode propagates actual read/decoding failures.

| Module | Public calls |
|---|---|
| `app.models.character` | `app.models.character.get_character_pos(character_name="", *, strict=False)`, `app.models.character.get_character_daily_schedule(character_name, *, strict=False)` |
| `app.models.secrets` | `app.models.secrets.list_secrets(character_name, *, strict=False)` |
| `app.models.inventory` | `app.models.inventory.get_item(item_id, *, strict=False)`, `app.models.inventory.get_shared_item(item_id, *, strict=False)`, `app.models.inventory.resolve_item_id(token, *, strict=False)`, `app.models.inventory.has_item(character_name, item_id, *, strict=False)`, `app.models.inventory.get_item_quantity(character_name, item_id, *, strict=False)`, `app.models.inventory.get_room_items(location_id, room_id, *, strict=False)` |
| `app.models.world` | `app.models.world.get_location_by_id(location_id, *, strict=False)`, `app.models.world.list_locations(*, strict=False)`, `app.models.world.get_world_setting(key, default="", *, strict=False)`, `app.models.world.is_world_frozen(*, strict=False)`, `app.models.world.is_world_held(key)` |
| `app.core.prompt_filters` | `app.core.prompt_filters.load_filters(*, strict=False)` |
| `app.core.stat_boosts` | `app.core.stat_boosts.effective_stat(profile, key, *, strict=False)`, `app.core.stat_boosts.active_boosts(profile, *, now=None, strict=False)`, `app.core.stat_boosts.active_states(profile, *, now=None, strict=False)` |
| `app.core.field_overrides` | `app.core.field_overrides.effective_field(profile, key, *, strict=False)`, `app.core.field_overrides.active_overrides(profile, *, strict=False, fields=None)` |
| `app.core.motion_item_cache` | `app.core.motion_item_cache.item_snapshot(*, strict=False)`, `app.core.motion_item_cache.passive_bonus_snapshot(*, strict=False)` |
| `app.core.timeutils` | `app.core.timeutils.game_time(*, strict=False)`, `app.core.timeutils.game_time_exact(*, strict=False)` |

A legitimate null map position is still absent, not a failed state query.
Strict room inventory distinguishes an existing empty room from a missing
location/room. Strict state/item/clock snapshots do not trust a cached
permissive fallback as a successful read. Boost arithmetic and game-clock
arithmetic are unchanged.

**Beim Löschen eines Charakters** löst `delete_character` selbst: Party verlassen +
Einladungen räumen, laufende Reise abbrechen, laufende Paar-Interaktion beenden +
deren Einladungen räumen. Ein Paket, das eigenen Zustand an einem Charakternamen
hängt, räumt ihn über denselben Weg auf (Check:
`scripts/smoke_delete_character_detach.py`).

## Wahrnehmung & Agent-Loop ⚠/✅

| Funktion | Semantik |
|---|---|
| `app.core.perception.record_utterance(*, speaker, content, volume='normal', addressees=None, location_id=None, room_id=None, source='', …) -> Optional[int]` | Erzähler-/Sprechakt-Zeile in den Raum-Stream |
| `app.core.perception.record_private_line(*, recipients, content, speaker='Storyteller', location_id='', room_id='', source='', perception_meta=None) -> Optional[int]` | A line only `recipients` perceive: one utterance row plus one `in_room` perception with content per recipient (blank/duplicate names dropped); nobody else gets a row, not even `whisper_meta`, and the speaker no `spoken_self`. Presence is not resolved and nothing reacts; location/room only scope it to that room's stream. The utterance is always marked `private`, so readers without a perceiver (scene consolidation, conversation pairs, NPC scenes, silence check) skip it; only the admin observer shows it. Notifies the recipients' scene sync. `None` without recipients or on a failed write (never raises) |
| `app.core.perception.announce_action(character_name, text, source='direct_action', perception_meta=None, react=True, *, location_id=None, room_id=None, addressees=None) -> None` | The ONE flow for a direct action: a storyteller line anchored at the character into its room stream, then (with `react=True`) room reactions — named `addressees` must answer, everyone else at most a chime. `react=False` only records the line. Never raises |
| `app.core.visible_events.notice(actor, text, *, involved=(), kind='event') -> str` ✅ | Something visible the actor does (not speech): ONE bystander who can see `actor` (`perception.addressable_for`, without `involved`, the avatar, sleepers and out-of-world characters; weighted by the relationship to `actor`) gets a reaction turn with `text` — one English sentence of what it sees — as the moment's fact. Not held back by the avatar's floor or the room's backstop; at most one per room and `kind` within 45 s. Returns the reacting name or `""`. Never raises. The core calls it itself when an outfit change uncovers more of a character (`kind="exposure"`) |
| `app.core.consume_feedback.consumption_line(actor, item, condition_id, lang) -> str` | The storyteller sentence for consuming `item` (localized; an applied condition is named, stat numbers never) — what the consume_item package and `/play/use-item` announce |
| `app.core.perception.nearby_in_the_open(character_name, pos=None) -> List[str]` | Wer im Freien in Hörweite ist (Raum-Roster ∪ Radius) |
| `app.core.room_entry.characters_in_room(location_id, room_id, exclude="", *, strict=False, profiles=None) -> List[str]` | The existing room-ID/name membership algorithm; empty room means the whole location. Strict mode validates context and reuses a held name-to-profile mapping |
| `app.core.agent_loop.get_agent_loop().bump(character_name, hint='', perception_template='', perception_vars=None, tool_whitelist=None) -> bool` ✅ | Charakter für einen zeitnahen Thought-Turn vormerken. `hint` ist die Zeile, die er dabei liest; `tool_whitelist` schränkt die angebotenen Verben ein. Liefert `False`, wenn er keinen Turn bekommen kann (z.B. temporärer NPC) |
| `app.core.agent_loop.get_agent_loop().bump_respond(character_name, speaker, content, volume='normal', obligatory=True, hint='', winding_down=False, on_demand=False, request_id='') -> bool` | Queue a visible direct chat/tool answer independently of autonomous thoughts and HOT-chat gating. Explicit `on_demand=True` requests may answer during freeze, but not queue pause or world sleep. Optional opaque `request_id` correlates a `respond_finished` event when the turn completes, is cancelled, superseded or dropped; callers may request another unanswered question on their next regular check. Ordinary room reactions leave `on_demand=False`. |
| `app.models.memory.add_memory(character_name, content, memory_type='semantic', importance=3, tags=None, context='', related_character='', …)` | Erinnerung anlegen. Pass the ACTING character: the row is stored under its mind (`linked_characters.mind_of`), a linked body is recorded as `meta.body` |
| `app.models.memory.memory_body(mem) -> str` | The linked body that formed a memory (`meta.body`), else `""` — a renderer writes such a memory as "(as <body>) …" |
| `app.models.account.is_player_controlled(character_name)` / `get_active_character()` ✅ / `get_player_identity(default='user')` ✅ | Avatar-Erkennung, Anzeigename des Spielers. Einen festen 1:1-Gesprächspartner gibt es nicht mehr — wer gerade beisammen ist, sagt `app.core.perception.addressable_for(character_name)` |

## Chat & Messaging ✅ (talk_to / send_message / notify_user)

| Funktion | Semantik |
|---|---|
| `app.models.chat.save_message(message, character_name='', partner_name='') -> bool` | Eine Zeile in die Chat-History schreiben (Inbox-Modell: Sender als `assistant`, Empfänger als `user`). **Wirft nie** — `False` heißt: nicht gespeichert. Rückgabe prüfen, sonst verschwindet eine Nachricht lautlos |
| `app.models.chat.get_chat_history(character_name='', partner_name='', limit=None, medium=None) -> List[Dict]` | History; `medium` filters the communication channel **before** deduplication and the last-N limit. Phone readers use `"messaging"`; omitted means all channels. |
| `app.models.chat.get_messaging_partners(character_name, limit=10) -> List[str]` | Partners of the character's phone threads (`medium="messaging"`), most recently active first. Read each thread with `get_chat_history(..., medium="messaging")`. |
| `app.models.chat.save_direct_message(sender, recipient, content, *, channel="web", metadata=None) -> str \| None` | Atomically save both phone-history mirrors and return their canonical `dm:<uuid>` ID; `None` means no delivered pair. Preserve metadata including image/game_ts, generate a missing game stamp and snapshot recipient avatar ownership |
| `app.models.unified_chat.UnifiedChatManager.get_direct_message_event(event_id) -> dict \| None` | Resolve only two matching sender/recipient mirrors with the shared ID, content, channel, timestamp and metadata; never infer provenance from old history |
| `app.core.pending_reports.add_report(reporter, initiator, initiator_type, target, trigger_type='talk_to_response', trigger_message_id='', ttl_hours=24) -> str` | Chain-of-Command-Follow-up anlegen |
| `app.core.pending_reports.list_open(character_name)` / `mark_resolved(reporter, report_id) -> bool` | Offene Rückmeldungen lesen / schließen |
| `app.models.notifications.create_notification(character, content, notification_type='message', metadata=None, *, once_unread=False) -> str` | User-Notification anlegen; `once_unread=True` stores no second row while the same one (character, type, text) is unread and returns its id |

The phone and agent inbox consume only `medium="messaging"`. `talk_to` stores
`"in_person"` and reaches room perception, never the phone. `notify_user`
creates only a system notification; delivering a DM requires `send_message`.

## Authoritative RP sources — `app.core.stat_sources`

Normal room speech, TalkTo and DM integrations collect canonical sources
automatically. Do not construct an attributed source from model prose, a model
name, a tool argument naming someone, old history or a synthetic notification.
An utterance source uses `room:<utterance_id>` and only persisted content-bearing
perceptions, excluding contentless overhearing kinds. TalkTo uses that same
room event, not another history-shadow event. A DM source requires its complete
atomic mirror pair; old messages without a shared canonical ID are not replayed.

`StatSource` is immutable: `event_id`, `actor`, `content`, `medium`, `order`,
`game_ts`, `allowed_targets`, required `avatar_audience`, `avatar_targets`,
`location_id`, `room_id`. `avatar_audience` freezes **every content-bearing
avatar listener**, including unaddressed listeners; `avatar_targets` is only
the directly addressed subset eligible for the sender's stat round.
Changing the active avatar later never turns an old avatar-listener event
into NPC-owned input. Room sources without a complete, valid persisted role
snapshot are unavailable; the resolver does not reconstruct live roles.
A DM's complete single-recipient role snapshot supplies both avatar sets.
An originally non-avatar recipient evaluates new input in its own turn.
The sender's shared round owns addressed avatar effects, not passive listeners.
A private self source has no actor and may affect only its owning character; transmitted
consequences must not be counted again as self effects.

| Function / object | Semantics |
|---|---|
| `StatSourceCollector()` | Thread-safe event-ID deduplication, stable `self_event_id`, start/system and game stamps |
| `app.core.stat_sources.StatSourceCollector.add(source)` / `app.core.stat_sources.StatSourceCollector.snapshot()` | Add a canonical source; snapshot is canonically ordered |
| `bind_stat_sources(collector)` | Context manager binding a collector outside JSON tool arguments; restore the previous binding on exit |
| `get_stat_source_collector() -> StatSourceCollector \| None` | Capture the current turn collector before starting deferred work |
| `collect_stat_source(source)` | Add to the currently bound collector; `None` or an unbound collector is a no-op |
| `source_from_utterance(utterance_id) -> StatSource \| None` | Read canonical utterance and delivered perceptions |
| `source_from_dm(event_id) -> StatSource \| None` | Resolve the canonical mirrored DM |
| `self_source(character, content, event_id, *, started_at=None, game_ts=None) -> StatSource` | Unattributed owner-only narrative source |
| `extraction_context(character, sources, *, narrative, self_event_id=None, started_at=None, game_ts=None) -> StatExtractionContext` | Freeze delivered sources plus an optional new private narrative; `StatExtractionContext` has `sources`, `self_event_id`, `character` |
| `source_only_context(character, collector) -> StatExtractionContext \| None` | Pending eligible outgoing avatar communication only; no private self source or unread-input-only trigger |
| `stat_source_turn(function)` | Scope a collector to a synchronous or asynchronous turn |

A speech-producing deferred worker must capture the collector, call
`app.core.stat_sources.StatSourceCollector.start_source_work()` BEFORE spawning,
explicitly rebind it with `bind_stat_sources`, and call
`app.core.stat_sources.StatSourceCollector.finish_source_work(completion)` on success,
failure or worker-start failure.
`app.core.stat_sources.StatSourceCollector.wait_for_source_work()` runs outside
collector/profile locks before extraction input is frozen. Do not inherit
unrelated request context or serialize collectors into model/tool JSON.
`ReplyReceipt(source)` carries the canonical publication result (possibly
`None`) for reply/cascade handling.

Supporting public reads are
`app.models.perception_store.get_utterance_delivery(utterance_id)` and
`app.core.agent_inbox.load_unread_stat_sources(character_name)`.
The latter resolves genuine newly unread incoming DMs, not historic/context
lines. Merely finding unread input, passive presence, an aura or a SKIP does
not start another extraction round. A successful tool-only/silent turn may
finish the ONE existing extraction phase for eligible delivered outgoing avatar
sources; the old separate avatar wardrobe-only call is not a stat round.

## Party — `app.core.party_engine` ✅ (party-Paket)

Party membership is a core primitive (R5): leader movement propagates through
`app/models/character.py`, `/play` exposes membership and movement verbs honor roles.
The party package owns destination-bound intent execution and consent, not the core.

| Funktion | Semantik |
|---|---|
| `get_party_of(character) -> Optional[Dict]` / `is_in_party(character)` / `is_party_follower(character)` | Party-Zustand/Rolle (Basis für `visible_for`) |
| `add_to_party(leader, member) -> Optional[str]` / `leave_party(character) -> Dict` | Beitritt / Austritt (Follower steigt aus, Leader = Auflösung) |
| `create_pending_invite(inviter, invitee, intent_id="") -> Optional[str]` / `clear_invites_for(character)` | Persist an invitation for consent; `intent_id` optionally links an existing shared-trip plan. Clear open invitations |
| `get_invite(invite_id)` / `find_pending_invite(inviter, invitee, max_age_minutes=INVITE_MAX_AGE_MINUTES)` / `invite_is_fresh(invite, max_age_minutes=INVITE_MAX_AGE_MINUTES)` | Read the exact question; freshness uses system time. An invitation dict carries `invite_id`, `inviter`, `invitee`, `created_at`, `status`, `intent_id`, `answer_requests` |
| `get_pending_invites_for(invitee)` / `get_pending_invites_from(inviter)` | The fresh open questions put TO a character (co-located only) / BY a character (no location filter; `/play/scene` `party_invites_sent`) |
| `withdraw_invite(invite_id, inviter) -> Dict` | The inviter takes back its own open question: `{"status": "withdrawn"}` (row `cancelled`, `party_invite_closed` with reason `"withdrawn"`), else the row's own status or `"not_found"` (unknown id / someone else's). `POST /play/party/cancel` |
| `note_answer_request(invite_id) -> int` | Count one more answer turn requested for an open question; returns the new `answer_requests` (0 when no longer pending). The party package asks a standing invitation at most twice |
| `resolve_pending_invite(invite_id, accept: bool) -> Dict` | The common avatar, NPC-tool and decision-model answer path. Linked plans revalidate their exact question, group, origin and game-time expiry before membership changes |
| `settle_pending_invite(invite_id, accept: bool) -> Dict` | Atomic membership/consent primitive; callers normally use the validated resolver |
| `close_intent_invites(intent_id, status="cancelled")` | Close only the questions belonging to that plan |

## Paar-Interaktionen — `app.core.interaction_engine` ✅ (interact-Paket)

Zwei anwesende Charaktere spielen einen Paar-Clip an einem gemeinsamen Anker. Die
Zustimmung ist immer ein Tool-Call, nie ein Keyword-Match auf Prosa.

| Funktion | Semantik |
|---|---|
| `partner_poses() -> List[Tuple[str, str]]` | Free pair capabilities (pose key + animation kind), without the poses of a package that is not active |
| `offered_partner_poses(character_name) -> List[Tuple[str, str]]` | The same without the poses a package rules out for this character entirely (`participation.offered`) — what a menu or prompt of that character may name; `""` = all |
| `get_interaction(character_name, profile=None)` | Läuft gerade eine? |
| `together_in(actor, partner) -> Optional[dict]` / `switch_consent_carries(actor, partner, pose_key) -> bool` | The free pair the two play with each other (no furniture run, nobody else). `check_can_pair` does not count it as "busy" for another pose, `start_interaction` switches it in place (same id and anchor/facing, the held avatar stays put, no end/start hooks, narration "switch to"); the same pose again is refused. `switch_consent_carries`: may the switch skip the question (see `prop_action.consent_carries`) |
| `create_invite(inviter, invitee, pose_key, *, request_id=None) -> Optional[str]` | Ask through the ordinary consent flow. A supplied id atomically creates/reuses only the exact inviter/invitee/pose row, emits the offer once, and never replaces another pending question. A mismatching existing id is rejected. Ordinary same-pose repeats reuse the fresh question; replacements mark old questions cancelled instead of deleting their identity |
| `resolve_invite(invite_id, accept) -> Dict` | Answer an invitation. `status` `cannot` ends an accepted yes as `failed` with its saved reason |
| `start_without_asking(actor, partner, pose_key) -> Dict` / `react(partner, invite_id, accept, *, line="", feeling=0, romantic=False) -> Dict` | Consent "react" for a free pair pose (`CONSENTS = ("ask", "react")`): no question, the row waits as `reacting` for the partner's reaction (`pair_reaction`, see Hooks) and then starts like an accepted invitation — or ends `declined` / `partner_resisted` on a resist. A player-controlled partner or a missing provider means no wait. The player route only; NPCs always ask |
| `get_invite(invite_id)` / `cancel_invite(invite_id) -> bool` / `clear_invites_for(character)` | Read/close invitations. Cancellation conditionally claims only a pending/approaching row; an answer that already claimed it wins. A live pair's accepted invitation survives housekeeping |
| `last_answer_of(inviter) -> Optional[dict]` / `dismiss_answer(invite_id, inviter) -> bool` | Read the newest fresh own declined/failed answer (`invite_id`, `invitee`, `pose_key`, `status`, `reason`); dismiss only an own declined/failed row as cancelled |
| `end_interaction(character_name, reason='ended', *, interaction_id='', keep_places=()) -> bool` | End the pair for both participants. An optional ownership id is rechecked under the removal locks; a different live pair is never ended. After a normal end (`reason` `ended`/`avatar`/`cancelled`) a free pair's partners take their follow pose (`follow_pose_for`); `keep_places` (furniture pairs only) names partners whose place the ending run keeps for theirs |
| `pair_profile_locks(a, b)` | Der EINZIGE sanktionierte Weg, zwei Profil-Locks zu halten (sortierte Namensreihenfolge, siehe „Sperren") |
| `alt_choices(character_name, profile=None) -> Optional[dict]` | Die Alt-Hälften der eigenen Clip-Rolle in der laufenden Interaktion (G6, schnittstellen-3d.md § A8a): `{current, options: [{id, label}]}`, erste Option `""` = die eigene Hälfte der Rolle; None ohne Interaktion oder ohne Alt-Hälfte der Rolle. Gesetzt wird über `pose_scene.set_alt` |

The core emits `interaction.invited` for the question and
`interaction.invite_started` only after consent has actually started its pair
(including arrival after an approach). `interaction.ended` follows the actual
ending. Consumers persist the exact start receipt in their existing intent meta;
neither an accepted row without its live pair nor a same-pose unrelated pair proves
completion. Offer wording belongs to the package (`pair_verb_name`).
The pair's originating `invite_id` is also persisted with both live profile blobs.
That exact provenance can recover a lost start hook or identify cancellation;
matching pose/participants alone is never ownership. An actual end can correlate
by this invitation identity before the intent's start receipt is written.

## Möbel-Aktionen aus Paketen — `app.core.prop_action_sources` ✅

Ein Paket bringt Möbel-Aktionen mit, ohne ein Prop zu verändern: Es meldet beim
Laden (`on_load`) eine Quelle an, und der Kern hängt deren Definitionen zur
LAUFZEIT an jedes passende Möbel (`prop_actions.effective_document`). Die
`sidecar.json`, die Autoren-Revision und jeder Export bleiben unverändert — fehlt
das Paket, ist die Aktion weg (plan-pack-prop-actions.md).

| Funktion | Semantik |
|---|---|
| `register_source(owner, fn)` | Quelle des Pakets `owner` anmelden/ersetzen. `fn` liefert eine Liste von Definitionen; das validierte Ergebnis wird bis zu `HOLD_TTL_S` (5 s) gehalten, `fn` läuft trotzdem auf einem Request-Pfad und muss billig sein (geladene Config, keine Datei, keine DB). Wirkt nur, solange das Paket geladen ist |
| `unregister_source(owner)` | Quelle abmelden |
| `invalidate()` | Gehaltene Paket-Aktionen verwerfen; das nächste Lesen fragt alle Quellen neu. Config laden/speichern, ein Pose-Katalog-Reload und (Ab-)Melden einer Quelle oder eines Pakets rufen es bereits; ein Paket, dessen Quelle noch etwas anderes liest, ruft es nach dessen Änderung — sonst gilt die Änderung spätestens nach `HOLD_TTL_S` |
| `pack_action_id(owner, key) -> str` | Die stabile ID einer Paket-Aktion (`pack-` + UUIDv5): gleiche Eingabe, gleiche ID über Neustarts. Das Präfix ist für Paket-Aktionen reserviert |
| `pack_actions() -> List[dict]` | Alle gültigen Definitionen aller geladenen Quellen als `{owner, action, match}` (Kopien) |
| `signature() -> str` | Ändert sich mit jeder Änderung der Paket-Aktionen; leer ohne welche |

Eine Definition hat genau das Schema einer Autoren-Aktion (`validate_document`,
auch `name_<lang>`/`description_<lang>`) plus optional
`match = {"categories": [...], "tags": [...]}` gegen `category`/`tags` des Props
(leer = jedes Möbel mit passendem Platz). Eine ungültige Definition wird einmal
geloggt und übersprungen. Ein Prop schließt eine Paket-Aktion mit
`exclude_actions: [id]` auf Dokument-Ebene aus, ein Platz mit dem
`exclude_actions` seines Markers; beides darf IDs eines gerade inaktiven Pakets nennen.

## Teilnahme und Anwesende — capability `participation.check` ✅

Who may take part, and in front of whom, can be decided by the characters
instead of the furniture (plan-intim-privatsphaere.md, part B). A package
registers `register_provider("participation.check", fn, owner="<package id>",
multiple=True)`, called as
`fn(kind, key, members, location_id, room_id, *, offer=False)`:

- `kind` `"prop_action"` — a furniture action whose `presence` is `"policy"`
  (the core skips its own presence rule then); `key` is the action's `pose_key`.
- `kind` `"pose"` — a free pair pose: `interaction_engine.check_can_pair(actor,
  partner, pose_key)` asks at the invitation, the answer and `start_interaction`.
- `members` — every participant, initiator first; `location_id`/`room_id` the
  room (both `""` out in the open); `offer=True` when a menu asks, not a start.

Answer `""` (not this package's business, or allowed) or
`{"reason": <code>, "message": <English sentence for the LLM>, "text": <English
sentence for the player>, "text_<lang>": <translated>}`. The first refusal in
registration order wins; a raising provider is logged and skipped. The furniture
path returns the code as the run's reason and shows the player `text` in their
language (`reason_text`; no client knows a package's code — without `text` it says
"Not possible right now"), the pose path the message.

The code `no_capability` (`participation.NOT_OFFERED`) means a participant cannot
do this at all: the furniture menu leaves such an action out (for the actor
alone, or drops that partner); the pair verb's menu and tool text, the place offer of the prompts and the NPC menus
leave out such a pose, and `/play/interact/options` lists it under `not_offered` (`{partner: [pose key]}`).
Every other refusal stays listed, blocked, with its reason.

| Function | Semantics |
|---|---|
| `app.core.participation.check(kind, key, members, location_id, room_id, *, offer=False) -> dict` | `{}` or the first refusal `{reason, message}` plus its `text` / `text_<lang>` (a refusal without message carries its code as message) |
| `app.core.participation.offered(kind, key, members, location_id="", room_id="") -> bool` | Whether a menu lists the entry at all: False only for a `NOT_OFFERED` refusal (asked with `offer=True`) |
| `app.core.participation.pose_offered(key, name) -> bool` | Whether a menu names a catalog pose to this character: its package is active (below) and, for more than one person, `offered` |
| `app.core.participation.onlookers(members, location_id, room_id) -> list[str]` | The PEOPLE besides `members` who are there: the room inside a location, everyone within earshot of a member in the open (`perception.addressable_for`); not humanoid = nobody. Sorted |

## Laufende Szene: Takt, Abschluss-Clip, Füllstände — `app.core.pose_scene` ✅

Eine SZENE ist jede laufende Pose-Interaktion, die ein Paket taktet: ein freies Paar oder eine freie Gruppe
(`interaction_engine`, Szenen-ID = die ID der Interaktion, die ein Posenwechsel behält) und ein Möbel-Lauf
(`prop_action_engine`, Szenen-ID = seine `execution_id`; Paar, Gruppe oder Solo). Beide Engines rufen dieses
Modul; keine hält eine eigene Kopie. Eine Pose kann im Katalog einen Abschluss-Clip nennen (`finale_animation`);
WANN ihn eine Person spielt, entscheidet ein Paket (Payload `finale`, schnittstellen-3d.md § A8c). Den Takt
dafür liefert das Event `scene.active`, die Anzeige der Provider `scene.meters`.

| Funktion | Semantik |
|---|---|
| `scene_of(name, profile=None) -> dict \| None` | `{scene_id, kind, members, roles, pose_key}` der Szene, in der `name` gerade spielt: ein AKTIVER Möbel-Lauf (nicht Schlaf, `kind` `prop_action`, `roles` = `{Clip-Rolle: Name}`, `{}` solo), sonst ein freies Paar (`kind` `interaction`); None ohne |
| `auto_finale(pose_key, entry=None) -> str` | Was der Provider `pose.finale_animation` (Kwargs `pose_key`, `animation`, `participants`; Antwort: ein Clip-Kind) für eine Pose ohne eigenes `finale_animation` ableitet (z. B. eine Namensregel des Pakets); ungeprüft, "" ohne Provider |
| `finale_kind(pose_key, name='', *, profile=None) -> str` | Das Abschluss-Kind der Pose (Katalogfeld, sonst `auto_finale`), "" ohne eines oder wenn der Clip in der nötigen Form fehlt (Paar-Pose: vollständiges Paar; Solo-Pose: Solo-Clip — für `name`s Figur, wenn gegeben) |
| `begin_finale(scene_id, name, *, tempo=1.0, effects=None) -> dict` | Startet `name`s Abschluss in der laufenden Szene im TEMPO `tempo` (auf 0.2..1 begrenzt, 1 = Eigentempo des Clips): `{ok, reason}`; `reason` ∈ `not_active`, `not_participant` (Möbel-Lauf), `no_scene` (keine freie Szene von `name` mit dieser ID), `no_finale`, `finale_playing`, `invalid`. Der Clip läuft `loop_count` Mal — der Sidecar-Wert, ob der Clip loopt oder nicht, sonst 1 —, ECHTE Länge = Cliplänge × Durchläufe / Tempo. `effects`: optionale neutrale Bildeffekte, jeder über `motion_orders.finale_effect` gegen diese Länge geprüft; ein ungültiger wird mit einer Warnung verworfen, der Abschluss startet trotzdem. Nur `name` spielt ihn, der Partner bleibt in seinem Clip. Benachrichtigt die Teilnehmer; `scene.finale_started` nach allen Sperren. Nimmt die Sperre des Laufs — nie mit einer Profil-Sperre aufrufen |
| `finale_for(name) -> dict \| None` | Der Abschluss `{id, kind, role, alt, elapsed_s, duration_s, loop_count, tempo}` — bis 4 s nach seinem Ende (`FINALE_SHOW_S`) — oder None. `duration_s` = der GANZE Abschluss in echten Sekunden (Cliplänge × `loop_count` / `tempo`) — `duration_s − elapsed_s` ist also die Zeit bis zum Ende des letzten Durchlaufs. `alt` = die Alt-Hälfte, in der er schließt (die laufende Alt-Hälfte, wenn der Abschluss-Clip sie für die Rolle hat), sonst `""` |
| `end_after_finale(scene_id, name, delay_s) -> bool` | Beendet die Szene `delay_s` ECHTE Sekunden, nachdem `name`s Abschluss in ihr ganz gespielt ist (ohne Abschluss: ab jetzt). False, wenn `scene_id` nicht `name`s laufende Szene ist. Fällig jetzt = sofort; sonst erledigt es der Travel-Ticker (`advance`). Eine Szene, die inzwischen endete oder die ID wechselte, bleibt unberührt (frei: `interaction_engine.end_interaction` mit `interaction_id`, Möbel: `prop_action_engine.cancel`) |
| `hold(scene_id, name, hold) -> dict` | `name` hält den eigenen Füllstand zurück (oder lässt los): `{ok, reason}`, `reason` ∈ `not_active`, `not_participant`, `no_scene`, `unsupported` (kein Paket nimmt es), `invalid`. Was Zurückhalten bedeutet, entscheidet der Provider `scene.meter_hold` (Kwargs `scene_id`, `name`, `hold`; Antwort `True` = übernommen). Routen `POST /play/prop-actions/hold {execution_id, hold}` (Möbel) und `POST /play/interact/hold {scene_id, hold}` (freies Paar) für den Avatar des Spielers |
| `set_alt(scene_id, name, alt) -> dict` | `name` spielt ab jetzt die Alt-Hälfte `alt` seiner Clip-Rolle (`""` = wieder die eigene): `{ok, reason}`, `reason` ∈ `not_active`, `not_participant`, `no_scene`, `not_interacting`, `unknown_alt` (die Rolle hat sie nicht als Datei), `not_saved`, `invalid`. Die Spielposition rückt auf den Alt-Punkt (`geometry.alts`). Nimmt die Sperre des Laufs, dann die Profil-Sperre — nie mit einer Profil-Sperre aufrufen. Routen `POST /play/prop-actions/alt` und `POST /play/interact/alt {scene_id, alt}` |
| `quiet(pose_key) -> bool` | Ob die Start-/Wechsel-/End-Zeile der Pose aus dem Chat-Verlauf der Spieler bleibt (Provider `scene.quiet_narration`, `multiple=True`, Kwarg `pose_key`; ein `True` genügt). False ohne Provider oder Pose; ein Fehler eines Providers wird übersprungen. Die Zeile wird trotzdem geschrieben (Kwarg `quiet` von `app.core.perception.record_utterance`, Utterance-Meta `quiet`): die Figuren nehmen sie wahr, nur `GET /play/scene` lässt sie weg. Einladungen, Annäherungen, Absagen und Reaktionen bleiben sichtbar |
| `meters(scene_id, name='') -> list` | Die Füllstand-Zeile einer laufenden Szene (Möbel-Lauf über seine ID, freie Szene über ein Mitglied `name`); `[]` sonst |
| `clamp_tempo(tempo) -> float` | `tempo` auf [0.2, 1] begrenzt (`TEMPO_MIN`, `TEMPO_MAX`); 1 für alles, was keine endliche Zahl ist |
| `scene_tempo(scene_id, members, roles, pose_key, lead_role) -> float` | Das Tempo, das ein Paket der Szene jetzt gibt (Provider `scene.tempo`, s. u.), begrenzt; 1 ohne Provider, ohne Antwort oder bei einem Fehler. Jeder Takt fragt es einmal (vor `scene.active`) |
| `report_readouts(scene_id, rows, *, viewer='', admin=False) -> int` | Nimmt die Kanal-Messungen eines Clients an (Route `POST /play/scene/readouts`, § A8a): Zahl der übernommenen Zeilen. Nur für eine laufende Szene, deren Mitglieder `receiver` und `entering` sind, von einem Admin oder einem Avatar `viewer`, der die Szene sieht, höchstens eine je Schlüssel (receiver, channel, entering) pro 0,8 s; alles andere fällt still weg |
| `readouts(scene_id, members=None) -> list` | Die Messungen für den Takt: je Schlüssel die letzte Client-Meldung, höchstens 5 s alt (`source: "client"`, `reaches` seit dem letzten Aufruf summiert), sonst die Schätzung (`estimate_readouts`); `[]` ohne beides — ein Paket liest eine fehlende Messung als neutral |
| `estimate_readouts(scene_id, members=None) -> list` | Die SCHÄTZUNG ohne Client (`source: "estimate"`): aus dem Sidecar-`channel_profile` des Szenen-Clips (`{channel: {share_max, reaches_per_cycle}}`, gemessen in Poses → Places) und den Kollisionsdaten beider Figuren; Formel im Moduldocstring, `[]` ohne Profil oder Daten |
| `figure_geometry(name) -> dict \| None` | Die Kanal- und Teil-Maße aus dem Kollisionsdatensatz des Modells, das das Spiel für `name` ausliefert (pro Datei gecacht); None ohne Modell oder aktuellen Datensatz |
| `advance(now, *, due_only=False) -> int` | Ein Scheduler-Schritt der Szenen-Schicht: fällige Enden (`end_after_finale`), abgelaufene Abschlüsse, und der Takt jeder FREIEN Szene (Möbel-Läufe takten aus `prop_action_engine.advance`). `due_only` (Travel-Ticker): nur Szenen mit Füllständen, höchstens alle `METER_BEAT_REAL_S` |

Provider `scene.meters` (Kwargs `scene_id`, `members`, `pose_key`; Antwort: `[{name, value, label, rate?}]`): die Füllstände
einer laufenden Szene für die HUD-Zeile (`GET /play/prop-actions/state` → `meters` beim Möbel-Lauf, `/play/scene` →
`interaction.meters` beim freien Paar); `value` wird auf 0..100 begrenzt, ungültige Zeilen fallen weg, ein Fehler
ergibt `[]`. `rate` = Punkte pro SPIELsekunde (fehlt/ungültig = 0): der Kern rechnet `value` vom letzten Takt der
Szene bis jetzt hoch und gibt `rate` pro ECHTER Sekunde weiter (eingefrorene Welt = 0). Eine Szene, die Füllstände
hat, bekommt alle `METER_BEAT_REAL_S` (5 s) einen Takt (Möbel: `due_in_s`; frei: der Travel-Ticker), damit der
Abschluss pünktlich kommt. Optional `holdable`/`held` (nur echtes `True` zählt): das HUD bietet der eigenen Zeile
dann einen Zurückhalten-Schalter an (`hold`).

Provider `scene.tempo` (Kwargs `scene_id`, `members`, `roles`, `pose_key`, `lead_role`; Antwort: eine Zahl oder
None): das Abspieltempo der laufenden Szene, 1 = Eigentempo des Clips. Der Kern fragt es bei jedem Takt, bevor
`scene.active` feuert (ein Paket, das im Takt einen Füllstand fortschreibt, sieht sein neues Tempo also erst beim
nächsten Takt), begrenzt die Antwort auf [0.2, 1] und nimmt 1 ohne Provider, ohne Antwort oder bei einem Fehler. Der
ganze Ablauf einer freien Paar-Szene mit einem Paket (Takt → Füllstand → Tempo → Abschluss → Ende, stille Zeilen) ist
handgerechnet in `scripts/smoke_pair_scene_flow.py`.

## Folge-Pose nach dem Ende — `app.core.pose_catalog` ✅

Nach dem NORMALEN Ende einer Pose oder Aktion (ein Teilnehmer beendet sie, ihre Phasen sind durch, ein
Abschluss beendet sie) nimmt eine Person ihre Folge-Pose ein, statt aufzustehen: am Möbel über eine
Solo-Aktion desselben Stücks mit dieser Pose (ohne Weg, auf dem nächsten freien Slot), sonst über
`set_pose_intent` auf dem bisherigen Raumplatz. Ein Ortswechsel, Loslaufen, eine andere Aktion, Schlaf oder
ein Fehler sind kein normales Ende. Ein NPC steht nach 20 Spielminuten von selbst auf, der Avatar bleibt.

| Funktion | Semantik |
|---|---|
| `follow_pose_for(pose_key, role='', *, use_provider=True) -> str` | Die Folge-Pose: Katalogfeld `follow_pose` (ein Key oder `{a, b}` je Clip-Rolle einer Paar-Pose), sonst der Provider `pose.follow_pose` (Kwargs `pose_key`, `role`, `group`; Antwort: ein Pose-Key), sonst das `follow` der Platzgruppe (shared: `seat` → `sitting`, `lie` → `lying`). "" = keine; nie die Pose selbst und nie eine Paar-Pose — jedes Stoppen wendet genau EINE Stufe an |

## Führende Rolle einer Mehrpersonen-Pose — `app.core.pose_catalog` ✅

Eine Mehrpersonen-Pose darf im Katalog die Clip-Rolle nennen, die die laufende Szene FÜHRT (`lead_role`, eine der
Rollen der Pose; Solo-Posen haben keine). Game-Admin → Poses zeigt das Feld „Lead role“; `POST`/`PUT` lehnen eine
Rolle außerhalb der Pose mit 400 ab. Was die Führung bedeutet, entscheidet das Paket — der Kern reicht sie nur als
`lead_role` an `scene.active` und `scene.tempo` weiter.

| Funktion | Semantik |
|---|---|
| `lead_role_of(pose_key) -> str` | Das Katalogfeld `lead_role`, sonst Rolle `a`; "" für eine Solo-Pose oder eine unbekannte Pose |

Provider `pose.lead_role_default` (Kwargs `pose_key`, `roles` (die Clip-Rollen der Pose), `role_gender` (die
Geschlechter-Zuordnung ihres `animation`-Clips, `{}` ohne); Antwort: eine dieser Rollen): eine Boot-Migration
(`app/core/pose_lead_role_migration.py`) fragt ihn EINMAL je Mehrpersonen-Pose ohne das Feld und schreibt eine gültige
Antwort in den Speicher, aus dem der Eintrag kam (Welt oder shared). Ohne Provider oder Antwort bleibt das Feld leer.

## The package a pose belongs to — `app.core.pose_catalog` ✅

A catalog entry may name its package: `requires_package` (a package id, "" = none; Game-Admin → Poses, "Belongs to
package"). While that package is not active in the world, no menu names the pose (pair and solo, player, NPC and
prompts), and `check_can_pair` refuses it. Free text is never matched onto such a pose, and nobody can strike it alone (`set_pose_intent` writes
nothing). A package recognises its own poses by this field in
the pose catalog (`get_catalog`); the id of a package that is not installed is kept. Check: `scripts/smoke_pose_package.py`.

| Function | Semantics |
|---|---|
| `package_active(pose_key) -> bool` | False only for a pose whose `requires_package` is not active; True without the field and for an unknown key |

A package that marks poses as its own once (its older setting → the field) writes the catalog like the editor does:
the write gate outside, the catalog transaction inside it, there read → change → write of the store the entry lives in,
and a done-marker of its own.

| Function | Semantics |
|---|---|
| `app.core.write_gate.writing()` | Context manager around a write of build data outside a request: waits while a variant sync holds. Not on the event loop |
| `app.core.pose_catalog_edit.catalog_txn(axis)` | Context manager that serializes one catalog against every other writer |
| `app.core.pose_catalog_edit.store_of(axis, key) -> str` | `shared` or `world` — where the entry lives |
| `app.core.pose_catalog_edit.read_store(axis, store="shared") -> dict` | The whole document of one store, for a change only inside the transaction |
| `app.core.pose_catalog_edit.write_store(axis, data, store="shared")` | Writes it back as a whole, only inside the transaction |
| `app.core.config_admin.world_values(paths) -> dict` | The world layer's OWN value of each dotted settings path; `app.core.config_admin.UNSET` where the world has none |
| `app.core.config_admin.set_world_values(values)` | Writes those paths into the world's settings, the rest untouched; the value `UNSET` drops a path. `ValueError` for a setting of the instance |
| `app.models.world.set_world_setting(key, value, *, strict=False)` | A `world_kv` key; `strict=True`: a failed write raises instead of logging (use it for a migration's marker); the package names its prefix in `world_kv` or uses a `migration.` marker |

## Pose — `app.models.character` ✅ (set_pose-Paket)

| Funktion | Semantik |
|---|---|
| `set_pose_key_detail(character_name, key, detail, *, unknown='resolve') -> str` | **Der Setter für ein Verb, das den Katalog-Key schon kennt:** schreibt Key + Anzeige-Detail exakt. `unknown='resolve'` lässt einen unbekannten Key noch über den Resolver laufen |
| `set_pose_intent(character_name, pose, prefer='', flavor=None, *, arriving=False)` | Kanonischer Setter für FREITEXT („Character macht jetzt X"): ordnet dem Pose-Katalog zu (`pose_key`), bereinigt die Würze (`pose_flavor`), matcht die Bild-Variante und schreibt alles ins Profil. No-op wenn Key und Flavor unverändert; leerer Text setzt zurück. Beendet eine laufende Paar-Interaktion. `arriving=True`: die Pose der Ankunft einer Reise — die Figur kommt aus `walking` (zählt fehlende Übergänge, `transition_misses`). Bleibt Core (R5 — mehrere Schreiber) |
| `clear_pose_intent(character_name, *, arriving=False)` | Clear the pose (key, flavor, variant) and give up a held place — standing up puts the character on the server's stand point. Takes the places lock, which comes BEFORE the profile lock: never call it (or `set_pose_intent`) while holding `keyed_lock("character_profile", …)` |
| `get_character_pose_key(character_name, profile=None)` / `get_character_pose_flavor(character_name)` | Gespeicherter Katalog-Key bzw. bereinigter Freitext |
| `get_effective_pose_key(character_name, profile=None)` / `get_effective_activity(character_name, profile=None)` | Render-Key bzw. Anzeigetext, beide inkl. Schlaf-Override |
| `app.core.pose_catalog.split_key_detail(text, axis='pose') -> (key, detail)` | Zerlegt eine `key: detail`-Eingabe |
| `app.core.pose_catalog.resolve_to_catalog(text, axis, _embed=None, *, set_id="", wait=True) -> (key, detail)` | Map free text to the catalog (embedding match with alias fallback). `set_id` selects an expression set for `axis="expression"`; a nonempty set for pose matching raises `ValueError`. `wait=False` is the request-path mode: it never waits on an embedding or the decision model — anything an exact alias does not answer returns the default with detail `"cold"` and the alias embeddings warm in the background |
| `app.core.pose_catalog.pose_label(key, lang="en") -> str` | Returns the localized pose label (`label_<lang>`, then `label`), falling back to the stripped key. Lookup ignores key case; unknown keys and catalog failures never raise. |
| `app.core.pose_catalog.PairPoseWithoutPartner` | Exception: eine Paar-Pose ohne Partner — das Verb muss sie abfangen und den Nutzer/Charakter auf das Einladungs-Verb verweisen |

## Instagram — `app.models.instagram` ✅ (instagram-Paket)

| Funktion | Semantik |
|---|---|
| `get_post(post_id)` | Post-Dict (oder `None`) — Präsenz-/Besitz-Check vor Comment/Reply |
| `add_comment(post_id, commenter_name, text)` | Kommentar/Reply an einen Post anhängen |
| `add_character_like(post_id, character_name) -> bool` | Auto-Like des Kommentators |
| `create_post(character_name, image_filename, caption, hashtags=None, image_prompt='', image_meta=None)` | Post anlegen (Core-Datenmodell; Feed und Route bleiben Core) |

## Soul-Engine — `app.core.soul_writer` ✅ (retrospect-Paket)

Die Soul-Engine besitzt die editierbaren Soul-Dateien (beliefs/lessons/goals) UND den
Retrospect-Zeitstempel (zwei Konsumenten → Core, R5: das retrospect-Paket schreibt,
`thought_context` liest die „Zeit zu reflektieren"-Zeile).

| Funktion | Semantik |
|---|---|
| `list_categories(file_id) -> List[str]` | Gültige Kategorien einer Soul-Datei |
| `load_all_body_lines(character_name, file_id, limit=20) -> List[str]` | Letzte Nicht-Überschrift-Zeilen der ganzen Datei |
| `load_section_lines(character_name, file_id, category_id) -> List[str]` | Nur die Zeilen EINER Kategorie |
| `append_entry(character_name, file_id, category_id, line, language='en') -> bool` | Eintrag anhängen |
| `rewrite_file(character_name, file_id, entries, language='en') -> int` | Datei konsolidiert ersetzen |
| `get_last_retrospect_at(character_name) -> str` / `mark_retrospect_done(character_name)` | Letzten Retrospect-Zeitpunkt lesen/stempeln (`world_kv`, `retrospect.last_at:{char}`) |

## Intents — `app.core.intent_engine` ✅ (F6, deklarationsbasiert)

Skills deklarieren ihre Intent-Typen selbst (`INTENT_TYPES` +
`INTENT_PAYLOAD_KEYS` als Klassenattribute bzw. `intents`/`intent_payload_keys` im
Manifest) und führen sie über `handle_intent(intent_type, payload)` aus (Default:
JSON-Durchreichung an `execute()`). Die Methode `BaseSkill.tool_intent_payload(raw_input)`
liefert den Vergleichs-Inhalt eines Tool-Aufrufs für den Redundanz-Skip.

The engine handles the core types `remind` and `execute_tool`; other types are
provided by loaded skills. Unknown types are rejected. `remind` bumps the
character's thought turn with `Reminder: <note>` as its hint; deferred reminders
use the scheduler. Extracted promises use `app.models.intents.create_own_intent`
and the intent's own trigger scheduling. The unified marker grammar lives in
`shared/templates/llm/chat/intent_markers.md`.
`app.core.intent_engine.strip_intent_tags(text)` removes markers before persistence.

Vorhaben/Aufgaben als Datensatz: `app.models.intents.create_intent(*, owner, title, …)`,
`app.models.intents.list_intents(owner, status, source)`,
`app.models.intents.progress_type_for_tool(tool_name)`.
`app.models.intents.find_duplicate(owner, title)` liefert das aktive Vorhaben von `owner`, das
`title` schon abdeckt (normalisierte Wortmengen, unabhängig von der Reihenfolge: gleich oder
alle Wörter des kürzeren Titels im längeren; der kürzere normalisierte Titel ≥ 6 Zeichen,
auch bei Gleichheit), sonst `None`. Wer vor dem Anlegen prüft, hält
`keyed_lock("intents", owner)` um `find_duplicate` UND `create_intent` — so legen zwei Turns
derselben Figur kein Vorhaben doppelt an (Muster: `plugins/retrospect/skill.py`).

`app.models.intents.create_own_intent(character_name, title, *, description="", trigger=None, priority=3, source="character", extra_participants=None) -> Optional[Dict[str, Any]]`
creates a plan under the owner's keyed lock, deduplicates its title, enforces owned
caps and schedules its trigger outside the lock. Defaults to a standing trigger;
returns `None` for a duplicate. Extra participants see and may complete the plan.
`app.models.intents.complete_intent_as(character_name, intent_id) -> bool` completes
only a plan owned by the character or one they participate in. Both extraction
and the marker paths use these helpers.
`app.models.memory.delete_commitment_memories() -> int` deletes obsolete promise
memory rows at boot and returns the number removed; repeated calls return zero.

`app.models.intents.expire_intent(intent_id, reason) -> bool` expires only an active intent,
merging `meta.expired_reason` (`cap`, `deadline`, or `replaced`) into its existing metadata.
`app.models.intents.enforce_active_caps(owner, keep_ids=()) -> int` expires excess owned
marker/legacy intents by priority (5 first), then oldest creation stamp; protected ids go last.
Managed, admin and other package origins are exempt. Core defaults: six self plans, four player
tasks, with zero meaning unlimited. Hold `keyed_lock("intents", owner)` across duplicate lookup,
creation and cap enforcement. The return value counts successful expirations.

`app.models.intents.cleanup_intents(owner="", *, merge_duplicates=True, set_deadlines=True,
end_all=False, dry_run=True) -> Dict` previews or applies cleanup under each owner's
`keyed_lock("intents", owner)`. Empty owner selects all owners; participant membership is
not ownership. Marker/legacy rows merge by equal normalized title (newest creation stamp,
then larger id wins; empty titles stay separate), and missing deadlines use
`default_intent_expiry` from the current game clock. Admin, managed and package-origin rows
are exempt. `end_all=True` requires an owner and expires every owned active row except
managed actions. Caps run after cleanup, also in preview simulation. Returns
`{"dry_run": bool, "items": [{"id", "owner", "title", "action"}], "counts": {action: n}}`;
actions are `duplicate`, `deadline` (also includes `expires_at`), `cleanup`, or `cap`.
Preview writes nothing. `expire_intent` additionally accepts `duplicate` and `cleanup`,
preserving metadata as for the other reasons.

Executable actions are package-provided capabilities on the existing intent row,
not a second workflow store. Successful CRUD writes emit `intent_created`,
`intent_changed` and `intent_deleted`; execution is serialized by
`keyed_lock("intent_execution", intent_id)`. Managed actions are excluded from
generic tool-count/location progress, and `complete_intent` checks the package's
completion predicate instead of accepting an early narrative claim.
`GET /intents/action-types` lists currently available action descriptors. Without
the owning package, its action is not offered. The party action is
`{"type":"travel_together","destination":{"location_id":"…","room_id":"…"},"scope":"pair"}`:
one explicit leader and one proposed follower; existing followers require `party`
scope. Runtime `meta.travel` is server-owned, and a live plan is cancelled rather
than retargeted. Linked `join_party` answers must include the exact `invite_id`.
`app.models.intents.default_intent_expiry(trigger, source)` supplies the existing
GAME-time deadline policy for structured proposals too; an explicitly disabled
self-intent TTL remains disabled. NPC invitations persist their announcement
before execution; consent waits for its speech write. Recovery uses
`app.models.perception_store.utterance_exists(speaker, ts, content)` with the
persisted technical timestamp to avoid repeating an already recorded line.
For travel-only intents, arrival completes the intent. Destination-bound consent lasts only for that proposal. If accepting it creates a new party, the added follower leaves automatically when the trip completes, or when it is cancelled, fails or expires. Without an activity this happens on arrival; with an agreed activity it happens at that activity's actual end. A party that already existed before the proposal remains intact. Plain invitations without a destination remain ordinary parties until someone leaves.
Runtime `meta.travel` persists `party_created`, `added_members`, the accepted
`created_party_id` and the idempotent `party_released` receipt. Terminal intents
with an outstanding receipt are reconciled on startup and world ticks, using
`party_engine.leave_party` for ordinary presence/notices sync.
Optional `after_arrival={"type":"pair","pose_key":"<exact available catalog key>"}`
extends that same intent through the existing pair invitation after arrival.
Exactly two participants are required. `GET /intents/shared-activity-options`
lists the installed capability's keys. Both initial consent and the player UI
show the activity; its own invitation can still be declined at the destination.
Runtime phases are `waiting_activity`, `activity` and `completed`. Only the exact
interaction's normal end signal completes the undertaking; interruptions cancel
it and missing capabilities/receipts block without inventing success or replaying.
Package skills may override `app.plugins.base.PluginSkill.default_enabled_for(character_name)`
to offer a state-bound verb when no character activation setting exists.
Explicit `enabled=False` always wins. The party package uses this for a live
linked Join answer and for leaving an existing party; it does not enable
autonomous thoughts or write character configuration.


## Act-Engine — `app.core.act_engine` ✅

`perform_act(actor, text, scope, *, overflow=False) -> Dict` (async) = die komplette
Storyteller-Pipeline (Szenen-Kontext, Storyteller-LLM, Event-Verdikt, Erzähler-Zeile
in den Stream, Memories/Diary/Bumps). Konsumenten: das Act-VERB (`plugins/act`) und
der Storyteller-Fallback in `routes/play.py`. Die Storyteller-Whitelist
(`app.models.storyteller.list_skills()`) ist dynamisch = alle geladenen Skills.

| Funktion | Semantik |
|---|---|
| `extract_text_and_scope(ctx) -> tuple` | Aktionstext + Reichweite (`here`/`location`) aus dem Tool-JSON ziehen — die EINE Lesart des Act-Inputs, damit Verb und Route denselben Text sehen |
| `sender_on_cooldown(actor, scope) -> bool` | Hat der Akteur in den letzten `SENDER_COOLDOWN_MIN` Minuten in dieser Reichweite schon gehandelt? |

## Bild-/Video-/Mesh-Service — `app.imagegen.service` ✅

| Funktion | Semantik |
|---|---|
| `get_image_service() -> ImageService` | Singleton der Medien-Engine (Backend-Pool, Auswahl, Pipeline, Vision-Analyse). `svc.enabled` prüfen; `generate_from_input(prompt, raise_load=False)` = voller Generierungslauf (`raise_load=True`: Last und der Medien-Schalter — `BackendBusyError` / `MediaGenerationDisabled` — werden geworfen statt als `Error: …`-String beantwortet). Das JSON-Payload nennt seinen Anlass im Feld `occasion` (Katalog `app/imagegen/occasions.py`, z. B. `photo`, `instagram`; fehlt es: `photo`) — ohne `backend` wird der Anlass geroutet (Kette + Neuanlauf + Markierung, siehe Bild-Routing), mit `backend` = eine EXPLIZITE Wahl: genau dieses Backend, kein Rückfall. Ein Fehlschlag kommt als String mit Präfix `Error: ` zurück |
| `ImageService.run_on_backend_channel(backend, gen_fn, *, task_type, agent_name='', label='', priority=-1, character='')` | **Jeder** Backend-Lauf geht hier durch: der Aufruf wird auf dem GPU-/Backend-Kanal serialisiert und zählt gegen das Job-Budget. Nie `backend.generate` direkt rufen |
| `ImageService.run_on_backend(backend, op, character_name="")` | Run an operation against a resolved backend with the service's busy/failure/cooldown semantics. The operation must use `run_on_backend_channel` for generation. |
| `reset_image_service()` | Pool-Neuaufbau beim nächsten Zugriff (ruft `skill_manager.reload_skills` automatisch) |
| `app.imagegen.base.BackendBusyError` | **Last, kein Defekt.** Überlebt die Queue-Grenze als typisierte Exception und wird ohne Cooldown erneut versucht. Ein Paket darf sie nicht in ein generisches „Fehler" umschreiben |
| `app.imagegen.base.BackendFailedError` | **Ausfall** eines Backends (nach Cooldown) — das EINE Signal, auf das das Bild-Routing neu anläuft. Ein Paket fängt es nicht, um selbst ein anderes Backend zu versuchen |

Das TakePhoto-VERB (`plugins/take_photo`, SKILL_ID `image_generation`) ist nur die
LLM-Tool-Oberfläche — Pakete, die Bilder brauchen, rufen den Service.
## Image prompt construction

| Function | Contract |
|---|---|
| `app.core.prompt_builder.person_description(name, *, include_outfit=False, apply_state_modifiers=True, ...) -> str` | The shared appearance description, including template/body-slot resolution and optionally the current outfit. Capture the returned text before queuing historical-scene work; do not read a later outfit as historical evidence. |
| `app.core.prompt_compose.compose(*, use_case, subject, backend, hints=None, negative_extra="", style_override=None, conditions="", keep_negations=False)` | Compose the selected backend family's use-case style and negative prompt. Returns `.prompt`, `.negative`, `.warnings`, `.meta`. Call inside the routing callback so each fallback backend gets its own composition. `keep_negations=True` keeps "without …" clauses in the prompt (a hand-tuned edit text) instead of moving them to the negative. |
| `app.core.llm_json.parse_json(raw: str) -> dict \| None` | Extract a JSON object from a queued LLM answer, tolerating code fences; returns None when it cannot be parsed. A bare array is returned under `_list`. Validate task-specific fields in the caller. |


## Bild-Routing — `app.imagegen.routing` ✅

Pro Render-Anlass EINE geordnete Backend-Kette (Admin → Media Generation → Routing), die Figur als Position 0.
Pakete rufen normalerweise nur `generate_from_input` mit `occasion`; wer selbst rendert, übergibt einen
Callback `render`, der mit dem aufgelösten Backend gerufen wird und Prompt/Stil/LoRAs/Referenzen für GENAU
dieses Backend baut.

Die Garderoben-Default-Pose (`model_refs`, Art `pose`) nutzt den Anlass `expression`:
normaler Character Match (`outfit_imagegen.workflow`) und normale Charakter-LoRAs.
Nur Mesh-Eingaben — T-Pose und zusätzliche Ansichten — nutzen `tpose`
mit `tpose_workflow` (falls leer: `workflow`) und `tpose_loras` (falls leer: normale LoRAs).

| Funktion | Semantik |
|---|---|
| `resolve_image_route(occasion, *, character='', has_ref=False, exclude=(), probe=False, pool=None, not_applicable=None, advance_rotation=True) -> Route` | Resolve one backend before composing its prompt. Empty chain selects the cheapest eligible backend; a configured unusable chain raises `NoRouteError`. `advance_rotation=False` peeks at the current equal-cost round-robin choice without consuming it, for admission checks; actual renders keep the default rotation and normal fallback behavior. |
| `explain_image_routing(character='', pool=None) -> Dict` | Je Anlass die Kette mit Status pro Eintrag und dem Backend, das ein Render nähme — reine Anzeige, prüft **nie** aktiv (kein Probe) |
| `run_routed(occasion, render, *, character='', has_ref=False, pool=None, on_route=None, channel_room=None) -> Tuple[Any, Route]` | Löst auf und ruft den Callback `render` mit dem Backend; läuft nur dann auf dem nächsten Ketteneintrag neu an, wenn `render` einen `BackendFailedError` **des gerouteten Backends** wirft (Last, 4xx, Abbruch, Hauptschalter: kein Neuanlauf), höchstens `MAX_REENTRIES` = 2 Mal. `render` baut alles Backend-Abhängige selbst. `on_route` (optional) bekommt jede Route direkt vor dem `render`-Aufruf — ein Hub-Vorgang speichert so die Routing-Meta mit dem Job, den er abschickt. `channel_room` (optional, für Tests) ersetzt die Prüfung „hat der Kanal dieses Backends einen freien GPU-Slot“ bei der Wahl eines Überlauf-Ziels; Default fragt die Provider-Queue |
| `route_meta(route)` | `{"routing": {...}, "fallback_from": {...}?}` — gehört in die Meta/Sidecar jedes gerouteten Ergebnisses; `fallback_from` nur, wenn ein Laufzeit-Ausfall (Cooldown/nicht erreichbar/Neuanlauf) den vorgesehenen Eintrag übersprang. Eine explizite Wahl schreibt keines der beiden. `passed_over` (`{Backend: Grund}`) nennt Backends, die in diesem Lauf zuerst versucht wurden und nicht geliefert haben |

## Image pose check — `app.imagegen.pose_check` ✅

An optional LLM pass (task `image_pose_check`, unrouted → `image_prompt`) that makes the body
logic of a subject prompt physically possible — limb budget, framing vs. pose, arrangement of
several people — without changing what it shows. Switched per routing occasion
(`image_generation.pose_check`, only occasions with `pose_check` in the catalog); the dialogs
override it per request. Run it on the SUBJECT before routing, never inside a GPU channel.
`generate_from_input` and `image_regenerate.regenerate_image` already do; a package that
renders itself calls `apply`.

| Function | Semantics |
|---|---|
| `app.imagegen.pose_check.apply(occasion, prompt, *, override=None, character='') -> Tuple[str, bool]` | `(prompt, checked)`. `override` True/False wins over the occasion switch, None follows it; an occasion without people never checks. Blocking (one LLM call). |
| `check_pose(prompt, *, character='') -> str` | The rewrite alone; the original on any failure, empty answer, an answer under half the length (dropped content / refusal) or an answer that lost a reference token of the prompt (`<ref N>`, `<imageN>`, `<Picture N>` — it binds a person to its picture). |
| `parse_override(value) -> bool \| None` | A request body's `pose_check` field. |
| `supported(occasion)` / `enabled_for(occasion)` | Whether the occasion offers the check / its routing switch is on. |

Log the pre-check prompt as `pose_checked_from` in the render's `log_meta` (`logs/image_prompts.jsonl`).

## Queue — `app.core.task_queue` ✅

Es gibt **eine** Queue. Sie ist persistent (SQLite, `task_queue.db`): eingereichte
Tasks überleben einen Neustart, sind im Admin-Panel und in `queue_cli.py` sichtbar
und werden von einem festen Worker-Pool (`_NUM_WORKERS`, heute 2) in
Prioritätsreihenfolge abgearbeitet — es laufen also bis zu zwei Tasks gleichzeitig.

| Funktion | Semantik |
|---|---|
| `get_task_queue()` | Singleton der Queue |
| `TaskQueue.submit(task_type, payload, queue_name, priority, agent_name, max_retries, deduplicate, character_hold)` | Task einreihen, gibt die `task_id` zurück. `queue_name` ist nur ein Label (UI + Pause-Schalter), kein eigener Worker; `priority` niedriger = früher (Default 20); `deduplicate=True` überspringt die Einreichung, solange ein Task desselben `task_type` (mit demselben `agent_name`, falls gesetzt) pending/running ist, und gibt dann `""` zurück; `character_hold=True` markiert AUTOMATISCHE Generierungsarbeit des Charakters `agent_name` — solange dessen automatische Generierung pausiert ist, wird der Task nicht abgeholt (nie für einen von einer Person gestarteten Task) |
| `TaskQueue.register_handler(task_type, handler)` | Registriert den Handler eines `task_type` — eine Funktion, die das `payload`-Dict bekommt und ein Ergebnis-Dict zurückgibt. Beim Start des Pakets aufrufen, sonst scheitert ein eingereihter Task mit „kein Handler" |
| `TaskQueue.is_paused(queue_name="default") -> bool` | Read the persisted pause gate through the public interface |

Ein Verb blockiert nie minutenlang im `execute()`. Lange Arbeit wandert in die
Queue; das Verb antwortet dem LLM sofort, was es angestoßen hat.

## Attention — `app.core.attention`

| Function | Semantics |
|---|---|
| `is_distracted(name: str, *, profile: dict \| None = None) -> bool` | True while sleeping, in a pair interaction, in a conversation derived from recent room utterances, or with a set profile flag declared `distracting`. Reuses the supplied profile; conversation expiry uses game time. |

## Hooks — `app.core.hooks` ✅ (F5-light)

| Funktion | Semantik |
|---|---|
| `register(event, fn, tag='')` | Paket abonniert ein Core-Event (idempotent pro `(event, tag)` — Reload-sicher). Typisch im `on_load`-Modul oder im Skill-`__init__` |
| `emit(event, **kwargs) -> int` | Core feuert generisch; Fehler in Callbacks erreichen den Core-Pfad nie |
| `register_provider(capability, fn, *, owner=None, multiple=False)` | Replace a singleton, or register an independent contributor with `multiple=True`; `owner` binds its lifetime to a package |
| `unregister_owned_providers(owner) -> None` | Remove only providers still owned by this package; a replacement owned by someone else is retained |
| `get_providers(capability) -> list[Callable]` | All registered implementations for aggregation; the consumer isolates failures |
| `get_provider(capability) -> Optional[Callable]` | Look up the implementation; absence handling belongs to each capability contract |
| `capabilities_with_prefix(prefix) -> list[str]` | The registered single-provider capabilities starting with `prefix`, in registration order (e.g. every `character_panel:<package>`) |

Event subscriptions have no `unregister`; keep their `(event, tag)`
registration idempotent. Capability providers do support owner-bound removal.
Register package providers with their package ID as owner; discovery/registry
cleanup removes disappeared/disabled owners without clearing unrelated imported
package runtime state. Pending configuration changes retain the existing
activation/restart policy, not a new hot-toggle contract.

Events, die der Core heute feuert:

| Event | Kwargs |
|---|---|
| `startup` | — (nach dem Boot, aus `app/server.py`) |
| `character.entered_room` | `character`, `location_id`, `room_id`; once after a successful actual room change, including a location change into its arrival room. Same-room saves, departures to no room and failed writes emit nothing. Delivery waits until the emitting thread releases all world/keyed locks, including caller-held locks; multiple changes are delivered in order without coalescing. |
| `inventory.changed` | `character`, `item_id`, `delta` (signed int: the quantity actually added, or removed as a negative number); emitted by `add_to_inventory`, `remove_from_inventory` and by `update_inventory_entry` when it applies a `quantity`. Successful durable write only (a failed write and a zero delta emit nothing); delivered after all locks of the emitting thread are released. `delete_item` and the phantom cleanup of a deleted definition emit nothing — read the quantity (`get_item_quantity`), never sum deltas |
| `item.discovered` | `character`, `location_id`, `room_id`, `item_id`; emitted by `placement_visible_to` once per `(character, placement)` when the discovery row is first inserted; delivered after all locks of the emitting thread are released |
| `utterance.heard` | `utterance_id`, `speaker`, `speaker_is_avatar`, `heard_by` (sorted names that got the content, the speaker excluded), `avatars` (sorted avatars among `heard_by`), `addressees`, `location_id`, `room_id`, `source`; emitted by `perception.record_utterance` after the utterance and its perceptions are stored. Not for the storyteller speaker, not for display-only lines, not when a dedupe hit stored nothing. Delivered after all locks of the emitting thread are released — `/play/say` records on the event loop, so a listener must stay cheap and hand real work off |
| `secret.learned` | `owner`, `secret_id`, `knower`, `discovered`, `source_ref` (`owner` and `knower` are MINDS — compare with `app.models.secrets.knows(secret, name)`); emitted by `secrets.add_known_by` only when the knower is new and the write succeeded; delivered after all locks of the emitting thread are released |
| `interaction.invited` | `invite_id`, `inviter`, `invitee`, `pose_key` |
| `interaction.invite_started` | `invite_id`, `interaction`, `inviter`, `invitee`; emitted after the ordinary answer/approach starts the real pair |
| `interaction.ended` | `character`, `members` (everyone, clip-role order), `interaction_id`, `reason`, `invite_id` (empty for a direct start); emitted after the real pair or group is cleared, its memories and relationship rows written. The originating invitation identity is persisted in both pair profiles before start hooks, so a concurrent end cannot lose its ownership |
| `scene.active` | `scene_id`, `kind` (`interaction` = freies Paar/freie Gruppe, `prop_action` = Möbel-Lauf), `members` (Namen, Rollen-Reihenfolge), `roles` (`{Clip-Rolle: Name}`, `{}` solo), `pose_key` (die gehaltene Pose), `lead_role` (`pose_catalog.lead_role_of`, "" solo), `delta_game_s`, `readouts` (je Schlüssel die frische Client-Meldung, sonst die Server-Schätzung `source: "estimate"` aus dem Clip-`channel_profile`; `[]` ohne beides); einmal pro Scheduler-Schritt für jede laufende Szene (nicht Schlaf), die ONLINE Spielzeit verbracht hat — eine eingefrorene Welt und Offline-Zeit liefern keinen Takt (`app.core.pose_scene`). Nach allen Sperren |
| `prop_action.started` / `prop_action.ended` | `execution_id`, `members`, `pose_key`; `started` zusätzlich `ability` (`pose`, `pair`, `combined`, `sleep`), wenn ein Lauf aktiv wird; `ended` zusätzlich `status`, `reason`, wenn ein AKTIVER Lauf endet (auch beim Wechsel auf eine andere Aktion: erst `ended`, dann `started`). Nach allen Sperren — der Ort, an dem ein Paket mit einer Solo-Aktion einen eigenen Zustand beginnt und beendet |
| `scene.finale_started` / `scene.finale_done` | `scene_id`, `name`, `kind`, `pose_key`; Start nach `pose_scene.begin_finale`, Ende 4 s nach dem Abschluss (Cliplänge × `loop_count` / Tempo, `FINALE_SHOW_S`) oder mit dem Ende der Szene. Nach allen Sperren |
| `prop_action.group_started` | `execution_id`, `interaction`, `actor`, `members` (everyone, the initiator first); emitted after a furniture pair or group action has started the real interaction (consent was the run's, so there is no `invite_started`); delivered after all locks. Its end is the ordinary `interaction.ended` |
| `interaction.invite_failed` | `invite_id`, `inviter`, `invitee`, `pose_key`, `reason`; emitted by the core on every failed yes, retaining the actual cause for an owned undertaking |
| `instagram.post_created` | `poster_name`, `post` |
| `instagram.user_comment` | `character_name`, `post_id`, `commenter_name`, `comment_text`, `comment_id`, `post` |
| `character.prompt_context` | `character_name`, `mode` (`chat`, `npc_action`, `npc_scene`), mutable `blocks: List[str]`; packages append volatile state/policy text. Chat renders it only in the scene-state moment, never in the stable system prefix. |
| `character.thought_context` | `character_name`, mutable `blocks: List[str]`; each appended block is a full, self-contained section (own `=== header ===`) of the agent-thought prompt, joined into `skill_context_blocks` after the verbs' `thought_context_block`s. For volatile state that does not hang on one of the character's verbs — a verb's block reaches only characters who have that verb. Blank blocks are dropped. |
| `chat.moment_facts` | `character_name`, `uncovered: List[Tuple[str, str]]` (`("you", …)` for the speaking character, then each person in sight — `(name, text)` from `outfit_renderer.uncovered_summary`, only non-empty ones), mutable `facts: List[str]`; emitted only when something is uncovered. Each appended fact renders as a `- ` line under "This moment:" at the end of the chat scene state — the last thing the model reads before it answers. The core only collects what is uncovered; how a character treats it is the package's line. |
| `npc.action_execute` | `character_name`, `action: Dict`, mutable `result: Dict`; a package claims its namespaced solo action by setting `handled=True`, then `success` and `text`. Core checks placement, home, lifecycle and travel under the character profile lock before dispatch. Callbacks may update that profile, but must not take place/pair locks or call external services. A handled action does not speak, invite or start a home-area walk. Revalidate capability/state, check writes and ignore callbacks of removed/replaced skills; unhandled actions retain the existing party proposal path. |
| `intent_created` / `intent_changed` / `intent_deleted` | `intent`; changed also supplies `previous`; successful durable writes only |
| `world_tick` | —; ordinary periodic world gates apply |
| `party_membership_changed` / `party_invites_cleared` | `character`; departure/removal invalidates affected plans |
| `party_invite_closed` | `invite`, `reason` |
| `respond_finished` | `character_name`, opaque `request_id`, `outcome`; completion/cancellation or pending request superseded/ineligible |

Capabilities, die der Core heute abfragt:

| Capability | Fragt | Ohne Paket |
|---|---|---|
| `pair_verb_name` | `routes/play.py`, `plugins/set_pose` | `/play/interact/options` bietet nichts an, die Player-UI schlägt keine Paare vor |
| `shared_activity_options`, `shared_activity_validate`, `shared_activity_request`, `shared_activity_status`, `shared_activity_cancel` | Structured intent continuation and exact pair ownership | No pair continuation; available options are empty. The options provider takes an optional `character_name` and then leaves out what may not be offered to that character. The action is only `{type:"pair", pose_key:"<exact available key>"}`. Request/status return `pending`, `approaching`, `running`, `declined` or `blocked` with `invite_id` and optional `interaction_id`/`reason`; status never starts anything. Initial unsubmitted requests alone may return `not_found`; missing questions without exact live pair provenance and accepted-but-not-live requests block, never replay. Exact provenance reports a running pair even before `accepted` or start hooks persist. Cancel's optional `interaction_id` restricts actual receipt/provenance ownership; it never grants ownership or ends another pair |
| `tool_decision.open_questions` | `streaming.tool_state_note` / `open_questions_note`: the rp_first tool decision (both paths) and, for a `single` character, the chat turn's scene state. Called with `(agent_name, tool_names)`, returns `list[str]`: one line per question someone put to the character that an offered verb answers, with the exact yes and no call (multiple providers: party and pair invitations; each failure is isolated) | No open-question block; the invitee only hears the question in prose |
| `pair_reaction` | `app.core.pair_reaction.ask`: a pair action requested with consent "react" that an NPC partner did not start — a furniture pair run (`kind` `"prop_action"`, `reference` = its execution id) or a free pair pose (`kind` `"interaction"`, `reference` = its invite id). Called with the keywords kind, reference, actor and partner, it must return at once; `app.core.pair_reaction.pending(kind, reference, actor, partner, lang)` names the waiting action (`{"action", "piece"}`, piece `""` for a free pose; None = no longer waits) and the answer goes to `app.core.pair_reaction.answer` (below). The pair waits for it before it binds up to `pair_reaction.REACTION_WAIT_S` (60 system seconds) and then goes on as accepted (`interact`: the `pair_reaction` LLM task) | Such pairs never wait: reaction `none`, the action goes straight in |
| `prop_action.consent_carries` | `prop_action_engine.request_with_creation`: an "ask" for another furniture action on the piece the actor and every invitee already use together in ONE active run that the request ends — every invitee requested that run or said "yes" to it (the partner of a "react" run did not), nobody new joins (one of them may stay out) — switches in place at once without a question (`consents` all "yes", `consent_carried`). Contributors (`register_provider(..., owner="<package id>", multiple=True)`) are called with two positional arguments, copies of the old and the new action definition, and veto with anything but `True`; a raising contributor counts as a veto. Admission (`participation.check`, requirements) still runs on the switch. Free pair poses switch the same way (`interaction_engine.switch_consent_carries`, called with `{"ability": "pose", "pose_key": …}` for the old and the new pose): another pose for the two who play one free pair together keeps the interaction (id, consent record) and starts the new clip in place; it carries when that pair began with an accepted "ask" invitation between the two, otherwise the switch is asked (or reacted to) like any pair (`intimacy`: never carries into an intimate action from a non-intimate one) | The consent always carries |
| `play.say_intercept` | `routes/play.py` `play_say`, after the addressees are filtered and before spell detection. Contributors (`register_provider(..., owner="<package id>", multiple=True)`) are called in registration order, off the event loop, with the keywords `avatar`, `content`, `volume`, `addressees` (the reachable ones), `location_id`, `room_id`; answer `None` to pass or `{"consumed": True, "result": {...}}` to take the message. The first consuming contributor wins: no utterance is recorded, no spell detection and no room reaction runs, the route answers `{"ok": true, "intercepted": <result>}`. A raising contributor is logged and skipped; image-only messages are not offered | Every message is spoken into the room as usual |
| `character_panel:<package id>` | `app.core.character_panels` for the admin routes `/characters/{name}/panels/{package}` and the skill listing (`panel_package`); see "Character panels" below | No panel on the Skills tab, the routes answer 404 |
| `quest.types` | `app.core.quest_catalog.types(*, strict=False)` — every quest condition, prerequisite and effect type (`multiple=True`, one contributor per owner answering a LIST of `QuestType`; register through `quest_catalog.register`, see "Quest catalog" above) | Only the core's built-in types (owner `core`); a run using a removed package's type turns `broken` once the type is missing at two consecutive ticks |
| `item.actions` | `app.core.item_actions.actions_for(viewer, item, placement, lang="de")` and `app.core.item_actions.run_action(viewer, item, placement, action_id, location_id, room_id)` — extra actions for a world-placed item (`register_provider(..., owner="<package id>", multiple=True)`); see "World item actions" above | Only the core actions (`look`, `take`, `read`) |
| `romantic_compatibility` | `models/relationship.are_romantically_compatible` | immer kompatibel |
| `romantic_attraction` | `stat_influence` invokes the registered callback with observer and subject names, returning a bool for that exact directed pair | Unavailable: attraction-dependent Influence rules do not match. This is NOT symmetric compatibility and does not inherit its default `True`. Only the observer's preferences/block list determine direction; subject profile/config supplies appearance |
| `romantic_interests_help` | `/admin/settings` | der Hilfe-Button fehlt |
| `intent_action_types`, `intent_action_validate`, `intent_action_change_validate`, `intent_action_managed`, `intent_completion_allowed` | Intent API, progress and completion | No executable action descriptors; ordinary intents remain available |
| `npc_action_available`, `npc_action_context`, `npc_action_execute` | NPC background selection, prompt and typed action | Ordinary NPC behavior |
| `party_invite_respond`, `party_invite_projection` | Party resolver and player invitation payload | Ordinary membership/question behavior |
| `play.party_invite` | `routes/play.py` `POST /play/party/invite {target}` (the player's "Invite to party"), off the event loop, after the skill gate of the skill whose `PLAYER_ACTION` is `"party_invite"`. Called with the avatar and the target name (positional), it answers a dict with `status` (`"refused"`, else the invitation's status right after its answer was requested: `"pending"`, or `"accepted"`/`"declined"` when settled at once), `invite_id`, `reason`, and for a refusal `message` — English UI text the route translates through the i18n layer, `{name}` standing for the target. The route charges the skill's cost only for a recorded invitation | The route answers 404 "Party invitations are not available." |
| `journey_execution_context`, `journey_arrival_validate` | Owned travel tick and exact arrival | Ordinary journey behavior |
| `scene.tempo` | `pose_scene.scene_tempo`, einmal pro Takt einer laufenden Szene (Kwargs `scene_id`, `members`, `roles`, `pose_key`, `lead_role`) | Tempo 1 — der Clip läuft in seinem Eigentempo |
| `scene.meters` | `pose_scene.meter_rows`: die Füllstand-Zeile im HUD und der Takt alle 5 s für Szenen mit Füllständen | Keine Füllstände, Takt nur mit dem Welt-Tick |
| `scene.meter_hold` | `pose_scene.hold` (Routen `…/hold`) | `hold` antwortet `unsupported` |
| `scene.quiet_narration` | `pose_scene.quiet` (`multiple=True`), bei Start-/Wechsel-/End-Zeile einer Pose | Alle Zeilen stehen im Chat der Spieler |
| `pose.lead_role_default` | `pose_lead_role_migration.migrate_lead_role_once` beim Boot | Kein `lead_role` vorbelegt; `lead_role_of` nimmt Rolle `a` |

## Skill-Hooks (Deklarationen an der Klasse / im Manifest) ✅

| Hook | Semantik |
|---|---|
| `TURN_KINDS: tuple = ()` | Class flag: empty allows every turn; a non-empty tuple requires an explicit matching `turn`. For example, `("thought",)` excludes the verb from default/chat calls. `get_agent_tools(character_name, check_limits=True, turn="")` applies this filter even when limits are skipped; thought tools, their usage lines (`get_agent_usage_instructions(..., turn=)`) and thought-context blocks pass `turn="thought"`. |
| `visible_for(character_name) -> bool` | Per-Character-Sichtbarkeit jenseits der enabled-Config (z.B. Party-Rolle) — der skill_manager fragt generisch ab. Gilt für die RUNTIME-Toolliste; der Admin-Skills-Tab zeigt das Verb weiter an (Config-Fläche ≠ Laufzeit-Fläche) |
| `defer_for_attachment(raw_input) -> bool` | Call muss NACH den deferred Image-Tools desselben Turns laufen (Input referenziert ein erst dann existierendes Attachment) |
| `thought_context_block(character_name) -> str` | Selbst-enthaltene Prompt-Sektion (s.u.) |
| `decision_menu(character_name) -> List[str]` | Input entries this verb takes for the character (ChangeOutfit: the clothes with slot and "worn"). `streaming.tool_state_note` lists them per offered verb in every tool-decision prompt (default heading "<Tool> takes these names — copy one exactly"; overridable with `decision_menu_heading`), because a separate tool LLM sees the roleplay prose, not the character's prompt. Default `[]` |
| `speech_call_input(listener, words) -> str` | Only for `DELIVERS_SPEECH` verbs: the tool input that says `words` to `listener` (`None` = the whole room), e.g. TalkTo's `{"name": …, "message": …}`; `''` when the verb cannot phrase it. The B-lite speech net (`streaming._ensure_speech_mapped`) uses it for the FILLED example of its retry prompt and to deliver dropped lines itself when the retry yields no speech verb and exactly one person is in the room. Default `''` |
| `handle_intent(intent_type, payload) -> Dict` | Ausführung eines deklarierten Intents |
| `tool_intent_payload(raw_input) -> str` | Vergleichs-Inhalt für den Redundanz-Skip |
| `get_usage_instructions(format_name='', character_name='') -> str` | Eigenes Tool-Beispiel; baut man mit `app.core.tool_formats.format_example(format_name, tool_name, example_input)`, damit es zum aktiven Tool-Format passt |

Flags, die der Core generisch liest (`skill_manager.tool_names_with_flag(flag)` liefert
alle Tool-Namen mit einem gesetzten Flag) — im Manifest setzbar:
`SINGLETON`, `SUPPRESS_IN_PERSON`, `CASCADE_BRAKE`, `SEARCH_INTENT`,
`DELIVERS_SPEECH`, `USER_NOTIFICATION`, `REMOTE_COMM`, `PROGRESS_TYPE`
(`skill_manager.progress_type_for_tool(tool_name)`).
`PLAYER_ACTION` (class attribute, e.g. `"travel"`, `"scene_photo"`, `"interact"`,
`"party_invite"`; a multi-verb class may answer it per verb as a property) names the
/play action a skill stands behind, so the player route is gated and charged
by that skill without the core naming it (`"interact"`: `/play/interact` and a
yes on `/play/interact/respond`; `/play/interact/options` carries the block
reason as `blocked`; `"party_invite"`: `/play/party/invite`).

Nur als **Klassenattribut** (sie ändern den Ausführungszeitpunkt, nicht bloß Metadaten):
`ALWAYS_LOAD`, `DEFERRED` (Tool läuft erst nach der Chat-Antwort),
`CONTENT_TOOL` (Ergebnis muss in die RP zurück — im `rp_first`-Modus mit Chat-Retry).

## Prompt-Beiträge — `thought_context_block` ✅

Skills liefern per `thought_context_block(character_name)` eine selbst-enthaltene
Prompt-Sektion (eigener `=== Header ===` + Inhalt + Verb-Anweisungen) — der
Thought-Context joint die Blöcke der beim Charakter aktiven Skills generisch
(`skill_context_blocks` in `chat/agent_thought.md`). Beispiel: der
Instagram-Pending-Block.

**Feingranulares Unterdrücken (drop_blocks).** `thought_context` legt die Blöcke
zusätzlich als `(package_id, text)`-Liste im internen ctx-Key `_skill_block_parts`
ab (`registry.package_of_skill`). Ein Prompt-Filter kann so ein einzelnes Paket
adressieren: der drop_blocks-Eintrag **`skill:<paket>`** entfernt nur dessen Block und
re-joint `skill_context_blocks` (`prompt_filters.apply_filters`); der grobe Key
`skill_context_blocks` unterdrückt weiterhin ALLE. Die verfügbaren
`skill:<paket>`-Keys liefert der States-Endpoint dynamisch je geladenem Paket mit
Block-Beitrag (`admin_settings._prompt_filter_block_keys`).

## LLM, Templates, Zeit & Sprache ✅

| Funktion | Semantik |
|---|---|
| `app.core.llm_router.llm_call(task, system_prompt, user_prompt, *, agent_name='', priority=None, label='', max_tokens=None, image_path=None)` | IMMER über die Provider-Queue — nie direkt zum Provider. `image_path` hängt ein Bild an den User-Turn (Vision; Task auf ein Vision-Modell routen). `task` ist ein Eintrag aus `app/core/llm_tasks.py` |
| `app.core.llm_router.fallback_parent(task) -> Optional[str]` | Wohin ein nicht zugewiesener Task fällt — die EINE Stelle dieser Regel, nie nachbauen |
| `app.core.prompt_templates.render_task(task, **vars) -> (system, user)` / `render(template_path, **vars) -> str` | Jinja-Templates; die Paket-Templates liegen im Suchpfad (`StrictUndefined` — ein fehlender Platzhalter kracht laut) |
| `app.core.tool_formats.format_example(format_name, tool_name, example_input) -> str` | Tool-Nutzungs-Beispiel im aktiven Tool-Format |
| `app.core.timeutils.game_time(*, strict=False) -> GameTime` | GAME time for world logic, never `datetime.now()`; strict mode propagates persisted clock-read failures |
| `app.core.game_time.GameTime.parse(text, calendar=None) -> GameTime` / `.canonical() -> str` | Persist a GAME instant as its canonical sortable stamp (`Y0002-D109T14:23:45`) and read it back; `GameTime` compares and adds `GameDuration` |
| `app.core.game_time.GameTime.display_label(lang='en', calendar=None) -> str` | The label of a GAME instant for a UI payload (season, day, clock in the configured `server.time_format`) — what a client SHOWS; prompts use `.label(lang)` |
| `app.core.game_time.GameDuration.of(days=0, hours=0, minutes=0, seconds=0) -> GameDuration` | An in-world duration (durations, cooldowns, TTLs) — a world freeze stops it with the clock |
| `app.core.config.get(path, default=None)` | World/instance setting by dot path (e.g. `skills.<package>.<field>`), the layers already merged |
| `app.core.config_schema.field_default(section, *keys)` | The schema default of one field — the ONE fallback source, also for a package subsection (`field_default("skills", "<subsection>", "<field>")`); raises `KeyError` for an unknown field or one without default |
| `app.core.log.get_logger(name)` | The application logger (`logs/main.log`) |
| `app.core.timeutils.utc_now()` / `utc_now_iso()` / `parse_iso(s)` | SYSTEM-Zeit — nur technische Stempel (Persistenz, Reihenfolge, Cooldowns, Logs) |
| `app.core.i18n.t(en, lang=None) -> str` | Übersetzbare Zeichenkette; die Quelle bleibt Englisch |
| `app.core.i18n.localized(obj, field, lang='en')` | `obj["<field>_<lang>"]` when non-empty, else `obj[field]` — the localized name/description of an item, activity, rule |
| `PluginContext`: `ctx.get_config(path, default)`, `ctx.http`, `ctx.logger` | Welt-Config per Dot-Pfad (Beispiel `skills.markdown_writer.max_size_kb` seedet die Per-Character-`_defaults`), HTTP, Logging |

## Decision models — `app.core.decision` ✅

Optionale typisierte Entscheidungen (Ja/Nein, Auswahl, Skala) über das Jev-Protokoll
(`docs/decision-models.md`). **Vertrag:** `None` heißt immer „nimm deinen bisherigen Weg" — ein
Paket bringt für jede Entscheidungsstelle einen Weg ohne Entscheider mit. Pakete melden ihre Stellen
im `on_load`-Modul an.

| Funktion | Semantik |
|---|---|
| `register_point(point_id, *, label, description, default_min_confidence=0.7, default_timeout_s=2.0, origin='core')` | Stelle anmelden; ein Paket übergibt seinen Paketnamen als `origin`. Nicht angemeldet = entscheidet nie |
| `is_active(point_id) -> bool` | Hauptschalter an und Modus shadow/on — Fragen nur dann bauen |
| `decide(point_id, state, questions, *, key=None, then=None) -> Optional[Decision]` | Wirft nie. `questions`: `{name: Noul/Choice/Score}`; `Decision.answers` enthält nur sichere Antworten. `key` verknüpft mit `record_outcome`; `then` bekommt die sicheren Antworten eines Schritts und liefert Folgefragen oder `None`. Synchron — auf dem Event-Loop per `asyncio.to_thread` |
| `record_outcome(point_id, key, actual)` | Was der bisherige Weg tatsächlich entschied — für den Schattenvergleich |
| `mark_taken(point_id, key)` | Modus `on` hat gehandelt, kein Vergleich möglich |
| `Noul(instructions)` / `Choice(instructions, options)` / `Score(instructions, anchors)` | Fragetypen; `Choice` 2–255 Optionen |
| `app.core.decision_points.invite_state(invitee, inviter, offer) -> Dict[str, str]` | Zustand für eine Einladungs-Entscheidung (annehmen/ablehnen) eines eingeladenen NPC: seine eigene Lage (`thought_state`), das Angebot (`"<inviter> invites <invitee> <offer>"`) und wie er zum Einladenden steht (Typ, Stärke als Wort, Gefühl in SEINER Richtung). Wirft beim Beziehungsteil nie |
| `app.core.decision_points.invite_questions(invitee, inviter) -> Dict[str, Choice]` | Eine `Choice` `answer` mit den neutralen Schlüsseln `accept` / `decline` — dieselbe Frage für jede Einladungs-Stelle eines Pakets |

## Improvement types — `app.core.improvements` ✅

The idle improvements queue runs generation work while nobody is playing: the engine
picks ONE step at a time, hands it to a TaskQueue worker and never names a type — it
asks the registry. A package contributes its own kind of background work by
registering an improvement type; the core stays free of the package (R1).

**When it runs.** The engine ticks at the admin tick
(`server.world_admin_tick_interval_seconds`, default 60 s) with a sub-task floor of
30 s, and only submits when the user has been idle for `idle_minutes`. The idle stamp
has exactly ONE source: an HTTP request that writes (any method that is not
GET/HEAD/OPTIONS, except the `/improvements` admin API itself), stamped by the single
middleware in `app/server.py`. No route and no producer stamps by hand — a generation
is not activity in itself, or the queue's own autonomous renders would keep the window
closed forever.

**The class.** Subclass `app.core.improvements.base.ImprovementType`, set `id`
(stable, it is stored with every entry), `label` (admin UI) and `params_schema`, then
implement four methods (a fifth, `list_candidates`, only where the type withholds a subject; `invalid_reason` / `release_invalid` only where stored steps can turn wrong):

| Member | Semantik |
|---|---|
| `params_schema: List[ParamField]` | The form the admin fills in when creating an entry. `ParamField(key, label, kind, options=None, required=True, default='', show_if=None)` (`default` = the value the form starts with); `kind` ∈ `mesh_backend` \| `image_backend` \| `subject_kind` \| `enum` \| `text` — `enum`/`subject_kind` carry their own `options` (`[{"value","label"}]`), the backend kinds fall back to the world's full list when they carry none. A backend field that MAY not use every backend fills its own `options` (`subjects.mesh_backend_options()`) — and then `params_schema` has to be a `@property`, so the offered list is read live instead of freezing at server start |
| `validate(params) -> params` | Normalised parameters, or `ValueError(message)`. The base class checks required fields and option membership; override it (calling `super().validate`) for rules between fields — e.g. "source and target backend must differ" |
| `find_candidates(params) -> List[Candidate]` | Every subject NOT yet done, in a stable order (`(label.lower(), key)`). `Candidate(key, label, hub_jobs=0, note="")`: the key is unique per type and is what a step row stores (`"character:<name>:<token>"`, `"location:<id>:<file>"`) — it ends with the token that makes the work due (a version, a signature, the identity of the input it works from), because a scan reopens a key only when its step is `fulfilled`, never a `done` or `skipped` one: a subject due again for a NEW reason must be a new key; `hub_jobs` estimates the hub jobs the step submits on its first attempts (`None` = unknown, listed as such, never as 0), `note` is one line saying what that estimate counts, or a dry-run summary. A subject that could not be worked at all (nothing to generate FROM) is not a candidate |
| `is_done(candidate, params) -> bool` | The type's own "is this subject finished" test — read the persisted asset, never a cached answer. The engine never calls it; `find_candidates` uses it to decide what to list. A subject that drops off that list closes its pending or done (ran) step as `fulfilled`; a `fulfilled` key listed again is pending again (the same reason recurred), a `done` key still listed stays done (its run did not satisfy the subject — never re-spent), a `skipped` one stays skipped |
| `list_candidates(params) -> Listing` | What the engine's scan diffs onto the steps: `Listing(candidates, withheld=())`. The default wraps `find_candidates`. A type that leaves a subject out for a TRANSIENT reason (its run in progress elsewhere, its base model being built, its running jobs unreadable) overrides it, reports the subject in `withheld` as a key prefix (a step key is under it when it equals the prefix or starts with it plus `:`), and returns `list_candidates(params).candidates` from `find_candidates`. An unlisted step under a withheld prefix is left as it is — not closed, not `fulfilled` — so a done step whose run did not satisfy its subject is not re-offered when the subject flickers out and back; a listed key under it is handled as usual. A permanent exclusion (a persisted failure, a setting, a scope) is not withheld: the subject drops off and its step closes as `fulfilled` |
| `invalid_reason(key, params) -> str` (optional) | Why a STORED step is wrong under today's rules (`""` = valid; the default). Wrong means it must never run — its subject belongs to another producer now, or the key names no work the type can do — not merely satisfied (that is `fulfilled`). The engine asks it in every validity pass and right before a step runs, and drops a wrong step instead of running it (`engine.remove_invalid`). Cheap (no hub, no image read); RAISE when it cannot judge — the entry is then left untouched |
| `release_invalid(keys, params, *, explicit, dry_run) -> {"files", "bytes", "kept"}` (optional) | Deletes the files that belong ONLY to these wrong steps — never a file anything else still reaches, only inside the world's storage; `kept` lists `{"key", "why"}` for what stayed. `explicit` = a person asked (no grace window), `dry_run` only counts. The default deletes nothing |
| `description: str` (optional) | One English line under the type picker, translated by the tab |
| `apply(candidate, params, task_id)` | Does the work SYNCHRONOUSLY: it returns only once whatever it made is persisted. It runs in a queue worker thread (no event loop of its own, and `user_activity` is suppressed for the duration), so it calls the blocking producer directly — never a `trigger_*` thread wrapper, which would report success while nothing had been generated |

`ParamField.show_if` maps earlier parameter keys to allowed string values, for
example `{"subject": ["prop_images"]}`. All conditions must match the already
normalised values, so referenced fields must precede dependent fields in schema
order. `ParamField.to_dict()` emits `{}` when there is no condition. Hidden fields are stored
as `""`, skip required/options validation, and do not render or contribute to the
dialog's required-field check or generated label. The dialog stays type-agnostic.

`fill_missing` has a live schema: `subject`, optional `mesh_backend` (character,
building and prop models), and optional `image_backend` (prop and clothing images).
Both backend fields default to `""` / **Auto (routing)**; explicit picks go directly
to the producer without a route prerequisite or fallback. Stored entries without
these keys keep automatic routing. Enabled configured mesh and image backends stay
selectable while offline. **Prop images** (`prop_images`) scans every variant for a
missing front source image, including index 0 in its candidate key. Multiple
variants use `name · variant N`; a single variant uses the prop name. Image
creation uses the variant's description (or prop name when empty) and the normal
prop prompt composition. Clothing passes its explicit backend through the item
producer's `overrides`. The prop producer currently converts unavailable routes
and explicit offline picks to `ok: false`; those count as failed attempts. An
escaping `NoRouteError` without an underlying render failure maps to
`CandidateBusy`, while any `ok: false` result raises `RuntimeError`.

`face_retexture` offers a live character dropdown with **All characters** as the
empty selection. Its `scope` is `all` (**All stored meshes**, the default also for
older entries) or `current` (**Current mesh only**): the currently worn outfit's
signature intersected with stored character mesh signatures.

A clean `one_shot` is deleted with its steps when its scan/work finishes, including
zero-candidate creates. Skipped or failed steps retain the entry as `done` for
inspection and retry; retry reopens a done entry. Each engine tick sweeps legacy
clean done one-shots in its existing entry-list pass. Create returns the created
row with `removed: true` when its initial scan deleted it. `POST
/improvements/clear-finished` cancels queued tasks and deletes every done entry;
the admin list exposes this through **Remove finished** with confirmation.

**Wrong steps.** Every open or paused entry is judged against `invalid_reason` once
after a start and then every `SCAN_INTERVAL_S` (the tick; `GET /improvements` only
reads), a scan judges its entry before its diff, and a step is judged once more right
before it is submitted and at the worker. While the world is frozen or the task
queue is paused (`engine.automatic_pass_held`, shown in the queue panel as
`validity_held`) the automatic deleting of a NOT forced entry is held like every
hygiene job: the tick's validity pass skips it, and its standing rescan only ADDS
(`app.core.improvements.engine.scan(improvement_id, add_only=True)` — new
candidates, reopened fulfilled ones; nothing judged, closed or deleted,
`last_scan_at` left at the last full scan). Its full rescan and
validity pass are due on the first tick after. A forced (**Run now**) entry runs
under a freeze or pause by design, so its rescans and validity passes go on. Explicit
work is not held either: **Remove invalid**, the scan of a new or rescanned entry and
the check before a step runs. An `invalid_reason` that cannot judge (an unreadable
input) raises; the engine then keeps the entry's steps. A wrong step (pending, skipped or failed — never a
running one, never done/fulfilled history) is deleted together with the files
`release_invalid` names. `GET /improvements/invalid` is the dry run, `POST
/improvements/remove-invalid` the explicit pass behind **Remove invalid** in the
admin list (confirmation shows the dry run).

**Run now** forces an entry (`improvements.forced`): the click submits its next
pending step at once, and every following tick submits the next one, past the
idle window, the engine switch, a world freeze and a task-queue pause (the admin
tick runs the engine through both). The media switch, an improvement step
already in flight and a busy deferral still hold it back. The flag clears itself
once the entry has nothing pending or running, and on **Pause** or **Stop run**.

**Failure vocabulary of `apply`.** A defect is a plain exception (its message lands in
the step's `error`; the step is retried once, then skipped).
`app.imagegen.base.BackendBusyError` and `app.core.improvements.base.CandidateBusy`
mean LOAD, not a defect: the step stays pending and keeps both its attempts. Raise
`CandidateBusy` when the subject is already being generated somewhere else — most
producers keep an in-flight set that a direct caller has to honour itself — or when
the backend the step needs is not available yet (check that BEFORE calling the
producer, whose own refusal would be a plain exception).

**Registration** — in the package's `on_load` module (see `docs/plugins.md`), so a
package without a verb can contribute one too:

```python
from app.core.improvements import registry
from .my_type import MyType

registry.register(MyType())
```

Registering the same `id` twice simply replaces the entry, so a force reload is
harmless. An entry whose type is not registered (a package went away) is skipped with
a readable error instead of blocking the queue. The built-ins under
`app/core/improvements/types/` are the worked examples; `subjects.py` there is where
the "which subjects exist / how is one regenerated" knowledge lives, so a type stays a
declaration.

| Built-in | Was es tut |
|---|---|
| `model_replace` | Re-generates every model a given mesh backend made, on another one |
| `fill_missing` | Generates missing models, expressions, clothing images, and prop variant front images; optional explicit mesh/image backends |
| `item_images` | Generates the image of every item without one through the item producer (`item` occasion; optional explicit image backend): world items and the shared-library items the world reaches (an inventory, a worn piece/item, a room placement, or a part one of those links — `subjects.world_item_ids`). Not a subject (`subjects.item_image_exclusion`): hairstyles and other mesh-only `garment` items (no image on purpose) and world outfit pieces, parts included (the clothing images cover them); a shared outfit piece the world reaches is one. A step is wrong (`invalid_reason`) once its item is deleted or excluded; an unreadable item table raises |
| `face_retexture` | Corrects stored character meshes for all or one character, scoped to all stored meshes or the current outfit |
| `image_rerender` | Re-renders portraits/gallery images of one image backend on another |
| `surface_bake` | Bakes the walkable-surface lattice of room and prop models |
| `mesh_from_tpose` | Generates the character mesh of every stored outfit combination that has a T-pose render but no model, for characters OFF the base-body pipeline (animals); a humanoid's outfit models belong to its Figure Build, so its steps are wrong (`invalid_reason`) and their T-pose renders go only when the artefact graph reaches them no more |
| `fallback_rerender` | Re-renders every image a fallback backend made (image meta `fallback_from`) EXPLICITLY on the backend its intended spec resolves to; while that spec resolves to nothing the step raises `CandidateBusy` and stays pending |

## Extension rig declarations (P1)

`app.core.extension_rig` provides these public readers:

- `rig_groups_for(character_name, profile=None)` returns applicable declaration
  dictionaries with resolved package physics defaults and ordered chains.
- `extension_bone_names(character_name, profile=None)` returns the validation
  context `{full_name: {parent, group}}` for `model_validate.validate_glb`.
- `resolved_extension_groups(character_name, profile=None)` returns applicable
  groups with `enabled`/`flip` from model options, including disabled groups.
- `extension_rig_fingerprint(groups, overrides=None)` hashes applicable
  declarations and overrides with an explicit operation-schema version.
- `motion_payload(character_name, profile=None)` returns `{rev, groups}` with
  stable resolved-content revision and `rest_deg=0`.
- `extension_metadata(character_name, profile=None)` returns the reserved
  sidecar shape `{fingerprint, groups, status, reason, metrics, per_tier}`. It does not
  run an operation or claim `applied`; its `attempted` flag is false.
- `app.core.extension_rig.region_declarations_for(character_name, profile=None)` returns the
  applicable `regions` declarations (channels, [plugin reference](plugins.md#optional-regions-declaration-channels))
  in declaration order, by the rig rules: `{id: "<package>:<id>", slot, bone, offset, axis, depth,
  radius, cone_deg, funnel, accepts, min_length, compress_min, exposed_only, interaction_kinds,
  from_rig, covered_by}`. `radius` / `depth` already carry the `attribute_params` factors and `accepts`
  is the plain op list. Read-only; it decides no exposure (a region under clothing stays listed) and
  places nothing — the bind-space channel is the collision record's (`docs/schnittstellen-3d.md`
  "Channels (version 7)").

`app.core.model3d` provides synchronous retrofit callables:

- `rebuild_extension_rig(character_name, signature=None, *, tier="full", force=False)`
  rebuilds one stored model/tier from its clean source, returning its extension
  result. Omitted signature selects the currently served model (including outfit fallback). A matching
  fingerprint is a no-op only for completed attempts (`attempted=true`); `force` retries unsuccessful attempts.
  A missing or stale low tier is repaired independently of a current full tier.
- `rebuild_character_extension_rigs(character_name)` processes every stored
  model for a character and is the extension-bones Improvements worker entry.
- `get_model3d_options(character_name)` and
  `set_model3d_options(character_name, updates)` read/write the existing
  `model3d_opts` block, including `extension_rig` boolean enabled/flip maps.
  Profile read-modify-write is locked; invalid override shapes raise `ValueError`.
- `set_model3d_rig(character_name, rig, *, signature=None)` updates the captured
  model sidecar under the same publication lock; an explicit signature selects
  a stored outfit model.

`app.blender.refine.apply_script(..., base_joints_only=False)` and
`app.core.model_validate.rig_frames_preserved(..., base_joints_only=False)` can restrict their
frame-preservation gate to the canonical 52 base joints when an operation
adds declared extension joints. Other refinement callers retain the complete
joint gate. Rebuild HTTP routes require administrator access.

Pass an existing profile when available to avoid another DB read. These
readers use package/template and slot/rig applicability conditions; they
contain no concrete group, slot or extension joint identifiers. See
[plugin rig declarations](plugins.md#optional-rig-declaration-p1) and
[the model/payload contract](schnittstellen-3d.md#extension-rig-contract-p1).

P1 processing uses a worker-local staging transaction for generation, uploads,
job retrieval, retrofit and low derivation. Nested operations share one hidden
same-filesystem stage. Publication checks the captured signature revision and
replaces meshes/textures/backups, tier sidecars, then the full sidecar under
short signature/directory locks. Readers capture metadata/revisions or response
bytes under the directory lock. `save_uploaded_model(..., signature=None)` is
blocking and the async upload adapter calls it through `asyncio.to_thread`.
A stale result returns `ok=false`, `status="stale"` and an explanatory error.
Rebuild preparation requires a normalized base-only clean source; operation
parameters (including reference checks and poses) are all declaration-required.

## Package LLM task catalog

`app.core.llm_tasks.register_plugin_task(task_id: str, spec: dict, package: str) -> bool`
registers `{label, category, priority?, fallback?}` in `TASK_TYPES`. Categories are
`chat|tool|helper|image`; priority is `low|normal|high`, default `normal`.
Invalid specs and core ID collisions return `False` and log a warning.
Unknown fallback parents are dropped with a warning. Prefer the `llm_tasks`
manifest mapping, which calls this API during parsing.

`app.core.llm_tasks.plugin_task_fallback(task_id: str) -> Optional[str]` returns
the declared parent. Routing consumers use `app.core.llm_router.fallback_parent(task)`
so declared parents and built-in routing rules stay in one place.

## Perception window reader

`app.models.perception_store.get_character_stream_between(perceiver: str,
start_game_ts: str, end_game_ts: str, limit: int = 400) -> List[Dict]` reads
one character's subjective perceptions using inclusive canonical game-time
bounds. Equal bounds include lines at that instant; unstamped utterances are
skipped. Rows contain `game_ts`, `speaker`, `content`, `kind`, `location_id`,
`room_id`, oldest first with perception ID as a tie breaker. The earliest
`limit` rows are returned; a non-positive limit returns no rows. Content comes
from the perception, so canonical speech that the character did not hear is
never exposed by this reader.


## Diary sources

`app.models.diary.register_diary_source(source_id, collect, *, type_label, icon,
delete=None, summary_input=False)` registers or replaces a source at plugin load.
Use a nonempty source id without colons that does not collide with a core type.
`collect(character_name, day_key)` returns entry dictionaries with `type`
(the source id), `content`, `timestamp` (system ISO for ordering), `game_ts`
(canonical game stamp), `id` (local id), and optional `metadata`.
The core copies each row, prefixes its id with `<source_id>:`, and sets
`deletable` according to whether the source supplies a delete callback.
GET `/diary/{user_id}/{character_name}` merges source labels and icons into
`types` and `icons`; the existing type filter applies to source entries.

`generate_for_day(character_name, day_key=None, *, for_summary=False)` includes
registered sources in the day view. `build_daily_summary_input` uses
`for_summary=True`, excluding sources unless they explicitly opt in with
`summary_input=True`. Display-only text therefore never feeds daily summaries.

DELETE `/diary/{user_id}/{character_name}/entries/{entry_id}` requires
`Depends(require_admin)`, including when the caller owns the character.
It calls `delete(character_name, local_id)` for the named source: unknown
source or a callback returning `False` yields 404, no callback yields 405,
and success returns `{"deleted": "<source_id>:<local_id>"}`. The callback must
scope deletion to the supplied character. The `user_id` segment is ignored,
so clients can use `me`. Existing diary read authorization remains in force.


## Effective stats (`app.core.stat_boosts`)

- `active_boosts(profile, *, now=None, strict=False)`
  returns each stat's active condition contributions with `condition`, `label`,
  integer `amount`, and `remaining_hours`. Only enabled definitions attached to
  `active_conditions` contribute. Expression triggers never contribute boosts.
  Conditions expire strictly after their duration; an unreadable start remains active.
- `effective_stat(profile, key, *, strict=False)` returns the base plus
  active boosts, floored at zero with no upper cap; missing stats return `None`.
- `effective_stats(profile)` returns every base stat with
  `base`, summed `boost`, effective `value`, and the contribution list `boosts`.

These helpers read without mutating profiles. Use them for decisions and display;
stat writers and LLM stat adjustments continue to use the base values (0–100).


## Secrets — `app.models.secrets` ✅

- `list_secrets(character_name, *, strict=False)` → all stored secrets owned by a character.
- `get_secret(character_name, secret_id)` → secret dict or `None`.
- `add_secret(character_name, content, category="personal", severity=2, related_characters=None, related_location=None, consequences_if_revealed="", source="manual", known_by=None, source_ref="", secret_id="")` → created secret dict; `source` accepts `"quest"` alongside the existing sources, and a non-empty `secret_id` overrides the generated id (for idempotent writers that pre-mint the id).
- `update_secret(character_name, secret_id, updates)` → the updated secret or `None`; writes only the editable keys (`content`, `known_by`, `discovered_by`, `category`, `severity`, …), `source_ref` stays.
- `add_known_by(character_name, secret_id, knower_name, discovered=False)` → whether the secret exists and the write succeeded (`False` also when the write failed); adds the knower, stamps first learning with `game_time().canonical()` in `known_at` (repeated learning preserves that stamp), and emits `secret.learned` after all locks are released when the knower is new.
- `delete_secrets_by_ref(character_name, source_ref)` → number deleted with the exact reference, scoped to this owner.
- `known_about_others_block(character_name: str) -> str` → known-about-others prompt text, or `""`; shared by chat and both thought templates (thoughts require `secrets_enabled`). Own secrets are excluded.
- `is_record(secret)` → whether `source == "record"`.
- `knows(secret, name)` → whether `name` is a knower, through its mind (a linked body knows what its leader knows) — use it instead of `name in secret["known_by"]`.

Secrets belong to the MIND (linked characters): every function above stores and
reads under the owner's mind (`app.core.linked_characters.mind_of`),
`known_by`/`discovered_by` store knowers as minds, a secret a body creates
carries `body` (the owner's prompt marks it "(as <body>)", a knower reads
"About <body>: …"), and the known-about-others lookup includes dormant owners.
The keyed lock is `"secrets"` keyed by the owner's MIND name.

The owner's `[known by: …]` annotation omits every name in `discovered_by`;
if no visible knowers remain, the annotation is omitted.

Record secrets keep their creator-assigned `source_ref` through edits. They are
excluded from the owner's own prompt, secret generation context, random hint
candidates and `has_secret`. They remain available to readers who know them.
`created_at` retains its existing timestamp format. Initial or manually edited
`known_by` entries have no learning stamp and use `created_at` for legacy ordering.

`KNOWN_PER_OWNER = 3` and `KNOWN_TOTAL = 8` bound only the known-about-others
prompt block. Stamped entries come first in descending learning order, followed
by unstamped entries in descending `created_at` order. Storage and `list_secrets`
remain unlimited. All secret read-modify-write operations serialize through
`keyed_lock("secrets", character_name)`.


## Character panels — `app.core.character_panels` ✅

A package that needs a real editor on a character (a list of entries with item,
condition and character pickers, a test button) registers a PANEL PROVIDER from
its `on_load` module; Game-Admin → Characters → Skills renders it generically
under the package's capability entry — or, when the provider has a
`tab_label` method (given the UI language), as a character sub-tab of its own,
shown per its optional `tab_visible` method (given the character). The provider contract (its four methods,
the card and field shapes, the field types) is in `docs/plugins.md` →
"Character panels". The core names no package: with no provider the routes
answer 404 and the Skills tab shows no panel (deletion test).

| Name | Contract |
|---|---|
| `panel_capability(package_id)` | The capability string `character_panel:<package id>`. Register with `app.core.hooks.register_provider(capability, fn, *, owner=None, multiple=False)`, passing the provider object as `fn` and the package id as `owner` |
| `has_panel(package_id)` | Whether a provider is registered for the package |
| `get_panel_provider(package_id)` | The registered provider or `None` |
| `FIELD_TYPES` | The renderer's whole field vocabulary: `text`, `textarea`, `int`, `bool`, `item`, `items`, `condition`, `characters`, `backend`, `loras`, `select` |
| `CORE_BLOCKS` | The blocks a panel section may embed with `core_block`: `linked_characters` (the link editor of `app.core.linked_characters`; `docs/plugins.md` → "Sections and core blocks"). Any other name is a contract error |
| `list_panel_tabs(character, lang="en")` | `[{"package", "label", "visible"}]` — every provider whose `tab_label` method answers a non-empty label for `lang`, in registration order; `visible` = its `tab_visible` method for the character (absent → `True`, raising → `False`). Unknown character → `PanelNotFound`. Route `GET /characters/{name}/panel-tabs?lang=` (admin) |

Every save goes through the core first: the submitted values are reduced to the
keys the card (or the create form) declares, coerced to the field's type
(`text`/`textarea`/`item`/`condition`/`backend` → stripped string, `int` → int
within `min`/`max`, `bool` → bool, `items`/`characters` → de-duplicated list of
non-empty strings, `loras` → list of `{"name", "strength"}` with a non-empty
stripped name, strength a float clamped to [-4, 4] (non-numeric → 1.0), first
of a name wins, anything else dropped, `select` → stripped string that must be one of the field's
`options` or the card's stored value) and checked against `required`. A failed check answers
`{"ok": false, "error": ...}` without calling the provider, so the provider
validates only what is specific to it (uniqueness, references, state). An
action runs only when declared (panel-level `actions` with `card_id` `""`, or
the card's); one with `input` needs a non-empty text, handed over as `value=`;
an action result's `open_character` passes through (Game-Admin opens it).

## Linked characters — `app.core.linked_characters` ✅

One mind in several bodies. A LINKED character (a body) names its LEADING
character in its profile (`linked_to`, plus `shared_soul_sections`); the leader
owns the mind. Only one family member stands in the world, the others are
DORMANT (`app.models.character.DORMANT_STATUS`). A package never re-implements
any of this — it asks here. Spec:
`docs/superpowers/specs/2026-11-05-linked-characters-design.md`.

| Name | Contract |
|---|---|
| `mind_of(name)` | The mind owner: the leader of a body, otherwise `name` itself. Every mind store (memories, thoughts, secrets, diary) is keyed by it |
| `leader_of(name)` | The leader a body is linked to, or `None` |
| `bodies_of(leader)` | The leader's bodies, sorted by name (`[]` for anybody else) |
| `family_of(name)` | Leader first, then its bodies sorted; `[name]` for an unlinked character |
| `is_linked(name)` | Whether `name` is a body |
| `present_member(name)` | The family member that is not dormant, or `None` |
| `shared_soul_sections(name)` | The soul sections a body reads from its leader (default `DEFAULT_SHARED_SOUL` = `soul`, `beliefs`, `lessons`; any of `SHAREABLE_SOUL_SECTIONS`, never `goals`); `()` when not linked |
| `soul_owner(name, section)` | Whose file a soul section (key `beliefs` or path `soul/beliefs.md`) is: the leader for a shared section of a body, else `name`. The soul reader (`load_source_file` callers), `soul_writer` and the soul editor all resolve through it; the editor refuses writing a shared section on the body (409 "edit it on <leader>") |
| `LOCKED_PROFILE_FIELDS` | `("gender", "age")` — a body reads them LIVE from its leader in `get_character_profile`; `save_character_profile` never stores them on a body |
| `swap_refusal(name)` | `""` or why `name` cannot leave its body now: `journey` (journey or movement target), `sleeping`, `interaction` (pair interaction, approach, open invitation), `prop_action`, `reading` (item-reading session), `party`. `SWAP_REFUSAL_TEXT[code]` is the English reason |
| `avatar_owner(name)` | Username of a user whose active character (`settings.active_character`) is `name`, else `""` — background-safe; `link` refuses such a character ("Pick another avatar for <user> first") |
| `delete_refusal(name)` | `""` or why `name` may not be deleted: a leader with bodies, or a present body whose leader is dormant. `delete_character` refuses with it |
| `link(body, leader, *, shared=DEFAULT_SHARED_SOUL)` | `{"ok", "error"}`. Refuses a self-link, unknown characters, temporary NPCs, a leader that is itself linked, a body that leads bodies, a body linked elsewhere, a non-shareable section, a character that is retired in a world variant (either side), a body that is some user's active character and a present body in a `swap_refusal` state. A NEW link makes the body dormant (`make_dormant`) and allows it to every user allowed the leader; the same leader again only updates the shared sections. The body's own former mind rows stay in storage, unread while linked |
| `unlink(body)` | `{"ok", "error"}`. Only a DORMANT body: status `''`, placed at the leader's current location and room (arrival room when none). A present body is refused ("revert first"). In a world variant a retired body can be unlinked too: it keeps its own refused age, never gets the leader's, and stays retired |
| `create_linked(leader, name)` | `{"ok", "error", "name"}`. A new body from the leader's TEMPLATE only, `linked_to` + default shared sections, created dormant, default skills seeded, allowed to every user allowed the leader |
| `make_dormant(name)` | Status `dormant`; location, room, point and seat cleared, no off-map return marker — raw writes, no compliance/party/discovery side effects |
| `place_at(name, location_id, room_id="")` | Raw placement (no compliance/party/discovery): location + room (arrival room when empty), the location's stand point, presence events |
| `swap_presence(from_name, to_name, *, items=(), reason="")` | `{"ok", "error"}` (+ `refusal` = the `swap_refusal` code of a refused swap, `items` = the ids that moved). One family, `from_name` present, `to_name` dormant, `from_name` in no refusal state (error = `SWAP_REFUSAL_TEXT[code]`). `to_name` gets `from_name`'s location, room, point, yaw, activity, pose key/flavor, feeling and seat; `from_name` becomes dormant (no placement, seat or off-map marker) and keeps its placement under `dormant_from` for the repair — both in ONE transaction. Then `items` move with force (`transferable` does not block; worn clothing never moves, another equipped item is unequipped first), every user controlling `from_name` controls `to_name` and is allowed it, and `location_changed` + `sync_topics.moved` go out for both. `reason` is only logged. The transformation package's transform/revert is this call |
| `repair_families()` | Number of families repaired — "exactly one present member per family": none present → the expected member stands at its own `dormant_from`, else at the most recent one of any member (never an invented location); two present → all but the expected member (else the leader) become dormant; users controlling a dormant member are switched to the present one. Runs at boot (after the packages loaded) and every 60 s in the periodic tick (not while the world is frozen or the queue paused) |
| `EXPECTED_PRESENT_PROVIDER` | `"linked.expected_present"` — an optional provider (`hooks.register_provider`): a callable given the leader that returns the member that SHOULD stand in the world (the transformation package answers with the body while transformed). Absent, `None` or a name outside the family = the leader |
| `describe(name)` | `{leader, bodies: [{name, status}], shared_soul_sections, status: "dormant"/"present", shareable, candidates, body_candidates}` — the editor payload of `GET /characters/{name}/link`; `candidates` = whom `name` may be linked to, `body_candidates` = who may be linked to `name` as a body (not linked, leading nobody, no temporary NPC; `[]` for a body) |
| `invalidate()` | Drop the cached link map. `save_character_profile` calls `note_saved(name, linked_to, shared)` after every committed write and `delete_character` invalidates — a writer of `linked_to` outside those needs it |
| `note_saved(name, linked_to, shared)` | The save hook: invalidates the map only when the stored link differs from it |

Admin routes (all `require_admin`): `GET`/`PUT`/`DELETE /characters/{name}/link`
(`PUT` body `{leader, shared_soul_sections}`), `POST /characters/{leader}/linked`
(`{name}`). Refusals answer 409 with the error text.

**The mind stores** resolve the name they are given through `mind_of` at their
choke point, so a package passes the ACTING character and never resolves it
itself: memories (`app.models.memory`, body-written rows carry `meta.body`,
`app.models.memory.memory_body(mem)`), thoughts (`app.models.thought_store`, rows carry `body`),
the day/week/season summaries (`app.core.day_consolidation`,
`app.core.memory_service`; the per-partner chat summaries stay with the body),
secrets kept and learned (`app.models.secrets`, `app.models.secrets.knows(secret, name)`) and the
core diary (`app.models.diary`, `metadata.body`). Consolidation runs once per
mind over the whole family: `app.core.day_consolidation.family_scenes(character_name, after_ts="", limit=50)`
is the family's not-yet-folded scene list (each scene once, newest first) and
`app.core.day_consolidation.scene_as(scene, reader)` the member a reader lived a
scene as ("" when it took part itself) — the "(as <body>)" mark. The chat and
thought templates get `linked_leader` (the one-mind identity line, system
part). A reset of a body skips every mind store (`register_reset_store(...,
mind=True)` for a package's); a fresh start of a dormant leader is refused.
A package's OWN per-character store that belongs to the mind keys its rows by
`mind_of(name)` at its own choke point and records the acting body in the row
(for example as `body` in its row metadata, rendered "(as <body>)").

## Package tables — `app.core.db`

A package that keeps world state of its own stores it in `world.db` (never a JSON
file), in tables prefixed with its id, created idempotently from its `on_load`
module (`CREATE TABLE IF NOT EXISTS`). Name a per-character column
`character_name`: the character-deletion sweep removes such rows like every
other per-character table. Wipes on a character reset go through a reset store
(next section).

| Function | Contract |
|---|---|
| `get_connection()` | The thread's connection to the current world's `world.db` — for reads |
| `transaction()` | Context manager around one atomic write: commits on success, rolls back and re-raises on an exception. Never hold it across an LLM/HTTP call; take keyed locks BEFORE it |

## Character reset stores

`app.core.character_reset.register_reset_store(key, fn, scopes=SCOPES, *, what, lock=None, mind=False)`
registers a package-owned store from its manifest `on_load` module. `mind=True`
marks a MIND store (keyed by `linked_characters.mind_of`): a reset of a linked
body skips it, a reset of the leader runs it. `SCOPES` is
`("memory", "reinit")`; use `(SCOPE_REINIT,)` for fresh-start-only state. Keys
must be unique, nonempty and must not collide with core stores/result fields.
Reloading the same key replaces its handler. Registration and snapshots are
protected by a registry lock; register before serving reset requests. Optional
`lock(name)` returns a context manager held around the handler AND its commit;
use the same keyed locks as ordinary writers, acquired before the DB transaction.

`fn(conn, character_name) -> int` runs synchronously in its own world-DB
transaction and returns a count of deleted/changed records. It must raise on
failure, must not commit the supplied connection, and must preserve other
characters' shared state. File cleanup must be idempotent and enforce resolved
path containment. The handler must guard any queued work that could recreate
its records (for example using a persisted reset generation).

`reset_character(name, scope="memory")` includes per-key counts and
`errors: [{"store": key, "error": message}]`; a failed key has value `None`,
never a fabricated zero. Other stores still run. `describe_scope(scope)` lists
registered keys and their `what` descriptions. The HTTP wipe returns that same
result. Core never imports package implementations. Both scopes also reset
derived beliefs/lessons/goals and `retrospect.last_at:<name>`.


### Per-turn tool availability and short form

`BaseSkill.brief` reads the `brief:` skill frontmatter: one English line,
at most 200 characters, saying when to use the tool and showing its input
shape. Without it the first description sentence is used; the plugin loader
emits one startup warning listing missing declarations. Long descriptions
remain unchanged for single-mode callers. Built-in skills use the same metadata.

Declare `pose_setter: true` on a verb in `plugin.yaml` to set
`BaseSkill.POSE_SETTER` (default false). The rp_first tool step hides those
verbs because state extraction owns pose.

`TurnFacts(character, mode, present, partner='')` is a frozen dataclass in
`app.skills.base`; mode is `thought`, `respond` or `act`, and present is a
tuple of exact character names. Override `available_now(facts)` in the package:
return `None` to offer the tool, or a short English reason to hide it for
this turn. Keep this a cheap state check. Incoming invitations must remain
answerable even after their senders leave. Do not mutate tool configuration.

`app.core.streaming.turn_tools(tools, facts, rp_first=...)` returns `(offered, hidden)`:
a list preserving input order and a tool-name-to-reason dictionary. It first
applies `decision_tools` (in-person suppression when a respond partner is
present), then pose-setter exclusion in rp_first, inactive `cleared_by` flag
exclusion, then each package availability hook. `inactive_clearing_tools`
reads flag declarations generically; a clearing verb stays available if any
state it clears is active. Existing `decision_tools` mapping callers keep
receiving mappings; list callers receive lists. The core names no skill.


### Read-only tool-menu validation sources

`app.core.prop_actions.offers(actor, *, lang="en") -> list[dict]` returns
same-room furniture actions with exact `prop_label` and `label`. A solo row
is requestable when `enabled`; a `required_partner` row needs an enabled
entry in `available_targets` (which names `partner`). These are also the
rows used by the named-request validator. Repeated placements may share names.
`piece_label(target, lang="en") -> str` reads the furniture display name.
`app.core.prop_action_engine.state_for(actor) -> dict` scopes `current`,
`outgoing`, `incoming` and `recent_results` to the participant. Current and
outgoing rows include `target` and action `label`; incoming invitations belong
in the open-questions block, not the proposal menu. Every row also carries
`actor`, `members` (the invitees, invitation order), `own_role`
(`actor`/`partner`), `consent` (`ask`/`react` — how the requester chose to
begin it, empty for a solo run), `consents` (`{name: pending|yes}` while it
waits), `declined_by`, `reaction` (a react run's partner reaction: `pending`, `accepted`,
`resisted`, `timeout`, `player`, `none`) and `can_resist`.

`app.core.prop_actions.furniture_for_pose(actor, pose_key) -> list[dict]` lists
the enabled solo furniture actions in the actor's room that hold `pose_key`
(offer rows, which carry `pose_key` for ability `pose`), then those holding
another pose of the same place group, nearest first; for `sleeping` the sleep
actions come first (`beds_for_sleep(actor)`: the enabled solo rows of ability
`sleep`, nearest first). `app.core.prop_action_engine.take_bed_to_sleep(actor)
-> dict | None` starts the first bed that accepts; `going_to_bed(actor) -> bool`
says whether a live sleep action has not put the actor to sleep yet.
`app.models.character.set_is_sleeping` with value True uses both: an awake
character in a room without a free room-owned lying place goes to bed instead
of falling asleep on the spot — the flag is set by the bed's sleep action on
arrival, so `is_character_sleeping` stays False until then (a Sleep verb then
reports "goes to bed" and does not send it off the map).
`app.core.prop_action_engine.take_furniture_for_pose(actor, pose_key) -> dict | None`
starts the first of them that accepts (the request result plus `label` and
`prop_label`), or returns None. `app.core.places.seat_missing(name, pose_key) -> bool`
says whether a solo pose needs a place the room has no free room-owned one
for; `app.models.character.set_pose_intent` refuses such a pose (returns
False, nothing written) — a package that sets poses reaches furniture through
`take_furniture_for_pose` instead.

`app.core.pair_reaction.answer(kind, reference, partner, accept, *, line="",
feeling=0, romantic=False) -> dict` answers a waiting pair action requested
with consent "react" and routes it by `kind`:
`app.core.prop_action_engine.react(partner, execution_id, accept, ...)` for a
furniture run — `accept=False` ends it (`cancelled` / `partner_resisted`), `True`
lets it go on (into the furniture at once if both already wait there) — and
`app.core.interaction_engine.react(partner, invite_id, accept, ...)` for a free
pair pose — `False` answers `resisted` (the invitation row ends `declined` /
`partner_resisted`, the pair never started), `True` starts it like an accepted
invitation (`started` / `approaching` / `cannot`). `line` is told to the room as
it is; `feeling` (-2..2) moves the partner's sentiment toward the actor by 0.05
per step, `romantic` the romantic tension by 0.02 per step, and a resist lowers
the actor's own sentiment by 0.03 (`pair_reaction.book`, `record_interaction`
type `pair_reaction`). An answer for a pair that no longer waits changes
nothing (a free pose answers `not_waiting`). A player-controlled partner is
never asked: it pushes a furniture run away with the ordinary `cancel` while it
is approaching — the same resist with `feeling` -1 — and ends a free pair with
the ordinary Stop. A free pair pose is started without asking by
`app.core.interaction_engine.start_without_asking(actor, partner, pose_key)`
(`POST /play/interact` with `consent` "react"); NPCs propose free poses only by asking.

`app.core.interaction_engine.check_can_pair(actor, partner, pose_key="", *, planned_order="") -> str` returns
an empty string when two distinct characters are awake, present and free to
receive a proposal, otherwise a refusal reason. With `pose_key` the packages
are asked too whether THIS pose may happen here (`participation.check`, kind
`"pose"`); their message is the reason. `planned_order` is the core's own binding of a free
pair's approach (`pair_orders`): the actors of that order are not refused as
travelling; packages leave it empty. Combine it with
`app.models.character.list_available_characters(include_pooled=False, *, include_dormant=False, strict=False)` and `partner_poses()` for
proposal menus. The latter returns `(pose_key, animation_kind)`, not display
labels; only free pair clips qualify. Pending invitations are answered through
the separate question flow and must not be copied into proposal menus.


### Tool-decision menus, context and open questions

`decision_menu(character_name) -> list[str]` supplies only the inputs needed
by an offered verb. The default heading says to copy names exactly. A skill
may override `decision_menu_heading: str` (also a property) with a short English
heading when entries contain structured objects, for example destination IDs.
The renderer prefixes the verb name and appends a colon. Keep entries compact;
notes must distinguish labels from the exact input to copy.

`tool_decision_context(character_name) -> str` defaults to an empty string.
An offered skill may supply one short state line that its brief/menu needs.
The renderer emits it as "<Tool>: <line>", even with an empty menu. Do not duplicate full roleplay
context or include another character's state unless this verb needs it.
For clothing, inventory menus already identify worn wardrobe pieces; the
free-text clothing verbs supply the acting character's current clothing state.

`app.core.hooks.register_provider(capability, fn, owner="<package id>", multiple=True)`
registers an independent contributor, idempotent per capability and owner.
`app.core.hooks.get_providers(capability)` returns all contributors in registration
order (plus an ordinary singleton if registered). Ownerless contributors use
the callback module/qualified name as identity. `unregister_owned_providers`
also removes contributors owned by that package. Ordinary registrations keep
their existing singleton replacement semantics; `get_provider` retrieves only
that singleton. Consumers of a multiple-provider capability must isolate errors.

`tool_decision.open_questions` uses multiple providers:
`fn(character_name, offered_tool_names) -> list[str]`. Each line names an open
question and the exact yes/no calls, including any required invitation reference.
The renderer aggregates every provider and logs/ignores each failing provider
independently. Both party and pair-interaction packages contribute; pair lines
keep their existing wording. A provider must emit nothing when its answering
verb is not offered.
