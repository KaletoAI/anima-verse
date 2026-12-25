# Skill-Pakete (Plugin-System)

Referenz des **Paketformats v1** — was in eine `plugin.yaml` darf und was der Loader
damit macht. Gegenstück: `docs/skill-core-api.md` beschreibt die **imperative** Seite
(welche Core-Funktionen ein Verb zur Laufzeit rufen darf).

Ein Skill ist ein **selbst-enthaltenes Paket** unter `plugins/` — ohne Änderung am
Hauptcode. Es bringt alles mit, was sein Skill braucht: Verb-Klassen, LLM-Templates,
Admin-Config-Schema, Character-Template-Fragmente, State-Flag-Lebenszyklen und
Spezies-Inhalte. Regeln und Architektur (R1–R7):
`development_instructions/done/plan-skill-plugin-architecture.md`.

Der Migrationsstand ist am Dateisystem ablesbar: Was unter `plugins/` liegt, ist
regelkonform paketiert; was noch in `app/skills/*.py` liegt, ist unmigrierter
Altbestand — heute noch vier Verb-Klassen in `app/skills/`: `OutfitChangeSkill`,
`OutfitCreationSkill`, `DescribeRoomSkill`, `VideoGenerationSkill`.

## Architektur

```
plugins/                          # Paket-Verzeichnis (Projektroot)
  mein_paket/
    plugin.yaml                   # Manifest (Paketformat v1)
    skill.py                      # Verb-Klasse(n), erben von PluginSkill
    templates/
      llm/skills/<skill_id>.md    # Tool-Name + Beschreibung (LLM-Meta)
      llm/tasks/<task>.md         # optionale eigene Task-Prompts
      character/<fragment>.json   # Character-Template-Fragmente
  installed/                      # Marketplace-Installationen (gitignored)

app/plugins/                      # Paket-Infrastruktur
  loader.py                       # Discovery, Manifest-Parsing, Instanziierung
  registry.py                     # Package/SkillEntry/FlagSpec/BodySlotSpec + Aggregate
  context.py                      # PluginContext (Service-API)
  base.py                         # PluginSkill (erbt BaseSkill)
```

**Ladevorgang** (`app/plugins/loader.py`):

1. `SkillManager.load_skills()` ruft `load_all_plugins()`.
2. `discover_packages(force=True)` scannt zuerst `plugins/`, dann
   `plugins/installed/`. Jeder Ordner mit `plugin.yaml` wird geparst
   (`_parse_package`) und in `app/plugins/registry.py` registriert. Bei
   ID-Kollision gewinnt das Repo-Paket; das installierte wird mit einer Warnung
   übersprungen.
3. **Abhängigkeits-Durchlauf:** Ein Paket, dessen `requires` nicht alle vorhanden
   sind, wird wieder ausgetragen — in einer Schleife, bis nichts mehr wegfällt, damit
   sich Ketten auflösen. Es bleibt dann komplett inert (keine Verben, keine Beiträge).
4. Beiträge werden verdrahtet: Template-Suchpfad
   (`prompt_templates.register_package_template_dirs`), Character-Template-Cache
   (`character_template.clear_template_cache`). Admin-Config-Schema, Flag-Specs und
   Default-Skills liest der jeweilige Konsument selbst aus der Registry
   (`config_subsections()`, `flag_specs()`, `default_enabled_skill_ids()`).
5. `on_load`-Module werden importiert (siehe unten).
6. Pro Verb importiert `load_plugin()` die Skill-Klasse und instanziiert sie mit
   `({"enabled": True}, PluginContext(pkg.id), **params)`; danach stempelt der Loader
   die Manifest-Flags auf die Instanz und holt Tool-Name/Beschreibung aus
   `templates/llm/skills/<skill_id>.md`.
7. Der Skill hängt danach wie ein Built-in im SkillManager (Per-Character-Config,
   Tool-Formate, `reload_skills()` verhalten sich identisch).

### Pakete pro Welt aktivieren

**Game-Admin → Setup → Packages** setzt `packages.enabled` in der
`config.json` der geöffneten Welt. Der Wert ist eine kommaseparierte Allowlist exakter Paket-IDs
(Ordnernamen), beispielsweise `human,movement,talk_to`. Leer bedeutet: **kein Paket aktiv**.
Auch noch nicht installierte IDs bleiben gespeichert. Die Installation allein aktiviert nichts.
Die Seite zeigt den Wert als Checkliste aller Paketordner (`GET /admin/world-settings/packages`,
`loader.package_inventory`), gruppiert nach `category` (Skills / Body & content / Adult), mit
Status pro Paket (aktiv, aktiv nach Neustart, aus nach Neustart) und Warnungen bei fehlenden
`requires`. `conflicts` erscheint nur als Hinweis („nicht an derselben Figur wie …“): es gilt
pro Charakter, beide Pakete dürfen in einer Welt gleichzeitig aktiv sein (z. B. `cat` und `human`).

Die Auswahl gilt **ab dem nächsten Serverstart**, nicht nach `reload_skills()`. Nur explizit
aufgeführte Pakete werden geladen. Ihre über `requires` benötigten Pakete müssen ebenfalls
aufgeführt sein; sonst bleibt das abhängige Paket vollständig inaktiv. Das betrifft auch
`always_load`-Verben, Character-Fragmente, Anatomie, Prompt-Templates, State-Flags und
`on_load`-Hooks. Gespeicherte Paket-Einstellungen bleiben ihrer bisherigen Welt-/Instanz-Schicht
zugeordnet; ihre Metadaten zu lesen aktiviert kein Paket. Die Auswahl wird pro Welt gespeichert.

Das ist unabhängig von `skills.<id>.enabled` (nur gewöhnliche Verben eines aktiven Pakets) und
der Skill-Aktivierung pro Character. Diese beiden Schalter aktivieren kein Paket.


## plugin.yaml — Manifest-Referenz (Paketformat v1)

```yaml
name: training                  # Pflicht — ohne name wird das Paket verworfen
version: "1.0.0"
description: Kurzbeschreibung des Pakets
capability_label: "Training"    # EIN UI-Toggle für alle Verben des Pakets

# Verben — Kurzform (skill_id/module top-level) oder Listenform:
skills:
  - skill_id: start_training
    module: skill.py            # Default: skill.py
    class: TrainingSkill        # Default: erste PluginSkill-Subklasse im Modul
    params: {active: true}      # Konstruktor-Kwargs (parametrisierte Verben)
    always_load: true           # immer laden, Aktivierung per Character
    default_enabled: false      # bei neuen Charakteren default-aktiv

templates:
  llm: templates/llm            # wird in den Prompt-Template-Suchpfad aufgenommen
  character:                    # Character-Template-Fragmente (siehe unten)
    - templates/character/courage.json

config_schema:                  # Admin-Settings-Subsections unter "Skills"
  training:
    label: Training
    fields:
      ttl_minutes: {type: int, label: "Auto-end after (min)", default: 120, min: 0}

state_flags:                    # Flag-Lebenszyklen (Flag-Lifecycle-Executor)
  - flag: is_training
    cleared_by: end_training    # skill_id des lösenden Verbs (Auto-Clear ruft es auf)
    prompt_when_set: "You are in a training session — end it with {clear_tool} when it is over."
    ttl_minutes: 120            # 0 = kein Zeit-Zerfall
    ttl_config: ttl_minutes     # Config-Feld des Pakets, das ttl_minutes überschreibt (Default ttl_minutes)
    reset_on_location_change: true
    distracting: false           # true: a set flag occupies attention

world_tables:                   # the package's own tables in world.db and their side
  training_plans: character
  training_sessions: play
```

### Paket-Ebene

| Feld | Pflicht | Beschreibung |
|---|---|---|
| `name` | ja | Ohne `name` verwirft der Loader das Paket. Die **ID** ist dagegen immer der Ordnername (`pkg.id`) — auf sie zeigen `requires`/`conflicts` und `skills.<id>.enabled` |
| `version` / `description` | nein | Reine Metadaten (Marketplace-Anzeige) |
| `category` | nein | Gruppe auf Setup → Packages: `skill`, `content` oder `adult`. Fehlt sie (oder ist sie unbekannt), gilt `skill` für ein Paket mit Verben, sonst `content`. Reine Anzeige — Laden und Aktivierung hängen nicht davon ab. Pakete mit Adult-Inhalten (privates Packs-Repo) deklarieren `adult` |
| `skills` / `skill_id` | nein* | Listenform oder Single-Skill-Kurzform. *Ein Paket ohne Verben („Content-Pack") ist erlaubt, solange es mindestens einen Beitrag liefert (LLM-Templates, Character-Fragmente, `config_schema`, `state_flags`, `silhouette`, `body_slots`, `piece_slots`, `expressions` oder `on_load`). Beiträge gelten, sobald das Paket im Dateisystem liegt — das enabled-Gate betrifft nur Verben |
| `always_load` | nein | Default für `skills[].always_load` aller Verben des Pakets |
| `enabled_default` | nein | Lade-Gate-Default für Verben OHNE `always_load`, wenn weder `skills.<id>.enabled` in der Config noch die Env-Bridge etwas sagen (z.B. `true` für Kern-Verben wie `talk_to`, `movement`, `act`, `interact`, `take_photo`) |
| `env_prefix` | nein | Nur Altbestand: Präfix der Env-Bridge-Variable `<prefix>ENABLED` (Default `SKILL_<ID>_`). Neue Pakete nutzen `ctx.get_config` |
| `llm_tasks` | no | Mapping of task IDs to `{label, category, priority?, lane_priority?, fallback?}`. Categories: `chat`, `tool`, `helper`, `image`; priorities: `low`, `normal` (default), `high`. `lane_priority` (`chat` / `normal` / `low`) sets the call's rank on the model lanes (`llm_lanes.lane_priority_for`) — `chat` for a short call someone in the scene waits for; the cache key stays the task's own. Fallback names an existing task. Unknown parents are dropped with a warning; core task IDs cannot be replaced. Task declarations also count as a content contribution. Only active packages with satisfied dependencies contribute tasks; discovery rebuilds them after removal. Inventory scans do not register tasks. |
| `templates.llm` | nein | Ordner relativ zum Paket; gleiche Struktur wie `shared/templates/llm/`. Existiert er nicht, gibt es eine Warnung und keinen Beitrag |
| `templates.character` | nein | Liste von Fragment-JSONs (siehe unten) |
| `config_schema` | nein | Subsections für `/admin/settings → Skills` |
| `state_flags` | nein | Flag-Deklarationen mit Lebenszyklus. Flags können WERTE tragen (`training_focus: sparring`, gesetzt per Rule-Action `set_flags`, leerer Wert löscht) und stehen als optionale `{platzhalter}` in Body-Slot-Prompts sowie als Rule-Condition (`training_focus`, `stamina>50 AND is_training`) zur Verfügung |
| `world_tables` | if the package creates tables | Mapping of every table the package creates in `world.db` to its side: `build` (what someone built — part of a world's build export), `character` (who a character is), `play` (what happened in this world) or `derived` (recomputed). `app/core/world_partition.py` holds the core's table and asks this key for the rest; a table without a side is never exported and fails `scripts/smoke_world_partition.py`. Read from the manifest whether or not the package is active in the world. A core table cannot be reassigned; an unknown side is dropped with a warning |
| `world_kv` | if the package writes `world_kv` keys | Mapping of a key PREFIX (e.g. `"training.last:"`) to its side, same sides and rules as `world_tables`; a core key or prefix cannot be reassigned. The done-marker of a package's own migration belongs here with its whole key (`migration.<name>_v1: play`; `build` when it writes build data, so that the marker travels with the build export); without it `scripts/smoke_variant_identity.py` fails |
| `expressions` | no | Mood / face expressions the package adds to the catalog while it is active: `{entries: {<key>: {set, label, prompt, synonyms: []}}, synonyms: {<key of a shipped entry>: [word, …]}}`. They lie below both stores and are never written into one (`app/core/expression_sets.py`): a store's own entry of the same key wins, an entry whose set does not exist is not offered, a word the set already answers to is left out, and the synonyms go only to an entry the world has not replaced by its own version. Editing such an entry in Poses → Expressions saves this world's own version; deleting or renaming it is refused (409). Without the package they are gone, and a world's version of a set that names one works without it |
| `requires` | nein | Paket-IDs, die vorhanden UND am Charakter aktiv sein müssen. Fehlt ein Paket im Dateisystem, bleibt dieses Paket komplett inert; ist es am Charakter inaktiv, lassen sich die Verben nicht aktivieren |
| `conflicts` | nein | Paket-IDs: solange eines davon am Charakter aktiv ist, sind die Verben dieses Pakets nicht aktivierbar (wirkt in beide Richtungen) |
| `capability_label` | nein | EIN UI-Toggle für ALLE Verben des Pakets (SkillsTab) — z.B. `"Party"` für invite/join/leave oder `"Sleep"` für sleep/wakeup |
| `capability_description` | nein | Menschenlesbarer UI-Text der Fähigkeit (SkillsTab-Detail) — die Verb-Beschreibungen sind LLM-Tool-Prosa („call FollowDressCode") und adressieren den Charakter, nicht den User |
| `on_load` | nein | Modul (Pfad relativ zum Paket, darf den Paketordner nicht verlassen), das beim Laden importiert wird — für Code-Beiträge OHNE Verb, z.B. `app.core.hooks.register_provider` oder ein Improvement-Typ. Zählt selbst als Paket-Beitrag; läuft bei jedem Force-Reload, Registrierung also idempotent halten |
| `being` | nein | Spezies-Nomen für die Szenen-Komposition (`person`/`animal`/…, Default `person`) — „Compose exactly one person and one animal…" statt Katzen als „people" zu zählen |
| `apply_to` | nein | Template-Selektor (Namen/`*`/`{feature}`) für die Spezies-Inhalte (`silhouette`/`body_slots`/`piece_slots`); ohne ihn zählen die Selektoren der Character-Fragmente |
| `silhouette` | nein | `{asset: <relpath>, anchors: {slot: [x%, y%]}}` — UI-Paper-Doll der Spezies |
| `body_slots` | nein | Körper-Slot-Deklarationen (s.u.) |
| `undressed_prompt` | nein | Text, den ein ausgezogener Freitext-Charakter (Template ohne Outfit-System, `outfit_worn` aus) in allen Prompts statt des Core-Texts „no clothes" trägt; gilt für die `apply_to`-Templates des Pakets. Zählt als Paket-Beitrag |
| `piece_slots` | nein | Kleidungs-Slot-Topologie der Spezies (String oder `{id, label, portrait}`); ohne Deklaration gilt der Core-Default (`inventory.VALID_PIECE_SLOTS`) inkl. Core-Reihenfolge/-Labels. `portrait: true` = Kleidungsstücke dieses Slots erscheinen im Ausdrucksbild (Taille aufwärts); ohne Deklaration zeigt es keine Kleidung. Body-Slots tragen dasselbe Flag: Gesichts-Prompt + `face`- und `portrait`-Slots (exposed nur unbedeckt) samt deren LoRAs bilden dort den Charakter. Ein Template mit `features.expression_head_only` rendert nur Kopf und Hals: Gesichts-Prompt, keine Kleidung, nur `face`-LoRAs |

`state_flags[].distracting` is an optional boolean (default `false`), exposed
as `FlagSpec.distracting`. When true, a truthy value of that flag in the
character profile makes `app.core.attention.is_distracted` return true.
This declaration adds no lifecycle or pose changes.

### Verb-Ebene (`skills[]`)

Alle Flags sind optional und schalten nur **ein** — die Klassenattribute bleiben die
Grundlinie, der Loader setzt nie auf `False` zurück.

| Feld | Beschreibung |
|---|---|
| `skill_id` | Pflicht. Ein Eintrag ohne `skill_id` wird stillschweigend übersprungen |
| `module` | Datei im Paket (Default `skill.py`) |
| `class` | Explizite Klasse (nötig bei mehreren PluginSkill-Klassen pro Modul); ohne Angabe die erste gefundene |
| `params` | Konstruktor-Kwargs — EINE Klasse kann mehrere Verben bedienen |
| `always_load` | Immer laden, Aktivierung per Character (ignoriert das enabled-Gate) |
| `default_enabled` | Neue Charaktere bekommen den Skill aktiviert (`registry.default_enabled_skill_ids`) |
| `default_for` | List of character template names whose closed skill list (`default_skills` in `shared/templates/character/<name>.json`) this verb joins — for new characters and temporary NPCs of that template. A template never names a verb of a package that ships elsewhere |
| `label` | What an admin page calls the verb (English, translated through `shared/languages`); without it the tool name in words |
| `storyteller` | Its row in Game-Admin → Storyteller: `{hint: <one sentence>, enabled: true}`; `enabled` = on in a world that has not decided yet (default off) |
| `singleton` | State-setzendes Tool: nur der LETZTE Call pro Stream zählt (Dedupe) |
| `suppress_in_person` | Verb wird unterdrückt, solange die Gesprächspartner im selben Raum sind (Bewegungs-/Fernkommunikations-Verben) |
| `cascade_brake` | reply_only_to-Gate für Messaging-Kaskaden greift auf dieses Verb |
| `search_intent` | Der Search-Forcing-Hint (User fragt nach realen Infos) zielt auf dieses Tool |
| `delivers_speech` | Über dieses Verb erreicht wörtliche Rede jemanden (TalkTo/SendMessage) — das B-lite-Sprachnetz prüft Thought-Turns dagegen |
| `intents` | Intent-Typen, die dieses Verb ausführt (F6) — die Klasse implementiert `handle_intent()`; Default = Payload-Durchreichung an `execute()` |
| `intent_payload_keys` | Intent-Params mit dem vergleichbaren Inhalt (Redundanz-Skip: Intent vs. bereits ausgeführtes Tool im selben Turn) |
| `user_notification` | Tool-Ergebnis wird User-Notification — generisch gelesen via `skill_manager.tool_names_with_flag` |
| `remote_comm` | Verb erreicht NICHT anwesende Charaktere (World-Setup-Checkliste „Kommunikation") |
| `progress_type` | Generischer Fortschritts-Typ (`image`, `search`, `talkto`, …) für zählbasierte Intents |

**Nicht über das Manifest setzbar** (nur als Klassenattribut, weil sie den
Ausführungszeitpunkt ändern und nicht bloß Metadaten sind): `DEFERRED` (Tool läuft
erst NACH der Chat-Antwort) und `CONTENT_TOOL` (Ergebnis muss in die RP zurück, im
`rp_first`-Modus mit Chat-Retry). Beide liest der Core generisch per `getattr`.

Ebenfalls nur als Klassenattribut: `FAILURE_LINE` — die Erzählerzeile, die der Raum
hört, wenn ein verzögerter Aufruf dieses Verbs scheitert. Englisch, einziger Platzhalter
`{actor}` (z. B. `"{actor} tries to take a photo, but it does not work out."`). Sie läuft
durch `t()`, die deutsche Übersetzung gehört also nach `shared/languages/de.json`. Ohne
das Attribut (oder ohne `{actor}`) hört der Raum die generische Zeile „{actor} tries, but
it does not work out — nothing came of it." (`streaming._failure_line`).

**Abhängigkeits-Semantik (F9):** „Aktiv am Charakter" heißt für Verb-Pakete:
mindestens ein Verb ist für den Charakter aktiviert; für Content-Packs: mindestens ein
Template-Fragment greift auf das Template des Charakters. Durchsetzung: Lade-Zeit
(`requires`-Präsenz), Skills-API (`blocked_reason` in
`GET /characters/<c>/skills/available`), PUT-Enable (409) und SkillsTab (Toggle
deaktiviert + Begründung). Beispiel im Repo: `plugins/cat` deklariert
`conflicts: [human]`.

### LLM-Templates

`templates/llm/` wird dem Template-Suchpfad **angehängt**: gesucht wird erst der
Haupt-Tree `shared/templates/llm/`, dann die Paket-Ordner in Paket-ID-Reihenfolge
(`prompt_templates.template_search_dirs`). Ein Paket kann ein Haupt-Template also
NICHT überschreiben, nur eigene ergänzen.
`skills/<skill_id>.md` liefert Tool-Name + Beschreibung im bekannten Format
(Frontmatter `name:`, Body = Description) und wird vom Loader automatisch auf die
Skill-Instanz angewandt — die Klasse muss `name`/`description` nicht selbst setzen.
Weitere Frontmatter-Keys werden durchgereicht: `action_hint:` ist die kurze
„Character does X"-Zeile für den Constrained-Tool-Prompt (Fallback ohne Deklaration:
generische Trigger-Zeile). Leerer Body = die Beschreibung der Klasse/Config bleibt
erhalten. Ein Paket darf unter `templates/llm/tasks/` auch eigene Task-Prompts
mitbringen (Beispiel: `instagram_caption.md` im instagram-Paket).

### Character-Template-Fragmente

Ein Fragment ist ein Extension-Template (gleiche Merge-Semantik wie `base:`-Merges)
plus `apply_to`-Selektor:

```json
{
  "apply_to": ["human-roleplay"],
  "sections": [
    {"id": "traits", "fields": [
      {"key": "courage", "label": "Courage", "type": "number",
       "store": "status_effects", "default": 30, "hint": "0-100 ..."}
    ]}
  ]
}
```

`apply_to`: `"*"` (alle Templates) · Liste von Template-Namen · `{"feature": "<flag>"}`
(alle Templates mit diesem Feature). Wird das Paket entfernt, verschwinden seine
Felder aus den Templates — paketeigene Stats gehören damit dem Paket (R2). Ein
unlesbares Fragment wird geloggt und übersprungen, das Paket lädt trotzdem.

**Von Zuständen überschreibbar (`"state_override": true`).** Ein `select`-Feld, das im
Profil liegt (kein `store`), darf von einem Zustand überschrieben werden: Game-Admin →
Zustände → „Field overrides“ (neben „Stat boosts“) setzt `field_overrides: {key: value}`
am Zustand. Wirksam ist der Wert des zuletzt begonnenen aktiven Zustands
(`app.core.field_overrides.effective_field`). Der Prompt rendert diesen wirksamen Wert,
die Charakter-Ansicht zeigt ihn neben dem gespeicherten. Weil ein Zustand den Wert von
Zug zu Zug ändern kann, gehört zu so einem Feld `"prompt_volatile": true`. Ein anders
gebautes Feld mit dem Schlüssel wird mit einer Warnung ignoriert.

**Locomotion override (`locomotion: {walk?, run?}`).** A state may replace the
clip a moving figure plays: Game-Admin → States → "Walk animation override" /
"Run animation override" pick a clip KIND of the shared clip library
(`animation_clips.clip_kinds`, offered by `GET /admin/prompt-filters/data` as
`clip_kinds`); empty = no override. Stored in the state's `meta.locomotion`
(validated by `prompt_filters.validate_locomotion`: only the two slots, only
existing kinds). The worldmap delivers the resolved result per character as
`locomotion` (`prompt_filters.collect_locomotion`: enabled + triggered states,
per slot the first by ascending id wins) — see `docs/schnittstellen-3d.md`,
character row. The ground keeps precedence: swimming/crawling are never replaced,
and a figure whose clip set lacks the kind plays its normal clip.

### Body-Slots (Spezies-Pakete)

Der Body-Slot-Core (`app/core/body_slots.py`) führt die Deklarationen aus — kein
Slot-/Spezies-Name im Core; eine neue Spezies ist ein neues Content-Paket
(`plugins/human`, `plugins/cat` sind die Vorlagen):

```yaml
apply_to: ["human-roleplay"]      # welche Templates diese Spezies sind
silhouette:
  asset: assets/silhouette.svg
  anchors: {top: [50, 33], bottom: [50, 55]}   # Slot-Marker-Positionen (x%, y%) im Bild
piece_slots:                              # String oder {id, label, portrait}
  - top
  - {id: outer, label: Coat, portrait: true}   # portrait: im Ausdrucksbild (Taille aufwärts) sichtbar
body_slots:
  - id: hair
    face: true                            # Fragment gehört auch in Portrait-/Ausdrucks-Prompts
    mesh_item: hair                       # mesh-only garment kind worn for this slot (default "")
  - id: torso
    portrait: true                        # neben face: im Ausdrucksbild (Taille aufwärts) sichtbar
    attributes:
      color: {type: str}
    prompt:
      always: "{color} hair"
  - id: tail
    covered_by: [bottom]                  # verdeckende Kleidungs-Slots; ohne = immer sichtbar
    applies_to: {gender: [female, girl]}  # Profil-Feld-Bedingungen
    back: false                           # von hinten sichtbar? (Default false)
    base_body: false                      # part of the base-body description? (default false)
    base_body_negative: "tail"            # appended to the base-body negative (default "")
    base_body_prompt: "{size} tail"       # appended to the base-body description (default "")
    attributes:
      size: {type: select, options: [small, medium, large], interest_aliases: {...}}
      lora: {type: lora_select}           # Mechanismus; das konkrete LoRA bleibt per-NPC-Config
    prompt:
      always: "…"                         # immer
      covered: "…"                        # nur bedeckt → fließt in die allgemeine Personenbeschreibung
      exposed: "…"                        # nur unbedeckt
```

| Slot-Feld | Beschreibung |
|---|---|
| `id` | Pflicht — ohne `id` wird der Eintrag übersprungen |
| `covered_by` | Kleidungs-Slots, die den Slot verdecken; leer = immer sichtbar |
| `applies_to` | `{profilfeld: [erlaubte Werte]}` — Slot gilt nur für passende Charaktere |
| `attributes` | `{name: {type: …, options: …}}`. Optional `default: {apply_to: <Template-Selektor>, value: <text>, by: {<profilfeld>: {<feldwert>: <text>}}}` — füllt einen UNGESETZTEN Wert nur im `exposed`-Fragment der passenden Templates (bedeckt spricht der eigene Aussehenstext) (`by` zuerst, sonst `value`; ohne Treffer und ohne `value` = ""); ein so vertretenes Attribut darf leer sein, das Wort entfällt dann statt des ganzen Fragments. Der Editor zeigt den Wert grau, gespeichert wird er nie. `interest_aliases` (`{kanonischer_wert: [phrase, …]}`) ist das Attraction-Matching: Phrasen im romantic_interests-Text der GEGENSEITE matchen gegen den Slot-Wert dieses Charakters — der Core hat keine Alias-Tabellen. `llm_generable: false` hält das Attribut aus World-Dev heraus: es steht nicht in der Feldliste des LLM, und ein trotzdem gelieferter Wert wird verworfen — der Wert bleibt dem Editor überlassen (Default `true`; `lora_select` und der `mesh_part`-Schalter sind immer ausgenommen) |
| `prompt` | `always` / `covered` / `exposed` (s.o.) |
| `face` | Fragment gehört auch in Portrait-/Ausdrucks-Prompts (`prompt_fragments(face_only=True)`) |
| `mesh_input_prompt` | `{attribute: <name>, values: {<option>: <text>}}` — nur für Mesh-Eingaben (T-Pose-Renders der Bild→3D-Kette, `prompt_fragments(mesh_input=True)`): der Text zum gespeicherten Wert des Attributs (Groß-/Kleinschreibung egal) kommt als zusätzliches `exposed`-Fragment dazu; ein Wert ohne Eintrag ergibt nichts. Nur solange der Slot unbedeckt ist. Die Rückansicht nimmt die optionale Tabelle `back_values` (ohne sie: nichts), damit Vorder- und Rückansicht dasselbe beschreiben — unabhängig von `back`. Beispiel: das `hair`-Slot des human-Packs legt langes Haar hinter die Schultern (vorn) bzw. den Rücken hinab (hinten), kurzes bleibt unberührt. Ungültige Deklaration verwirft das Paket |
| `back` | Die Anatomie ist auch von HINTEN zu sehen. Rückansicht-Renders — die T-Pose-Back-Referenz der Bild→3D-Kette — behalten nur `exposed`-Fragmente solcher Slots und deren LoRAs; alles andere beschreibt die Vorderseite und zöge die Figur zur Kamera herum. `always`/`covered` sind nicht betroffen: sie beschreiben die ganze Person, nicht eine Seite. Default `false` |
| `base_body` | The slot belongs to the base body (`app/core/base_body.py`): the unclothed A-pose figure of a humanoid character on the `base_body` model pipeline, which the outfits are built on — rendered with the character's hair under the hair method `body` (the default, `base_body.hair_text`), bald under `hairdeck`. Only the `always` fragment of such a slot enters the base-body description (`prompt_fragments(base_body=True)`, neutral state, no `covered`/`exposed`); a slot without the flag stays out — hair (which enters the base views through `base_body.hair_text` instead), and every anatomy pack slot unless it opts in. The human pack flags `eyes`, `skin` and `build`. Default `false` |
| `mesh_item` | Mesh-only item slot: the garment kind (a string, e.g. `hair`) whose own mesh this slot describes on the base-body pipeline. `body_slots.mesh_item_slots` returns `{kind: slot}` for the slots that apply to a character; the item (category `garment`, field `garment = {kind, slot, body_slot}`) is worn through the state key `equipped_mesh_pieces`, never `equipped_pieces`, so no 2D prompt, outfit signature, outfit preset or LLM outfit skill sees it. Its text is derived from the slot (`body_slots.slot_fragment`); the human pack declares `mesh_item: hair` on `hair` (`app/core/garment_hair.py`) — used by the hair method `hairdeck` only; under `body` the hair is part of the body mesh and no hair item is made. A non-string value is logged and dropped. Default `""` |
| `base_body_negative` | Text appended to the base-body negative (`base_body.base_negative`) for every character the slot APPLIES to (`applies_to`, species) — independent of `base_body`. A package uses it to keep what its slot describes out of the base views, which the core's generic negative cannot name; e.g. a hypothetical `tail` slot declares `base_body_negative: "tail"`. The text is part of the base signature, so changing it renders a new base body. Default `""` |
| `base_body_prompt` | Text appended to the base-body DESCRIPTION (`base_body.base_appearance`, after the `always` fragments of the `base_body` slots) for every character the slot APPLIES to — independent of `base_body`, like `base_body_negative`. A template with `{attr}` placeholders rendered from the character's slot values like the other fragments (`body_slots.base_body_fragments`, neutral state): a placeholder without a value drops the whole text. A package uses it to bring a body-shape attribute into the base render without putting its other fragments there; e.g. a hypothetical `tail` slot with a `length` attribute declares `base_body_prompt: "{length} tail"`. Part of the base signature (through the view prompts), so a changed text or value renders a new base body. Default `""` |

Werte pro Charakter liegen im Profil (`body_slots: {<slot>: {<attr>: <wert>}}`).
Fragmente mit fehlenden Attribut-Werten entfallen komplett (kein halb gerendertes
`{size}`), außer ein `default` vertritt das Attribut. Die Fragmente gehen auch mit
Referenzbild mit (F3). Ein Freitext-Charakter (Template ohne Outfit-System) hat
keine Pieces: seine Slots mit `covered_by` sind bedeckt, solange er angezogen ist
(`outfit_worn`), und unbedeckt, sobald er ausgezogen ist.

#### Optional `rigs` declaration (P1)

A slot may carry a list of validated extension groups under `rigs`. All identifiers and operation
parameters come from the package. The core accepts any non-empty `op` string
and stores `params` as a mapping. The mesh runner validates supported
operations and parameters before changing geometry.

```yaml
body_slots:
  - id: example_slot
    attributes:
      example_attribute: {type: select, options: [enabled, disabled]}
    rigs:
      - id: example_group
        op: appendage_chain
        chains:
          - - {bone: ExampleBone1, parent: "<base Mixamo joint name>"}
            - {bone: ExampleBone2, parent: ExampleBone1}
        # Abbreviated: supply ALL operation and reference-frame params below.
        params: {anchor_bone: "<base joint>", anchor_offset: [0, 0, -0.09], cut: 0.15}
        applies_to:
          example_profile_field: [enabled]
          attributes.example_attribute: [enabled]
        freq_hz: 2.2
        zeta: 0.15
        gravity: 0.35
        spill: 0.0
        flatten: 0.0
        stretch: 0.0
        spread: 0.5 # Transverse compensation, capped at 1.6.
        flatten_floor: 0.6 # Omit to inherit effective squash_min.
        translate: 0.0
        sag_max_deg: 25 # Defaults to max_deg when omitted.
        spill_max_deg: 25 # Defaults to sag_max_deg when omitted.
        head_sag: 1.0
        attribute_profiles:
          example_attribute:
            enabled: {freq_hz: 0.8, zeta: 1.2, gravity: 1.1}
        gain: 1.0
        max_deg: 25
        axis_gain: [1, 1, 1]
        squash: [0.6, 1.4]
        rest_max_deg: 90
        straighten_deg: 0 # Off; positive values remove bends as rest increases.
        freetext_clothing_gain: 1 # Clothing factor without resolved item pieces.
```

Replace the base-joint placeholder with a name from
`shared/models/rig/joints.json` (the optional `mixamorig:` prefix is accepted).
Each chain is non-empty and ordered parent first: a link's parent must be a
base joint, an earlier full name in that same chain, or (first link only)
a link bone of another rig on the same slot. Extension names must
be non-empty and distinct after the same normalization as the base contract.
Group IDs must also be unique across loaded declarations.

`applies_to` is an AND of case-insensitive scalar comparisons against allowed
value lists. Profile-field keys inspect the profile. `attributes.<key>` keys
inspect `profile.body_slots[<this slot>][<key>]`; a bare declared attribute key
also selects that slot value. Explicit `attributes.` keys avoid ambiguity.
These conditions are available both on the slot and inside each `rigs` entry; the rig
must additionally pass the package/template and slot applicability filters
unless its own `rigs[].templates` selector replaces those filters.
An omitted condition map applies without further filtering. For both slot and
rig conditions, YAML `null` in an allowed list matches a missing or explicitly
null value only; it does not match `""` or the literal string `"none"`. Both
operands use the same normalization; other scalars compare as trimmed lowercase
strings.

`exposed_only: true` (boolean, default false) marks a rig group whose detail
exists only while its slot is uncovered. A base body (every humanoid has one
on the base-body pipeline) then also gets a **covered variant** `model3d/covered/<bsig>.glb`,
built from the same clean prerig source with every other group identical
(same colour markers, same placement) and without the `exposed_only` groups.
An outfit model is built on the covered variant when the worn pieces HIDE the
group (`extension_rig.cover_state` is `hidden`, see `hide_under` below: a piece
on a `hide_under` slot, or in a mesh mode without a body collider over a group with `drape_collider`)
and do not set
`outfit_piece.exposed_detail: true` (the item editor's "Shows
detail through (sheer)", offered only for pieces touching such a slot —
`GET /inventory/body-under-piece` → `exposed_detail_slots`); otherwise onto the full base. The
outfit sidecar records `base_variant` (`covered`/`rigged`); a piece whose flag
changes makes its wearers' outfit models stale (`stale_reason:
detail_changed`). 2D renders are unaffected. The core never names the group.

`when_off` (`nothing` | `neutralise`, default `nothing`; `pair_tip` groups only) says
what a group leaves where it would sit while a base model has it switched off
(the base body tip panel's switch). `nothing` keeps the source surface as the
mesher made it. `neutralise` levels it: around the source's apex (where the
source group located the part — its colour marker or crest, an offset moves only
a part that is on), the region max(1.2 × R, 12 mm, stub radius + wall + 3 mm),
fading over 0.8 × that (R = the marker's equal-area radius, without a marker the
stub radius), is flat-subdivided and moved along the surface normal onto a
quadratic fitted to the outer skin on the ring 1.8–2.5 × that radius, so the
curve stays and the mesher's own tip, disc or crater goes; a second sheet under
it is only lowered and ends 1 mm below the skin. Only the mesh changes: the
texture stays as it is (Ruling A53). No bone is built. The base body tab's "Tip
smoothing (local)" row reports it ("Smoothed — part is off", tip height and the
source bump above the fitted surface before → after); switching the part on or
off makes that row due. When the source placement is missing nothing changes
and the row says so. CPU only, in the extension rebuild.

`contact_free: [<clothing slot>, ...]` (list of non-empty strings, default empty; also on a `channel`
region, see below) names the clothing slots the group's ATTACHED PART needs free for a contact clip
(`app/core/contact_clothing.py`, owner decisions 2026-11-25). A pair or group clip declares contact relations
(`{part, at, target}`, the clip's `contact_relations` or a package default for its kind); the role in `part`
needs every `contact_free` slot of the rig groups that apply to its body, the `at` role of a `channel` target
those of its applicable channel regions; a `mouth` or hand target asks nothing of the receiving role. A worn
piece that sits on (`slots`) or `covers` such a slot blocks the clip — unless it is worn open or carries
`outfit_piece.open_below: true` (a skirt, a dress, a kilt; the item editor's "Open below" switch, offered only
for pieces touching a declared slot — `GET /inventory/body-under-piece` → `contact_free_slots`). A blocked clip
is refused with the code `clothing` and a reason naming who still wears what (`message` for the LLM, rendered
from `chat/contact_clothing.md`; `reason_text` for the player); nothing is taken off automatically. A character
dressed by free text keeps its package's start-time undress and never blocks. A clip WITHOUT relations is checked by
a per-anatomy default when a package declares it a contact clip (capability `contact.default_requirement`,
docs/skill-core-api.md): every participant with a part needs the part free, every participant without a part but
with a channel the channel — a little strict for a third person who only watches or uses hands or mouth in a group;
an authored relation is exact. Non-contact clips (a hug, a dance) are never gated. Applicability follows the rig
rules with the slot's mesh-part switch read as "on" (the requirement follows the anatomy, not the built mesh).
`contact_free` is not part of the extension fingerprint: no rebuild. The core never names a slot.

`hide_under: [<clothing slot>, ...]` (list, default = the slot's `covered_by`; a subset of it, also on a
`channel` region) splits the covering slots in two. ONE rule decides every model consumer
(`extension_rig.cover_state`): a group no worn piece touches (on, `covers` or `partially_covers` a slot of
`covered_by`) is **exposed**; a piece that SITS ON a `hide_under` slot (its `slots`; and does not set
`outfit_piece.exposed_detail: true`) makes it **hidden**. A piece that only `covers` a `hide_under` slot lies over
it from outside — trousers declaring `covers: [underwear_bottom]` so that images do not show the underwear — and
leaves it **covered**, like any other cover: a piece on a `covered_by` slot outside `hide_under`, or a partial
cover of any. Without the key every `covered_by` slot hides and a `covers` counts as before. A group with a
`drape_collider` is also **hidden** under a piece that fully covers (on or `covers`) a `covered_by` slot in a mesh
mode other than `template` or `in_body` (`garment_set.BODY_COLLIDER_MODES`): an own mesh, a shell or an accessory
is built without the group as a collider, so the group would push through it. Hidden removes the detail as before (an
`exposed_only` group: the covered variant; a channel: none). Covered keeps it: the `exposed_only` group stays on
the outfit model, the channel exists, and with a `drape_collider` the part shapes the cloth over it. A piece worn
open covers nothing. A free-text wardrobe is covered while dressed, never hidden. In every case the attached
part (`mesh_part`) of a covered OR hidden slot stays out of the assembly (stage 1). Without the key nothing
changes against the rule before it, except that a partial cover counts as covered, never hidden. The 2D paths
(image prompts, `body_slots.is_slot_exposed`, the mesh variant) are unchanged. Neither part of a fingerprint nor
of `channels_sig`: a changed exposure re-filters a stored channel record on its next refresh.

`drape_collider: {inflate: 0..0.01, radius: 0.002..0.02, flatten: 0.1..1}` (optional; `inflate` required, metres)
makes a COVERED group a collider of the template drape of every piece that touches its `covered_by`: its attached part
(the `Part` node of the base model the drape runs on, `radius` absent) or, for a group without a part node, a
sphere of `radius` around the last bone of each chain, each grown by `inflate`. `flatten` (default 1 = as it is) presses
the part flat against the body under the cloth (`app/blender/scripts/_part_press.py`): every vertex keeps that share of
its forward reach in front of the part's rearmost depth and lies no lower than its attach patch (the vertices within
1 cm of that depth) — the cloth shows a slight bulge instead of the part's shape, and nothing hangs into the fork of
a pair of trousers. The outfit model never shows the part itself (stage 1 below). Such a piece's drape key gains a
`body:` token, so only those drapes rebuild (CPU). While covered, the group rests in its bind pose (no swing, sag
or rest angle) — the drape laid the cloth over exactly that shape.

`poses.<id>.requires: exposed` (optional; the only value) holds that pose while the group is covered or hidden:
`motion_payload` skips it and reports it in `held` (`{group: {pose, state, by: [item ids]}}`), and the 3D tab's
state preview names the pose and the covering pieces. Not part of the motion `rev` unless a pose is held.

`clothing_lift_default: {<clothing slot>: 0..1}` (mapping, default empty; keys
must be in the body slot's `covered_by`) declares which clothing slots LIFT a
rig group and by how much when a worn piece sets no `outfit_piece.lift` of its
own. Only the slots named here lift the group; a slot mapped to 0 offers the
piece-level value without a default. Payload only — no mesh, fingerprint or
model rebuild (see "Extension motion layers" below). The item editor's "Body
shape under this piece" section shows the Lift slider only for pieces touching
such a slot, with the slot default as placeholder (`GET
/inventory/body-under-piece` → `lift_defaults`), and Motion damping only for
pieces touching a slot that covers a moving group (`motion_damping_slots`).

max_deg is the whole-chain dynamic swing budget in degrees, applied independently to each root chain of an appendage. For links ordered root to tip, let span_j be the immutable bind length (joint to joint; twice the centroid lever for the final link) and R_j the sum of spans from link j to the tip. Each link receives share_j = R_j^2*span_j / sum_k(R_k^2*span_k) and a dynamic limit of max_deg*share_j. Equal spans yield 9:4:1 /14 for three links and 25:16:9:4:1 /55 for five. Shares come from bind geometry, never per frame, and govern soft swing saturation, the extreme-anchor guard and dynamic translation clamping. A one-link chain has share 1. Static sag_max_deg and spill_max_deg are unchanged.

The same budget bounds the contact with the body's collision capsules: a driven link whose tip enters a capsule
(arms, legs, head — never the capsules of the bones the chain hangs from) turns about its joint by at most
max(max_deg, sag_max_deg) × its share to bring the tip out (`docs/schnittstellen-3d.md` "Collision capsules",
Extension-bone contact). A group with `max_deg` and `sag_max_deg` both 0 (a rigid tip) does not collide; it rides
its parent.

`flatten`, `stretch`, `spill` and `translate` are finite in [0,1], default 0.
`flatten_floor` is finite in [0,1]; omission inherits effective `squash_min`
server-side, before attribute multipliers (an absolute character floor overrides them).
For unit world gravity `g_hat`, current rest lever `u` and immutable bind lever
`u_bind` under upright gravity, define
`f_in=clamp(-g_hat.dot(u)-max(0,-g_hat.dot(u_bind)),0,1)` and
`f_out=clamp(g_hat.dot(u)-max(0,g_hat.dot(u_bind)),0,1)`.
Upright in the bind posture gives exactly zero for either target, including
an upward 15-degree bind lever. Static length is the direct target
`s=1-flatten*(1-flatten_floor)*f_in+stretch*(squash_max-1)*f_out`,
independent of gravity, character gravity scale and frequency (including zero).
Outward stretch narrows both perpendicular axes by `1/sqrt(s)`; stretch=1,
squash_max=1.45 and f_out=1 give length 1.45 and transverse .8304547985.
Flatten=1, floor=.15 and f_in=1 give length .15 even with squash_min=.6.
Zero floor uses a positive numerical epsilon to keep transforms finite. Paired spill is the direct
outward rotation `spill*spill_max_deg*f_in` degrees along the projected lateral
`L`; single chains have no spill. For paired groups, define `L_bind` once
from this chain-root head minus the mean of the group's chain-root heads
in the bind pose: remove its bind-pose body-up component and normalize.
At runtime rotate `L_bind` with the anchor rotation, then project it
perpendicular to the current lever `u` and normalize (Gram-Schmidt).
Use this outward `L` for the spill rotation. Paired FLATTENING does not act
along the oblique lever: it presses along the BODY FRONT (bind-pose body front,
rotated with the anchor; where gravity presses when lying) and widens along the
body lateral axis, both expressed in the frame the bone scale acts in. The frame
(front, L ⟂ front, front × L) is orthonormal, so the scale has no shear; the
third axis keeps factor 1. Width = min(1.6, 1 + spread·(1/s − 1)). (An outward-
pointing lever would otherwise tilt the width axis into the height: measured on
a real rig the lying height grew with a lower floor.) Single chains keep the
symmetric lever-frame compensation. Degenerate L uses the symmetric fallback.
Remaining inward axial force is removed.
Non-axial static sag still uses `gravity*(m*g-R_anchor*R_rest*g_rest)/omega²`
and the static angle limit; upright m=1 has no additional sag, m=2 sags and
m=.5 lifts. The force-based static angle is capped by `sag_max_deg`; for chains it bounds the whole chain's static droop; the subsequent spill target uses its independent limit.
`spread` is finite in [0,1], default 0.5. For shortening (`s<1`), paired
transverse compensation along L is `c=min(spread_cap,1+spread*(1/s-1))`;
the third axis stays 1. Single chains use symmetric transverse compensation
`c=min(spread_cap,1+spread*(1/sqrt(s)-1))`. The documented constant
`spread_cap=1.6` bounds mesh widening, deliberately relaxing volume conservation.
At spread=.5, s=.15 gives c=1.6 and s=.8 gives paired c=1.125.
The scale is diagonal in the orthonormal bone frame `(u,L,u cross L)`;
L is projected perpendicular to u and normalized, so it introduces no shear.

`translate` applies that fraction of the perpendicular static and dynamic
rendered displacement to the bone head; the remainder supplies rotation.
Both components are projected perpendicular to the original rest lever, so
uncapped translate=1 leaves its direction unchanged even with combined sag
and bounce. Longitudinal behaviour means the rendered length scalar is preserved.
Dynamic axis gains, soft angle limits and gain are applied before this split.
Each translated component is capped before multiplying by `translate`:
static <= rest lever length * sin(sag_max_deg), dynamic <= static lever length
* sin(max_deg*share_j), with angles converted from degrees to radians for sine.
The dynamic cap uses each link's immutable share of the whole-chain budget.
Longitudinal displacement and
length scaling are unchanged by the split. Weighted borders blend into the
anchor. Supported layers are package defaults/attribute profiles, world overrides
and absolute character overrides; a declared state pose has no translate multiplier.
The mesh fingerprint excludes all physics fields. Preview category is `tilt`
for flatten/stretch/spread/flatten_floor/spill/translate: Tilt exposes posture targets and static translation;
play a clip for translate's bounce. Flatten/spill hints explicitly state that
these targets are independent of gravity and frequency.

`attribute_profiles` is optional: `{attribute_key: {value: {field: multiplier}}}`.
Attribute keys must be declared on the same slot; values are string keys matched
exactly against that character's stored slot value. Missing/unknown values are
ignored. Allowed multiplier fields: `freq_hz`, `zeta`, `gravity`, `gain`,
`max_deg`, `sag_max_deg`, `spill_max_deg`, `head_sag`, `flatten`, `stretch`, `spread`, `flatten_floor`, `spill`, `translate`. Multipliers must be finite and
nonnegative (`freq_hz` strictly positive); they may exceed 1. After multiplication,
unit-interval fields saturate at 1 and angle limits at 180. Multiple matching
attribute profiles multiply in declaration order. Profiles never enter mesh identity.

Every physics field is optional with the defaults shown above. All numbers
must be finite: `freq_hz > 0`; `zeta >= 0`, `gravity >= 0`; `gain`, `flatten`, `stretch`, `spread`, `flatten_floor`, `spill`, `translate` and `head_sag` in `[0,1]`;
`max_deg`, `sag_max_deg`, `spill_max_deg`, `rest_max_deg` and `straighten_deg` in `[0,180]`;
`freetext_clothing_gain` in `[0,1]`; `squash` is exactly two positive
numbers satisfying `min <= 1 <= max`. `params` must be a mapping. A malformed
rig is dropped with a warning, and its slot remains available. Duplicate
normalized extension names or group IDs cause a load error naming all owners.
Conflicts are detected over the complete declaration set before registration;
**every involved rig is dropped**, independent of package order, while slots
and packages remain available. Direct registry registration rejects conflicting packages
with `ValueError` before mutating the registry.

Removing the package removes its groups
and restores strict base-joint validation without any operation-specific
core change. Mesh overrides live in `profile.model3d_opts.extension_rig`:
`{<group_id>: {enabled: bool, flip: bool}}`. Missing flags mean `enabled=true`,
`flip=false`; flip swaps attachment and tip for an appendage chain. Overrides
change the mesh fingerprint. World settings, equipment damping and runtime
state compose independently through `motion` (see below).

#### Required mesh-operation parameters

All operations take all operation settings from `rigs[].params`. Core supplies
no anchors, shape thresholds, offsets, split positions or test poses. Every
parameter listed below is required; missing parameters produce step status
`failed` with a `missing required params` reason and no mesh output. The slot
loader validates the declaration shape; operation validation happens at execution.
The values below are neutral fixture examples, not defaults. Distances are meters, fractions dimensionless and
pose rotations degrees. Unknown keys, non-finite numbers, malformed vectors,
invalid ranges and incompatible chain shapes fail the whole request before
publication. Parent joints always come from `chains`, never a geometry heuristic.

Both operations additionally require declaration-driven reference checks:
`up_from_bone`, `up_to_bone`, `lateral_positive_bone`,
`lateral_negative_bone`, `front_from_bone`, `front_to_bone` (base joint names),
`up_distance_min`, `up_distance_max` (positive-Z separation bounds), and
`front_distance_min` (minimum negative-Y separation). No concrete reference
joint or size ratio is selected by core. Armature identity and metre scene
units use only generic numerical tolerances. The executable neutral declarations
in `scripts/smoke_extension_rig_p1.py` supply every parameter.

A first link may name an exact link bone of another rig on the same slot.
Later links must name a base joint or an earlier link in their own chain.
The loader derives `depends_on`; packages do not declare it. Missing parents,
cycles, and dependencies lost in conflict resolution drop the dependent rig.
Applicable groups are ordered by dependency depth, then id. A dependent group
is applicable only with its source, and enabled only when both overrides enable it.
Slot attributes and clothing coverage apply to every rig on that slot.
The retired singular manifest key is an error and loads no rigs for that slot.

Declared `length` defaults to 1 and accepts [0.5,3]. World and character overrides
replace it; the `length` of the active states' named poses multiplies it. The effective result is
clamped to [0.25,4]. Girth starts at 1 before state factors. These are motion-only
values; fingerprint version 14 identified the pair tip contract, version 16
the geometry-mode crest search and midline cap of `pair_protrusion`.

`pair_protrusion` requires two one-link chains: first `+X`, second `-X`.
Each built bone carries the glTF node extras `anchor_blend` — the bones its tissue
followed before, by share of the weight it took over (e.g. `{Spine1: .53, Spine2: .45,
LeftShoulder: .02}`; shares under 2 % dropped). The shared solver in `@anima/scene-render`
anchors the bone's rest frame at that blend instead of its one parent (head moved as
linear skinning moved it, rotation the normalised share-weighted sum), so clips that
bend the upper chest against the lower one do not drag the tissue along with Spine2
alone; at bind the blend is the parent's frame. No extras = the parent alone.
Sides are measured from the body midline, the mean x of `lateral_positive_bone`
and `lateral_negative_bone`; `lateral_min`/`lateral_max` bound the candidate
cells and `side_margin` keeps every sample and weight on its own side.
The colour search starts from each side's smallest-Y vertex within the declared
height/lateral band. The tip comes from a colour marker when the texture shows one: a front
ray grid (`marker_grid_step`, disc `marker_search_radius`) samples the base
colour, converts it to CIE Lab and scores `(a-a_median) - marker_yellow_weight*(b-b_median)`;
cells above `marker_score_min` with lightness between `marker_dark_min*L_median`
and `L_median+marker_light_max` form 4-connected components. The largest one is
accepted when its area lies in `[marker_area_min, marker_area_max]` (m²) and its
RMS spread is at most `marker_spread_max`. Both sides must be accepted and
mirror each other within `marker_pair_dz`/`marker_pair_dx`; otherwise both use
geometry (`apex_source` in the metrics says which).
The attachment wall is measured from the tip in `boundary_directions` frontal
directions (a multiple of four; 0 = up): from `boundary_s_min` to `boundary_s_max`
in `boundary_step` steps, the boundary is the tangent point (largest
`(y - tip.y)/s`). Lateral directions mirror the medial ones. The pair uses
the smaller reach per direction and the deeper wall offset (occluders such as
hair lie in front of the surface), and a least-squares plane through the wall
points is each side's wall.

Geometry mode (no marker, e.g. under clothing) never uses single vertices: a
front ray grid at `marker_grid_step`, mirrored about the midline and extended by
3·`apex_context_radius` beyond the candidate cells, is blurred with Gaussians of
`apex_smooth_radius` (folds, seams, bows) and `apex_context_radius`
(surroundings). A cell's protrusion is how far the first stands in front of the
second, so torso tilt and rib cage curvature drop out. Both sides are scored
together (sum over mirrored cells); the tip is the mean of the 4-connected cells
within 2·`apex_plateau_depth` of the best sum. The wall is measured from there;
each side's tip then moves to the cell whose surface, blurred at
`apex_smooth_radius`, stands furthest in front of that wall along its full
normal, and follows that maximum while the blur shrinks by √2 per step down to
two grid steps (each step climbs to the nearest maximum, inside the crest cells
within `apex_plateau_depth` and within 2·`apex_smooth_radius`); the wall is then
measured once more. With an outline the tip is refined the same way, and the
outline sets only the wall's reach. The tangent search rarely finds a real boundary on fabric,
so the outline becomes round with the median reach. The bone
runs from `head_wall_depth` behind the wall (at the wall points' mean) to
the tip. Weights combine a radial term — with a measured outline (always without
a marker, with a marker when the locator finds one) the ellipse itself: full weight
inside it, `smooth` down to zero at `1+fade` half-axes from its centre; without one
the star-shaped tangent outline `R(angle)` around the tip, full inside `R`, zero at
`R*(1+fade)` — where `fade` runs from `fade_down` straight below to `fade_up`
straight above by the direction's height (short under the crease, long into the
upper chest); toward the midline full weight over the outline's whole height up
to a 1 cm strip at the sternum, where it fades to zero at `side_margin`, even when
fabric bridges the gap; never above the band top (`band_upper_bone` +
`band_upper_offset`), fading over `depth_ramp`; a depth ramp of `depth_ramp` that
starts `front_margin` behind the wall's sagittal plane, moved back by .7 x the
height above the tip, .35 x the distance outward of it and, inside the outline's
outer side, 1.5 x the depth below it (upper chest, outer side and underside lean
back); and
`1 - w/exclude_weight` for a vertex's current weight `w` on `exclude_bones` and
their descendants. Parameter changes alter the fingerprint and rebuild from the
clean prerig.

`pair_tip` requires two one-link chains, parented side by side to a
`pair_protrusion` group on the same slot. Its position is the source's apex: the
colour marker, or without one the geometry crest — a suggestion the metrics name
(`tip_source: colour | geometry`). Colour placement supplies `marker_area` in
square metres and one shared radius R = sqrt((left_area + right_area)/(2*pi));
geometry placement uses R = `tip_diameter`/2. A geometry source is pinned like a
colour one for the re-plan (its apex and round outline are kept, no new crest
search). A rounded stub is baked after source re-planning.

Per model the position can be moved (`model3d_opts.extension_rig_models[sig]
[group].tip`, part of the extension fingerprint; `app/core/extension_tip.py`,
Base body tab — Save stores it without building, the model's extension rig then
shows as due and Rebuild or the tab's Run all rebuilds it): per side an offset in mm, `up` (+Z) and `out` (away from the
midline), each within ±30. The tip walks that far along the surface in 0.5 mm
steps — each step in the direction up·e_up + out·e_out of the local tangent
frame (Z and ±X projected into the tangent plane), projected back onto the mesh —
and the stub's axis is the surface normal there. `mirror` gives both sides one
value pair. A colour disc (`disc`: on/off, `#rrggbb`, diameter 10–50 mm, soft
edge 0–10 mm) is painted into the base-colour texture around each tip: the
script returns the covered texels (UV rasterisation, distance from the tip axis,
1.5 texels of island gutter unless another triangle owns them) and the server
blends them into the staged copy. Every build starts from the clean source, so
the disc never compounds and "off" restores the texture byte for byte. An outfit
model on the base body inherits the base's `tip` override. The panel's Enabled box
is the model's own group switch (`[group].enabled`, the 3D tab's): off builds no
tip bone, stub or disc (texture = the clean source's); on again stores the
default as the key's absence, so the fingerprint is the one of before. An outfit
model on the base body inherits the base's `enabled: false` of a `pair_tip` group
(`extension_rig.inherited_extension_switches`): part of its effective overrides
and so of its fingerprint — an existing outfit turns stale, one built later has
no tip — and its own switch cannot turn it back on (the 3D tab shows it locked,
"Switched off on the base body"). The Base body tab shows one box per tip group with everything of
it (Ruling A53): its light with the reason and "Built <time>", the Enabled box, the position sliders, markers,
mirror, colour disc, the group's declared motion `controls` (length and diameter factors — saved character-wide,
they act at once), Save / Discard changes / Reset to default and its own "Rebuild (local, no hub job)"; the
"Extension bones" box beside it lists only the groups without a tip panel (`box_groups` of the plain body's
`extension`, `extension_tip.group_tip_settings`).
The stub replaces whatever the mesher modelled for the part (Ruling A53): before
the fill, the source bump is levelled exactly as `when_off: neutralise` levels it
(above), around the source's apex — also when an offset moved the tip away from
it. The placed tip's own region is not levelled: no source bump sits there, and
a quadratic fitted around a tip moved onto the curve's flank flattens the curve.
The record (`tip_smoothing`) carries per side the bump's height above the fitted
surface before → after and the placed tip's distance from the source apex. On a
double-walled body (UniForge: an inner wall a few mm below the skin) the inner
wall neither defines the surface nor moves, and the fill levels only the tip
(8 mm, `applied locally`) — the wide fill could push the skin through the inner
wall. Single-walled bodies keep the wide fill unchanged.

| Required parameter | Example | Constraint / meaning |
|---|---|---|
| `subdivide_radii` | `[2.4, 1.8, 1.0]` | 1–4 positive non-increasing radii × R, one flat subdivision each |
| `normal_radius` | `2.0` | Positive face-centre radius × R for area-weighted normal |
| `fill_radius` | `1.7` | Positive replacement radius × R |
| `fill_ring` | `0.7` | Positive fit ring width × R |
| `fill_blend` | `0.3` | Positive inner edge blend width × R, less than fill_radius |
| `fill_depth` | `0.03` | Nonnegative depth in metres, ignores points behind the tip |
| `fill_tolerance` | `0.012` | Positive distance to fitted surface in metres |
| `fill_rms_max` | `0.0015` | Positive maximum fit residual in metres |
| `tip_diameter` | `0.009` | Positive stub diameter, metres; rc = diameter/2 |
| `tip_length` | `0.005` | Positive axial length including cap, metres |
| `tip_round` | `0.6` | Cap height / rc in (0,1]; 1 is a hemisphere |
| `tip_wall` | `0.0015` | Positive radial side-wall ramp width, metres |
| `tip_band` | `0.009` | Positive radial weight band beyond wall, metres |
| `tip_subdivide` | `0.009` | Nonnegative radius of one extra subdivision after fill; 0 disables it |
| `weight_depth` | `0.015` | Nonnegative depth cutoff behind filled tip, metres |
| `weight_min` | `0.003` | Weight threshold in [0,1) |
| `test_rotation_deg` | `[0,0,0]` | Three finite degrees |
| `test_scale` | `[1.4,1.6,1.4]` | Three positive factors; local Y is the axis |

The same required up, lateral and front reference parameters apply as above.
Every subdivision selects edges by world midpoint distance to either tip,
interpolates UVs and deform weights (new sums must be within 1e-4 of one), and
triangulates faces with more than four corners. Coincident seam copies remain aligned.
An area-weighted normal points toward front (-Y); its orthogonal plane gives u,w,h.
Unique ring positions fit h=c0+c1*u+c2*w+c3*u²+c4*u*w+c5*w² by least squares.
Fewer than 12 points or excessive RMS refuses fill while retaining the bone.
Accepted inner points blend to the quadric with smoothstep, subject to depth
and tolerance gates. Filled tip is t+n*c0, axis normalizes n-c1*a-c2*b;
without fill these remain t,n. After fill, one extra subdivision selects world
edge midpoints within `tip_subdivide` of either filled tip, with the same
interpolation, triangulation and deform-sum checks. No stub is baked yet: source
re-planning must ray-cast the filled surface with pinned markers.

After source re-planning, let cap=min(tip_round*rc,tip_length) and
lw=tip_length-cap. The baked axial height at perpendicular distance r is
H(r)=lw+cap*sqrt(1-(r/rc)²) for r<=rc,
H(r)=lw*smooth((rc+tip_wall-r)/tip_wall) through the wall, and 0 beyond.
Every skinned vertex no further than `weight_depth` behind the base plane moves
by axis*H(r). The positional rule preserves coincident copies and updates the
working coordinates before all later metrics and unification. The bone head is
the filled tip t' on the base plane; its tail is t'+axis*tip_length.

Weight w=1 through rc+tip_wall, then
w=smooth((rc+tip_wall+tip_band-r)/tip_band), zero beyond the band, subject to
the same depth gate. The tip takes T=w*S from the source; the source retains
S*(1-w), preserving the extension total before top-four export. Empty tip weights
soft-skip both tip bones and report that mesh edits remain.

Bone creation and runtime particles follow dependency order. Metrics include
head, tail, axis, tip, radius, fill outcome/RMS/moved/tolerance counts, density
within 5 mm and vertices before/after. `stub_height` is the maximum baked axial
offset from the base plane; `lift` measures test-pose displacement at the vertex
nearest the stub top. `diameter` is twice the mean posed radial distance of the
wall-top ring (|r-rc|<tip_wall/2 and H>lw/2).
`girth_fold_free_max` reports 1+1/max(0,-min(w+r*w')), or null for infinity.
The band uses the analytic smoothstep derivative sampled densely: with
x=(r-rc-tip_wall)/tip_band, w=1-3x²+2x³ and w'=-6x(1-x)/tip_band.
The example dimensions give 68/41, about 1.65854; above this factor the radial
mapping can fold. These metrics describe the test pose, including actual skin weights.
Absent groups in metrics-only inspection report `not_found`. GLB validation accepts
each group complete or absent, and checks non-base parents by exact name.

`pair_protrusion` declaration example values:

| Parameter | Example declaration value |
|---|---|
| `band_lower_bone` | `"Spine1"` |
| `band_upper_bone` | `"LeftArm"` |
| `band_lower_offset` | `0.02` |
| `band_upper_offset` | `-0.04` |
| `lateral_min` | `0.03` |
| `lateral_max` | `0.17` |
| `marker_search_radius` | `0.07` |
| `marker_grid_step` | `0.0025` |
| `marker_score_min` | `6` |
| `marker_yellow_weight` | `0.5` |
| `marker_dark_min` | `0.55` |
| `marker_light_max` | `3` |
| `marker_area_min` | `0.0001` |
| `marker_area_max` | `0.003` |
| `marker_spread_max` | `0.02` |
| `marker_pair_dz` | `0.02` |
| `marker_pair_dx` | `0.03` |
| `apex_smooth_radius` | `0.015` |
| `apex_plateau_depth` | `0.003` |
| `apex_context_radius` | `0.05` |
| `boundary_directions` | `8` |
| `boundary_s_min` | `0.03` |
| `boundary_s_max` | `0.13` |
| `boundary_step` | `0.0025` |
| `exclude_bones` | `[]` |
| `exclude_weight` | `0.3` |
| `head_wall_depth` | `0.04` |
| `fade_down` | `0.15` |
| `fade_up` | `1.1` |
| `side_margin` | `0.005` |
| `front_margin` | `0.03` |
| `depth_ramp` | `0.04` |
| `weight_min` | `0.003` |
| `test_rotation_deg` | `[-15, 0, 0]` |
| `test_scale` | `[1, 1.12, 1]` |

`appendage_chain` requires one chain with N links. Per-slice lateral front
references lie beside the part, within the anchor-relative search window.
Candidate vertices protrude beyond that reference; covariance power iteration
finds the principal axis. The end nearest `anchor_bone.head + anchor_offset`
is the attachment; the character's `flip` flag swaps it with the tip.
Connectivity runs over position-welded vertices after the `cut` slab, bounded
by an axial window (`window_length_factor * length + window_margin` each side
of the midpoint) and `segment_radius_factor * measured_half_width`. The measured
half-width is half the lateral extent (max X minus min X), using the
axis candidate set. Pass 0 uses these candidate bounds. Each of up to `segment_passes` refinement
passes fits a principal axis through the bounded component centroid (one sample
per welded position), keeping its attachment-to-tip orientation and attachment
station. The initial axial length is held fixed so the cut does not drift as the
component excludes the attachment slab. The new radius is the linearly interpolated
`segment_radius_percentile` of radial distances to this axis, multiplied by
`segment_radius_margin`. Bounded welding and flood are repeated with the new axis
and radius. A symmetric vertex-set difference below 1% of the previous original
vertex count stops iteration. Radius growth above `segment_radius_growth_max`
times the preceding radius, or a component exceeding `leak_t_limit`, retains the
previous set, axis and radius and reports the reason. A refined component below
`segment_min_vertices` also retains the previous pass. After refinement, the
attachment grows backward through edge-connected, position-welded surface slices
of thickness `base_slice_size` metres. The acceptance tube uses the median of
the original protrusion candidate slices' centred radial p95 values, multiplied by
`base_radius_margin`; it never uses `segment_radius` or inflates as growth proceeds.
Each accepted slice's centroid supplies the next slice's centre. Its radial p95
and connected position count are compared to `base_growth_max` times the running
median of the latest `base_history_slices` measured part and accepted growth slices.
The first rejected slice is excluded, and growth also stops at
`base_extension_max` of the original detected length. The positive attachment
ring is recovered with the same connected tube before crossing t=0. This allows an attachment
behind the lateral front reference without admitting neighbouring side surfaces
outside the tube. Original source-joint weights do not veto an in-tube vertex:
the part itself may originally be weighted entirely to those joints.
Position welding additionally requires world-space normal dot product at least
`weld_normal_min`. Facing contact surfaces therefore remain separate even within
`weld_distance`; positional deduplication for geometry statistics does not join
their connectivity. Coincident seam copies within the `1e-6` metre float tolerance
also weld when their normals are perpendicular or aligned and a coincident
boundary edge supplies seam evidence; an isolated contact point does not.
Opposing normals
remain excluded. This retains sharp end caps. The bounded component with most original candidate support
is selected; nearest-tip distance breaks ties. This avoids selecting an isolated
sharp end face after the normal guard separates its UV copies.
For either non-leak path, only the first link head moves to the pivot.
Base point A is the measured `attachment_station` with successful backward
growth, or the existing `root_station`, including `attachment_inset`, without
growth. Intersect every mesh face with the sagittal plane x=A.x to obtain
(y,z) segments and their normalized outward face-normal projections; skip
degenerate projections. F is the front-most (minimum y) segment point within
A.z+0.02 <= z <= A.z+0.05, including intersections with these bounds.
To find K, build a BVH over the mesh and start at the unmoved `joints[1]`,
with x set to A.x. Cast +Y and require an exit E whose outward face normal
has positive dot with +Y. If the first hit is an entry (negative dot), walk
through subsequent hits to an exit. From E plus a `1e-6` metre +Y offset,
reject any next +Y surface within the remaining distance to 2 mm. An outward
exit followed by no intervening surface keeps the entire interval to
Q=E+(0,0.002,0) in air, including thin surfaces that a Q-only test could miss.
Cast +Z from Q to the first ceiling hit H. Map the BVH's input face index to
that face's section segment and insert H into that segment. Connect section
endpoints that share a mesh edge or coincide within `1e-6` metres; climb only
this connected contour. Before declaring a local maximum K, traverse connected
equal-height neighbours (`|dz| <= 1e-7`) with a visited set, then climb to the
highest rising neighbour. Self-neighbours and plateau cycles are harmless.
If an exit, clear interval or ceiling is unavailable, retry each subsequent
internal joint. Record each attempt's joint index, entry walk and failure
reason, plus `entry_walked` for the selected joint. If all attempts fail,
use s=`root_depth` and preserve the final reason in `gap_reason` and the pivot
reason (`gap ceiling not found` for a missing ceiling).
The line through F and K defines the chord; the side containing the
projection of the declared `anchor_bone` head is inward, with positive signed
distance d. Front is -Y and up is +Z. Along u=normalize((0,1,1)), choose the
smallest s >= `root_depth` for which d(A+s*u) >= `root_wall_margin`, solving
the linear distance in closed form. Cap s at the distance from A to the anchor
target (anchor head plus `anchor_offset`) and record whether it was capped.
If F or K is missing, or the direction is parallel to the chord
(absolute distance derivative < 1e-9), use s=`root_depth` and record the reason.
The anchor-distance cap applies after every solve or fallback branch, including
the fallback depth; it preserves the reason and sets `capped` when needed.
Set `joints[0]` to A+s*u. The leak path retains its existing placement.
Internal joints, tip, axis length, membership and growth use the original
unmoved polyline. `weight_joints` also keeps that polyline for both paths,
including the original `root_station` without growth; weights and contact
followers therefore do not change when the pivot moves. The grown weight
ramp stays anchored on its measured stop plane. Internal
joints sample welded part vertices in slabs of total
width `centerline_slab * length` around each declared axial fraction, where this
length is the attachment-to-far-slice extent projected onto the refined axis
for successful growth, or the existing root-to-far-slice extent otherwise. Their
cross-section centroids retain the axial station, and the tip is the far-slice centre. Bones follow this
polyline. Each vertex uses its nearest polyline segment to interpolate axial
`chain_split` coordinates. Linear blends span `split ± link_blend`; outside
these zones a vertex belongs to one link. The attachment `weight_ramp` acts only
over `0 <= t < weight_ramp` of the centreline, on link 1 only, shortened to at
most `attachment_ring_max` metres. With successful growth its distance is the
axial projection from the measured stop plane; otherwise it uses physical
polyline distance from the unmoved root. Metric `attachment` records the
measured stop station (the contact-follow distance reference; without growth the
fitted base), `root_offset` records `joints[0]-A` in metres, where A is the unmoved root. Per-group `pivot` records F, K,
`gap_exit` E, `gap_ceiling` H, the successful `joint_index`, solved
`depth`, signed `margin` at the moved head, `capped` and the fallback `reason`
(empty on a normal solve; missing chord distance is null).
`weight_ramp + link_blend` must
be strictly less than the first split (or 1 for a single link), and internal
blend zones must not overlap. Each link must have core vertices (weight > 0.9);
metrics report `core_verts_per_link` and `bind_bend_deg` at every internal joint.
An attachment ring obeys the same bounds, with a `1e-6` tolerance in normalized
axial distance at the attachment plane for float roundtrips. After placement,
the measured tube radius bounds distance to the measured slice-centroid polyline
over the full part, rather than to the coarser bone polyline. The full connected
surface inside this tube is recovered, including the contact side omitted by
protrusion candidates. Original-axis bounds preserve the attachment stop, and
negative slices additionally retain their tracked centroid radius bounds.
The centroid line extends to both declared axial endpoints, so end rings do not
lose radial clearance through clamped endpoint distance.
Only the connected component supported by the detected tip remains. All retained surface
vertices outside the physical attachment ring initially have total chain weight 1;
the optional inside contact ramp below can attenuate the seam.
`link_blend` divides that total between neighbouring links without reducing it.
`contact_ramp` remains required and validated but no longer attenuates a retained
tube surface. Connectivity and hard tube membership separate adjacent surfaces;
no radial fade is applied inside the tube. All captured vertices remain part of
the transfer region even at zero extension
weight. Only a bounded component smaller than `segment_min_vertices` or beyond
`leak_t_limit` uses front-only fallback; metrics retain `leak` and `leak_reason`.
Declared `reweight_from` base joints (`[]` to disable transfer) move their entire
weight to the chain's declared parent on every captured vertex, including fallback.
Outside the captured part, optional contact following spreads the motion across
adjacent body surfaces without changing mesh topology. A contact face shares a retained
tube vertex (total chain weight >= 0.9) outside `attachment_ring_max` with a
non-tube vertex. Its eligible non-tube vertices form the d=0 boundary.
An eligible non-tube copy coincident with an outside full tube vertex also
seeds at d=0, even when no face spans the copies. This uses a fixed 0.00001 m
position tolerance, independent of pack parameters and segmentation normals.
A multi-source shortest edge-path search extends up to `contact_follow_distance`
metres; propagation uses source edges, without face diagonals. The chain weight is
`contact_follow_weight * smoothstep(1 - d / contact_follow_distance)`; zero
weight disables following. Link shares come from the nearest full-weight tube
vertex, so internal link blends remain aligned. Ring-zone points and points
above the original-axis growth stop are hard exclusions and cannot bridge paths.
All followers also require nearest-tube-vertex distance <= the declared distance.
Points with original weight > 0.5 on `reweight_from` qualify only within this
contact edge-path zone; distant source-joint surfaces keep chain weight zero.
Original bones are preserved in descending weight order in the remaining slots
of the four-influence budget, normalized to the exact remainder `1 - w`.
Overlapping groups preserve their combined extension total; the largest
extension shares occupy at most three slots when an original remainder exists,
or four when the combined extension weight is one. Retained extension shares
are proportionally normalized to that total.
Follow vertices never undergo the captured-part source-to-parent transfer.
`contact_inside_distance` is required, nonnegative and measured in metres. Zero
disables the inside ramp and preserves the existing weights exactly. After
following is calculated, contact-face tube vertices with total weight >= 0.9
and attachment distance greater than `attachment_ring_max` seed a shortest
edge-path ramp into the full tube. Coincident copies within `weld_distance`
share distance and boundary value, so UV seams do not interrupt propagation.
Seeds stay outside the attachment ring. Propagation includes all full tube
vertices (total >= 0.9), including those inside the ring distance; partial ring
vertices (total < 0.9) are never scaled. Each seed takes the maximum follower
value of its contact faces' outside vertices; a seam
with only ineligible outside vertices takes zero. Nearest-seed distance `d`
and boundary value `b` give the multiplier
`b + (1 - b) * smoothstep(d / contact_inside_distance)` up to the declared
distance. Equal shortest paths prefer the lowest seed index. Per-link shares,
followers, captured membership, placement, pivot and attachment stay unchanged.
The remainder follows the existing original-group normalization and
source-to-parent transfer. Ramped vertices use the same four-influence packing
as followers, preserving the chain total and link shares while fitting the
original remainder into the available slots. A link without a core vertex
fails normally; the declared distance is never shortened automatically. With no
contact faces the inside ramp leaves the tube plan untouched; the final copy
unification rule below still applies. `contact_inside_ramped` counts original tube
vertices whose weights were scaled, including coincident copies;
`contact_inside_weight_min` reports their minimum exported total chain weight
(or 1 when none were scaled). `contact_faces_outside_ring`,
`contact_tissue_vertices_weighted`, `contact_follow_weight_max` and
`contact_follow_weight_mean` report the boundary and actual exported weights.
After source-to-parent transfer, follower handling and the final four-influence
pass, coincident copies always share exported weights. Otherwise a weight split
across a crease tears the mesh open under motion. Within the same fixed
0.00001 m tolerance, connected groups with differing exported weight dictionaries
receive their average, reduced to the four largest weights (ties prefer the
lower exported joint index), then normalized and written to every copy.
Already-agreeing groups are untouched. This can turn an open seam into local
stretch under motion; counts and posed metrics use the unified exported values.
This final rule also applies when contact following or the inside ramp is disabled.
Final averaging can restore body/source weights from a non-tube copy onto its
captured tube copy, or make that tube copy partial outside the attachment ring.
The source-transfer and full-tube rules above hold before this final averaging;
final defect counters can therefore be nonzero on deliberately unified copies.
Each `appendage_chain` reports `coincident_groups_unified`: the global number
of positional groups changed in this export, repeated for each chain group.
Groups with zero chain weight also count; it is not a per-link or per-copy count.
The opt-in real smoke compares max and p99 stretch over the same complete
contact neighbourhood at 70 degrees, checks topology and tube weights, and
reports `far_chain_weight_max` (must be zero) and `above_stop_weighted`.
Metrics `base_extension_t` (negative original-axis fraction), `base_stop_reason`,
`stem_vertices_captured` (original vertices, including seams), and
`base_slice_table` describe growth. Each row reports `t`, welded `count`,
`p95_radius` in metres, `tube_radius`, `tube_centre`, `accepted`, and, for an
accepted slice, `accepted_count` and its tracked `centre`. A rejected row is
included for diagnosis. `captured_outside_base_tube` must be zero;
`captured_beyond_radius` diagnoses the original straight segmentation beyond
`cut`; a curved measured tube can leave that cylinder. The actual tube bound
is checked by `captured_beyond_tube_radius`, which must be zero.
`partial_weight_vertices` counts tube chain weights in (0.1,0.9), while
`partial_outside_attachment_ring` also counts tube vertices only and is expected
to be zero before final coincident-copy unification.
Intentionally inside-ramped vertices are excluded from this defect counter
and from `uncaptured_in_part`; `partial_weight_vertices` still includes them.
`tube_radius` and
`captured_tube_distance_max` report metres of nearest-centroid-polyline distance;
`tube_centerline` records those measured slice centres in world-space metres.
`captured_beyond_tube_radius` must be zero. `weighted_outside_part` (excluding
declared contact followers) is expected to be zero before final copy unification.
`uncaptured_in_part` checks retained connected surface vertices outside the
attachment ring; a point merely inside the old straight cylinder is not assumed
to belong to the part.
Fingerprint version 12 rebuilds from prerig for coincident contact seeds and
shared exported copy weights. `link_blend` replaces the old
2-link `blend_start`/`blend_width` parameters; remove those from declarations.
The existing required declaration
fields `leak_radius_limit` and `reweight_factor` remain validated but no longer
control radius rejection or transfer: bounded segmentation and entire source-weight
transfer supersede those rules. All segmentation and refinement parameters are required. `chain_split` contains N-1 increasing
fractions. `chain_split` is required even for a single link (`[]`). Test pose measurements are reset before export.

`appendage_chain` declaration example values:

| Parameter | Example declaration value |
|---|---|
| `anchor_bone` | `"Hips"` |
| `anchor_offset` | `[0, 0, -0.09]` |
| `search_z_min` | `-0.26` |
| `search_z_max` | `0.06` |
| `reference_lateral_min` | `0.09` |
| `reference_lateral_max` | `0.13` |
| `slice_size` | `0.01` |
| `candidate_lateral_max` | `0.1` |
| `part_half_width` | `0.06` |
| `protrusion_threshold` | `0.035` |
| `axis_initial` | `[0, -0.5, -1]` |
| `axis_iterations` | `50` |
| `root_depth` | `0.03` |
| `root_wall_margin` | `0.01` |
| `chain_split` | `[0.33, 0.66]` (three links) |
| `cut` | `0.15` |
| `weld_distance` | `0.0005` |
| `weld_normal_min` | `0.5` (normal dot product, in [-1,1]) |
| `window_length_factor` | `0.6` |
| `window_margin` | `0.08` |
| `leak_t_limit` | `1.6` |
| `leak_radius_limit` | `0.09` (superseded by bounded segmentation) |
| `segment_radius_factor` | `1.35` |
| `segment_radius_percentile` | `0.95` (strictly between 0 and 1) |
| `segment_radius_margin` | `1.2` (positive) |
| `segment_radius_growth_max` | `1.5` (positive, relative to preceding radius) |
| `segment_passes` | `3` (positive integer; refinement passes after pass 0) |
| `segment_min_vertices` | `3` (positive integer, welded vertices) |
| `base_slice_size` | `0.01` (positive, metres) |
| `base_radius_margin` | `1.8` (at least 1, relative to measured part cross-section) |
| `base_growth_max` | `1.8` (greater than 1, connected count or radial growth ratio) |
| `base_extension_max` | `0.35` (positive fraction of original detected length) |
| `base_history_slices` | `5` (positive integer, running median window) |
| `attachment_ring_max` | `0.01` (positive, metres; limits the attachment transition) |
| `contact_follow_distance` | `0.025` (positive, metres, shortest source edge path) |
| `contact_inside_distance` | `0.02` (nonnegative, metres, shortest tube edge path; `0` disables) |
| `contact_follow_weight` | `0.6` (in [0,1); `0` disables) |
| `contact_ramp` | `0.01` (validated, superseded by tube membership) |
| `ring_radius_percentile` | `0.9` |
| `ring_radius_scale` | `1.15` |
| `near_slice_margin` | `0.05` |
| `far_slice_fraction` | `0.85` |
| `attachment_inset` | `0.02` |
| `weight_ramp` | `0.25` |
| `fallback_half_width` | `0.075` |
| `fallback_z_margin` | `0.04` |
| `fallback_front_fraction` | `0.3` |
| `fallback_front_ramp` | `0.02` |
| `fallback_side_ramp` | `0.025` |
| `fallback_top_margin` | `0.02` |
| `fallback_top_ramp` | `0.03` |
| `centerline_slab` | `0.08` (total slab width as axial-length fraction) |
| `link_blend` | `0.06` (half-width in centreline fraction) |
| `reweight_factor` | `2.0` (superseded by full transfer) |
| `reweight_from` | `[]` |
| `weight_min` | `0.003` |
| `test_rotation_deg` | `[-35, 0, 0]` |
| `test_rotation_decay` | `0.4` |
| `test_scale` | `[1, 1, 1]` |

#### Optional `regions` declaration (channels)

A slot may list `regions:` next to its `rigs:`. The core knows one kind, `channel`. A channel is an inside capsule of
this body that another figure's accepted chain may enter during a running pair interaction, instead of being pushed
out of the body. The server resolves it per model into the collision record (collision version 7). The renderers
guide the entering chain through it. The contract, the payload and the guidance rule are in
`docs/schnittstellen-3d.md` "Channels (version 7)". The core never names a region, a slot, an op or an interaction
kind: it compares the declared strings.

```yaml
body_slots:
  - id: example_slot
    covered_by: [bottom]
    attributes:
      example_size: {type: select, options: [small, medium, large]}
    rigs:
      - id: example_part
        op: inset_part
        chains: []
        # params: … (all operation params, see "Procedural mesh parts")
    regions:
      - id: example_channel
        kind: channel
        bone: Hips                       # owning base joint
        offset: [0.0, -0.06, 0.05]       # opening centre: side, up, front (m) from the joint
        axis: [0.0, 1.0, 0.0]            # inward, same frame; normalised by the server
        from_rig: example_part           # optional: the rig's reported opening replaces offset/axis
        depth: 0.12
        radius: 0.02
        cone_deg: 30
        funnel: 0.05
        accepts: {ops: [appendage_chain, attached_part]}
        min_length: 1.0
        compress_min: 0.8
        exposed_only: true
        interaction_kinds: [example_kind]
        attribute_params:
          radius: {attribute: example_size, values: {small: 0.8, large: 1.2}}
          depth: {attribute: example_size, values: {small: 0.8, large: 1.2}}
        applies_to:
          example_profile_field: [enabled]
```

| Key | Validation, default and meaning |
|---|---|
| `id` | Required, a non-empty string, unique within the package. The payload id is `<package>:<id>`. |
| `kind` | Required: `channel`. |
| `bone` | Required: the owning joint, a base joint of `shared/models/rig/joints.json` (the `mixamorig:` prefix is accepted). The channel's endpoints are fixed to it. |
| `offset` | Required: three finite numbers. The opening centre in metres, relative to `bone`, in the body frame [side, up, front]. |
| `axis` | Required: three finite numbers, not all zero. The inward direction in the same frame. The server normalises it. |
| `depth`, `radius`, `funnel` | Required: finite numbers above 0, in metres. `funnel` is the length of the entry funnel in front of the opening. |
| `cone_deg` | Required: within (0, 60]. The funnel half-angle. |
| `accepts` | Required: exactly `{ops: [...]}`, a non-empty list of non-empty core op names whose chains may enter (e.g. `appendage_chain`, `attached_part`). Rig ids are not offered. |
| `min_length` | Default 1.0, within [0.25, 4]. The entering chain's effective state `length` must be at least this for the channel to engage. |
| `compress_min` | Default 1.0 (no compression), within (0, 1]. The least depth scale k. |
| `exposed_only` | Default `true`, a boolean. The channel exists only on a model whose worn pieces do not hide the slot (`hide_under`); a base model is uncovered. A piece with `outfit_piece.exposed_detail: true` shows it through, and the item editor offers that switch for the slot's `covered_by` slots. |
| `hide_under` | Optional: a subset of the slot's `covered_by` (default: all of it). Only a piece sitting on one of these removes an `exposed_only` channel; a piece that only `covers` it, or any other cover, leaves it (`extension_rig.cover_state`, see `rigs[].hide_under` above). Without the key a `covers` of any `covered_by` slot removes it, as before. |
| `contact_free` | Optional: a list of clothing slots this channel needs free when a contact clip targets it (`target: channel` on the receiving role). Same rule as `rigs[].contact_free` above: a worn piece on or covering such a slot blocks the clip unless it is worn open or `outfit_piece.open_below: true`. |
| `interaction_kinds` | Optional: a non-empty list of non-empty strings. When given, the channel engages only within a running pair interaction of one of these kinds. When absent, any running pair interaction counts. |
| `from_rig` | Optional: the id of a rig of the SAME slot (see below). |
| `templates` | As `rigs[].templates`: `*`, a list of template names, or `{feature: …}`. When absent, the slot decides. |
| `applies_to` | As `rigs[].applies_to`: profile fields or `attributes.<key>` mapped to non-empty scalar lists. `apply_to` is refused. |
| `attribute_params` | Optional: `{radius \| depth: {attribute: <declared slot attribute>, values: {<declared option>: <factor > 0>}}}`. It multiplies `radius` / `depth` by the factor of the character's stored value. A value without an entry, or no value, counts as × 1. |

**Body frame.** The frame is read from the model's bind joints:
- `up` = unit(Head − Hips);
- `side` = unit(LeftArm − RightArm, without its component along `up`);
- `front` = side × up, turned to agree with the feet (LeftFoot → LeftToeBase).

A region applies by the same rules as a rig of its slot: the package/template and slot filters, the region's
`applies_to`, and a `templates` selector that replaces those filters.
`app.core.extension_rig.region_declarations_for(character_name, profile=None)` lists the applicable regions of a
character. It gives `radius` / `depth` with the attribute factors applied and `accepts` as the plain op list. It
decides no exposure.

**`from_rig` and the `opening` metric.**
- The op that builds a region's geometry knows where its opening is. With `from_rig`, the opening that rig reports in
  its build metrics replaces `offset` / `axis`. The metric is `extension_rig.metrics[<rig id>].opening` =
  `{centre: [x, y, z], axis: [x, y, z]}`: the bind (glTF) space of the model, with a unit axis pointing inward.
- Today only `inset_part` reports it (since `PART_BUILDS["inset_part"]` 7):
  - `centre` is the levelled skin on the midline at the middle of the pocket's interval
    s_mid = (s0 + min(s1, s_end − fall/2))/2. When levelling shortens the part (`part_end_s`), the interval is
    clipped to the built pocket. With no interval left, the op writes no `opening`.
  - `axis` is the negated surface normal there.
- `offset` / `axis` stay required with `from_rig`, but they are never used as a fallback. A model on which the rig is
  not built (`Rig <id> is not built on this model`), or whose build reports no opening (an inset model built before
  build 7, or no pocket left after levelling), gets NO channel. The reason shows in the Channels panel and in the
  record's `channels_skipped`. A local rebuild of the extension rig (0 hub jobs) adds the metric.

**Per character.** The Base body tab's Channels panel stores an override per channel in
`model3d_opts.collision_channels`:
- an offset of ±50 mm per frame axis;
- the radius × and the depth ×, each 0.5–2;
- the cone.

Saving only stores the override. The collision step then shows Due until "Recompute collision capsules", the
Figure Build or the Improvements queue applies it.

**A malformed region rejects the whole package (ruling R3).** The loader logs ONE error and does not load the
package. A malformed rig, by contrast, is only dropped with a warning. All of these are malformed:
- a `regions` value that is not a list;
- any key outside the table above;
- a value outside its range;
- a duplicate id within the package;
- a `from_rig` that names no rig of the slot, or a rig that the cross-package conflict resolution drops.

Because an unknown key or kind rejects the package, **the core must land before a pack sets a new key**. A pack that
uses a region key (or a `kind`) that the running core does not know is not loaded at all, not even its other slots
and verbs.

### State-Flags

Der zentrale Flag-Lifecycle-Executor (`app/core/flag_lifecycle.py`) rendert für
gesetzte Flags die `prompt_when_set`-Zeile in den Situationskontext des Charakters
(Platzhalter `{name}`, `{clear_tool}`) und beendet Flags automatisch per
`ttl_minutes` bzw. `reset_on_location_change` — der Auto-Clear ruft das
`cleared_by`-Verb auf, damit exakt dieselben Seiteneffekte laufen wie beim
LLM-Tool-Call. Ein `ttl_minutes`-Feld im `config_schema` des Pakets
(`skills.<paket>.ttl_minutes`) überschreibt den Manifest-Default zur Laufzeit; ein
Paket mit mehreren befristeten Flags gibt jedem per `ttl_config: <feld>` ein eigenes
Feld (sonst gilt das eine `ttl_minutes` für alle). Ohne `cleared_by` setzt der
Auto-Clear das Flag direkt zurück.

Auch der Prompt der **Tool-Entscheidung** (rp_first-Chat und Thought-Zug) bekommt
den Zustand: `flag_lifecycle.decision_state_lines` schreibt für jedes Flag, dessen
`cleared_by`-Verb angeboten wird, eine Zeile unter `CURRENT STATES` — gesetzt
(„IS active … call it only when the text shows that state ending“) wie ungesetzt
(„NOT active — nothing to end“). Ohne diese Zeile beendete das Tool-LLM Zustände,
die nie begonnen hatten. Ein Flag ohne `cleared_by` oder mit nicht angebotenem
Verb erscheint dort nicht.

### Möbel-Aktionen (Paket-Aktionen)

Ein Paket kann jedem passenden Möbel Aktionen geben, ohne ein Prop anzufassen:
`on_load` meldet mit `prop_action_sources.register_source(<paket-id>, fn)` eine
Quelle an, `fn` liefert Definitionen im Schema einer Autoren-Aktion mit IDs aus
`pack_action_id(<paket-id>, <schlüssel>)` (Referenz: `docs/skill-core-api.md`).
Sie gelten nur zur Laufzeit; die `sidecar.json` und jeder Export kennen sie nicht.
So bleibt eine Aktion, die nicht ins öffentliche Repo gehört, im Paket — ist es
nicht aktiv, ist sie weg (Löschtest). Namen stehen im Paket (`name_<lang>`), nie in
`shared/languages/*.json`.

Wer bei einer Aktion anwesend sein darf, kann statt des Möbels die Figuren
entscheiden: `presence: "policy"` fragt den Provider-Haken `participation.check`
(Referenz: `docs/skill-core-api.md`). Ohne registrierten Provider ist die Aktion
erlaubt. Derselbe Haken prüft freie Paar-Posen bei Einladung, Antwort und Start.

Wer schon zusammen eine Aktion auf einem Möbel spielt, wird für eine andere Aktion
auf demselben Möbel nicht erneut gefragt; ein Paket kann das mit dem Provider-Haken
`prop_action.consent_carries(old_definition, new_definition) -> bool` verhindern
(z. B. der Schritt in eine intime Aktion; Referenz: `docs/skill-core-api.md`).

### Welt-Item-Aktionen (Paket-Aktionen)

Ein Paket kann platzierten Welt-Items eigene Menü-Aktionen neben den Kernaktionen
(`look`, `take`, `read`) hinzufügen: `on_load` registriert mit
`hooks.register_provider("item.actions", fn, owner="<paket-id>", multiple=True)`
einen Provider `fn(viewer, item, placement) -> list[{"id", "label", "run"?}]`
(Referenz: `docs/skill-core-api.md`). Beim Ausführen über
`POST /play/room-item/action` ruft der Core den Runner — den `"run"`-Eintrag oder
das `run`-Attribut der Provider-Funktion — mit `(viewer, item_id, location_id, room_id)`
auf und erwartet ein Ergebnis-Dict. Fehler einzelner Provider werden geloggt und
isoliert; IDs dürfen nicht mit den Kern-IDs (`look`, `take`, `read`) oder bereits
vergebenen IDs kollidieren (Kollisionen werden mit einer Warnung verworfen).

## Skill-Klasse

```python
from typing import Any, Dict
from app.plugins.base import PluginSkill
from app.plugins.context import PluginContext


class MeinSkill(PluginSkill):
    SKILL_ID = "mein_paket"

    def __init__(self, config: Dict[str, Any], ctx: PluginContext):
        super().__init__(config, ctx)
        # name/description kommen aus templates/llm/skills/mein_paket.md
        self.api_url = ctx.get_config("skills.mein_paket.url", "http://localhost:9000")
        self._defaults = {"max_results": 5}   # per-Character konfigurierbar

    def execute(self, raw_input: str) -> str:
        data = self._parse_base_input(raw_input)
        query = data.get("input", raw_input).strip()
        cfg = self._get_effective_config(data.get("agent_name", ""))
        try:
            resp = self.ctx.http.get(f"{self.api_url}/api", params={"q": query}, timeout=10)
            resp.raise_for_status()
            return resp.json().get("result", "")
        except Exception as e:
            self.ctx.logger.error("request failed: %s", e)
            return f"Error: {e}"
```

Parametrisierte Verben: definiert der Manifest-Eintrag `params`, bekommt der
Konstruktor sie als Kwargs (`def __init__(self, config, ctx, active: bool)`) — eine
Klasse, mehrere Verben (Muster: `plugins/decency_exempt`, `plugins/sleep`,
`plugins/party`, `plugins/wet`).

### Per-Character-Config (`get_config_fields`)

`_defaults` legt die per-Character speicherbaren Schlüssel fest; die Felder
selbst rendert der Skills-Tab (Characters → Skills) **generisch** aus
`get_config_fields()`. Ohne Überschreibung leitet `BaseSkill` Typ und Label aus
den `_defaults`-Werten ab; wer Label, Hilfetext oder einen der beiden
Nicht-Skalar-Typen will, überschreibt die Methode.

| `type` | Eingabe im Skills-Tab | Wert |
|---|---|---|
| `bool` | Checkbox | `true`/`false` |
| `int` / `float` | Zahlenfeld | Zahl |
| `str` | Textfeld | String |
| `locations` | Liste aller Locations mit Checkboxen | Liste von Location-IDs |
| `choice` | Dropdown, gefüllt vom Server | String (leer = Standard) |

Optional bei jedem Feld: `"label"` (Überschrift) und `"description"`
(Hilfetext unter der Eingabe). Beide sind **englisch** und laufen im Frontend
durch `t()`; die Übersetzung gehört nach `shared/languages/<lang>.json`.

Ein `choice`-Feld nennt seine Optionen nicht selbst, sondern **eine Quelle**
(Beispiel — kein mitgelieferter Skill deklariert derzeit ein `choice`-Feld; das
letzte, `animate_service` des Video-Skills, ist mit dem Bild-Routing entfallen.
Die Maschinerie prüft `scripts/smoke_skill_choice_fields.py` mit einem
Probe-Skill):

```python
def get_config_fields(self):
    return {
        "preview_backend": {
            "type": "choice",
            "options_source": "image_backends",
            "default": "",
            "label": "Preview backend",
            "description": "Image backend for the preview. Empty = the world default.",
        },
    }
```

`GET /characters/{name}/skills/available` liefert die Optionen aller
vorkommenden Quellen einmal pro Aufruf mit, als
`option_sources: {"<quelle>": [{"value", "label"}, …]}`. Bekannte Quellen
(`character_ops.skill_option_source` — die EINZIGE Stelle, die Namen auf
Listen abbildet):

| `options_source` | Optionen |
|---|---|
| `image_backends` | aktivierte und gerade verfügbare Backends mit `MEDIA_TYPE == "image"`, günstigstes zuerst |
| `video_backends` | dieselbe Regel für `MEDIA_TYPE == "video"` |

Regeln, die für jedes `choice`-Feld gelten und die das Frontend generisch
umsetzt: die **leere** Option bedeutet „Welt-Standard"; ein gespeicherter
Wert, den die Quelle nicht mehr anbietet (entferntes oder offline gegangenes
Backend), bleibt wählbar und wird als `(unavailable)` markiert — der Server
setzt dafür `value_unavailable: true` am Feld. Die Quellen lesen nur
In-Memory-Zustand: der Skills-Tab lädt sie bei jedem Öffnen, ein Probe-Aufruf
gegen ein totes Backend würde die Seite blockieren.

Optionale Überschreibungen aus `BaseSkill`, die der Core generisch abfragt:
`visible_for(character_name)`, `defer_for_attachment(raw_input)`,
`thought_context_block(character_name)`, `decision_menu(character_name)`, `tool_decision_context(character_name)`, `handle_intent(intent_type, payload)`,
`tool_intent_payload(raw_input)`, `get_usage_instructions(format_name, character_name)`.
Details in `docs/skill-core-api.md` → „Skill-Hooks".

### Character panels

When flat per-character config fields are not enough — a list of entries with
item, condition and character pickers, a test button — a package registers a
**character panel**. Game-Admin → Characters → <character> → Skills shows it
in the detail pane of the package's capability entry, above the config fields
(every verb of the package carries `panel_package: "<package id>"` in
`GET /characters/{name}/skills/available`). The core names no package: remove
the package and the panel is gone, its routes answer 404.

Registration, from the `on_load` module:

```python
from app.core import hooks
from app.core.character_panels import panel_capability
from plugins.<package> import panel

hooks.register_provider(panel_capability("<package id>"), panel, owner="<package id>")
```

The provider is an object or module with four methods; every string it answers
is shown as it stands, so it translates with `app.core.i18n.t(en, lang)` (keys
in `shared/languages/de.json`):

| Method | Answer |
|---|---|
| describe — `(character, lang)` | `{"title", "intro", "tabs"?: [tab], "sections"?: [section], "actions"?: [action], "cards": [card], "create": {"label", "fields": [field], "section"?} \| None}` |
| save — `(character, card_id, values, lang)` | `{"ok", "error"?, "card_id"?}`; `card_id` `None` = create from `create.fields` |
| delete — `(character, card_id, lang)` | `{"ok", "error"?}` |
| action — `(character, card_id, action_id, lang)` (+ keyword `value` for an action with `input`) | `{"ok", "message"?, "error"?, "open_character"?}` |

A **card** is `{"id", "title", "subtitle", "badges": [str], "fields": [field],
"values": {key: value}, "status", "actions": [action], "deletable", "delete_confirm"?, "section"?}`;
an **action** is `{"id", "label", "confirm"?, "primary"?, "input"?, "section"?}`; a **field** is `{"key", "type",
"label", "hint"?, "required"?, "min"?, "max"?, "unit"?, "filter"?,
"placeholder"?, "tab"?, "width"?, "rows"?, "options"?}`. `confirm` on an action / `delete_confirm` on a card make the
panel ask first (in-app dialog). An action with `input` = `{"label", "placeholder"?, "message"?}` asks
for one line of text first (in-app dialog, never `window.prompt`); the core strips it, refuses an empty
one ("<input label> is required.", the provider is not called) and hands it to the provider as the keyword
argument `value` — an action without `input` is called without it. The panel-level `actions` (top bar,
not bound to a card — e.g. "Create linked character") run with `card_id` `""`; the core runs only a
declared one. After every save, delete and action the panel reloads `describe` — the server is the
truth — except when an action answers `open_character`: then Game-Admin refreshes its character list
and opens that character in the editor on its first field tab (e.g. a character the action just
created). A card with no fields is a status card: it shows no Save/Discard.

**Layout.** The panel shows ONE card at a time: a strip of chips on top (card
title + its badges, plus a "+ <create label>" chip) selects it; the first card
is selected initially, a save selects the returned `card_id`, a delete the
first remaining card, and switching away from unsaved edits asks first. The
card head (title, badges, subtitle, `status`, the actions, Delete / Discard /
Save) stays above the fields. A **tab** is `{"id", "label", "hint"?}`; `tabs`
is the tab order of the whole panel. A field's `tab` names one (missing or
unknown → the first tab); the tab bar appears only when a card's fields fill
two tabs or more, the active tab's `hint` shows as one line under it, and the
draft survives tab switches (a tab with an empty `required` field is marked).
Inside a tab the fields sit on a 12-column grid, label on top and `hint` below
(at most two lines, the full text on hover): `width` `"s"`/`"m"`/`"l"`/`"full"`
spans 3/4/6/12 columns, default `full` for `textarea`/`items`/`characters`/`loras`
and `m` otherwise; below 720 px of panel width every field takes the full
row. `rows` is a `textarea`'s height (default 3). `tab`/`width`/`rows` are
presentation only — the core hands them through untouched. Keep short fields
narrow and side by side, and split a card into tabs before it grows past a
screen. The create form uses the same renderer (its fields name no tab, so it
has no tab bar).

| `type` | Control | Value |
|---|---|---|
| `text` / `textarea` | text input / text area | string |
| `int` | number input with `min`/`max`, `unit` behind it | int (`None` when left empty on a field that is not `required`) |
| `bool` | checkbox | bool |
| `item` | one item of the world item library (shared library included), picker with thumbnails and search | item id |
| `items` | several items, same picker; `filter: "outfit"` offers only outfit pieces (`category == "outfit_piece"`) | list of item ids |
| `condition` | dropdown of the conditions catalog (`GET /world/conditions/list`) | condition id (`""` = none) |
| `characters` | checkboxes with portraits of every character of the world except the panel's own | list of names |
| `select` | dropdown of the field's `options` = `[{"value", "label"?}]` (label defaults to the value; "— none —" first unless the field is `required` and set) | one option value (`""` = none). The core refuses a value outside the options ("<label>: invalid selection.") unless it is the card's stored value — a choice the options no longer list is kept, shown "(missing)" |
| `backend` | dropdown of the image generator backends (`GET /world/imagegen-options`, inpaint/upscale/video excluded), first entry "— default —" | backend name (`""` = none) |
| `loras` | LoRA rows (name, strength, remove) plus an "Add LoRA" dropdown; the options are the LoRA library of the backend named by the draft value of the card's field `backend_field` (or `fallback_field` when that is empty; both empty = the character's routed backend), refetched when that value changes — `GET /characters/outfit-lora-options?character_name=&target=&backend=`; `target` `"render"` (default) or `"tpose"` | list of `{"name", "strength"}` (strength clamped to [-4, 4], non-numeric → 1.0, duplicates by name dropped) |

An id the lists no longer know (deleted item, condition or character) stays
shown and marked "(missing)", and saving keeps it. The core checks the values
before the provider sees them (declared keys only, type coercion, `required`,
`min`/`max`; `docs/skill-core-api.md` → "Character panels"). A refused save,
delete or action is no HTTP error: `{"ok": false, "error": "..."}` is shown
inline in the card. Routes (admin-only): `GET /characters/{name}/panels/{package}`,
`POST …/save` body `{card_id|null, values}`, `POST …/delete` body `{card_id}`,
`POST …/action` body `{card_id, action_id, value?}`, each with `?lang=` the UI language.

**A panel as its own character tab.** By default the panel lives in the Skills tab. A provider
that also answers `tab_label(lang) -> str` (non-empty) becomes a **top-level sub-tab of the character
sheet** with that label instead; the optional `tab_visible(character) -> bool` decides per character
whether the tab shows (absent = always; one that raises = hidden, logged). The Skills tab then shows
only the skill's on/off switch and "Configured in the <label> tab.", and every toggle there makes the
sheet re-ask which tabs are visible — so a tab can follow a skill's enabled state. The listing is
`GET /characters/{name}/panel-tabs?lang=` → `{"tabs": [{"package", "label", "visible"}]}`
(`app.core.character_panels.list_panel_tabs`, registration order, hidden tabs included); the tab's
content is the same panel, rendered by the same routes.

**Sections and core blocks.** `sections` = `[{"id", "label", "hint"?, "core_block"?}]` splits a panel
into sub-tabs (a bar under the title when there are two or more; switching away from unsaved edits
asks first). A card, a panel-level action and the create form name their section with `section`
(missing or unknown → the first section); the section's `hint` and its actions sit in one row under
the bar. `core_block` names a block the CORE renders above the section's cards — the package brings
the place, the core the editor; the core refuses a name outside `CORE_BLOCKS` (a contract error, 500):

| `core_block` | What the core renders |
|---|---|
| `linked_characters` | The link editor of `app.core.linked_characters` for the panel's character (`GET`/`PUT`/`DELETE /characters/{name}/link`): on a body its leader (with "Open"), its status, the shared soul sections and "Unlink"; otherwise the leader select (link this character as a body), its bodies (each opens in the editor) and "Link an existing character" (`describe(name)["body_candidates"]`, linked as a body with the default shared sections after an in-app confirmation). Creating a NEW body is not part of the block — that is the embedding package's action (`create_linked`, e.g. with `open_character`) |

### Quest types

A package adds quest conditions (and prerequisites) through the capability
`quest.types`. Unlike most capabilities the contributor returns a LIST:
contributors are per OWNER, so one package registers ONE function that answers
all of its types, and registering again replaces it. Registration, from the
`on_load` module:

```python
from app.core.quest_catalog import QuestType, register

def _types() -> list[QuestType]:
    return [QuestType(id="<package id>.<name>", kind="condition", label="…",
                      description="…", params=(…), signals=(…), evaluate=…)]

register("<package id>", _types)
```

The core asks the registry on every read (no cache), so removing the package
removes its types at once; a running quest that used one turns `broken` at the
next tick. The type contract (parameters, evaluate/validate, signals) and a
complete minimal package are in [`docs/quests.md`](quests.md#type-contract-for-packages),
the callable names in `docs/skill-core-api.md` → "Quest catalog".

## PluginContext API

| Attribut/Methode | Beschreibung |
|---|---|
| `ctx.logger` | Logger mit Prefix `plugin.<paket>` |
| `ctx.http` | das `requests`-Modul für externe API-Aufrufe |
| `ctx.plugin_id` | Paket-ID (Ordnername) |
| `ctx.get_config(path, default)` | **Bevorzugt:** Welt-Config per Dot-Pfad (`skills.<paket>.<feld>`) |
| `ctx.get_env / get_env_int / get_env_bool` | Nur Altbestand (Env-Bridge, siehe `docs/config-defaults.md`) |

Der Context ist bewusst schmal. Alles Fachliche holt sich ein Paket direkt aus
`app.core` / `app.models` — die erlaubte Auswahl steht in `docs/skill-core-api.md`.

## Aktivierung

**Global (pro Welt).** Das Lade-Gate eines Pakets für seine Verben OHNE
`always_load`, in dieser Reihenfolge:

1. `skills.<paket-id>.enabled` in der Welt-Config (das Paket liefert das Feld über
   sein `config_schema`; Admin-Settings → Skills),
2. die Env-Bridge `<env_prefix>ENABLED` (Default-Präfix `SKILL_<ID>_`) — Altbestand,
3. `enabled_default` aus dem Manifest, sonst `false`.

Verben mit `always_load` ignorieren das Gate komplett; ein Paket darf beides mischen
(instagram: die Reaktions-Verben immer, das Posting-Verb per Gate).

**Per Character.** Skills-Tab im Game-Admin, gespeichert als
`<storage>/characters/<name>/skills/<SKILL_ID>.json` mit `{"enabled": true}`. Die
Datei wird pro Turn frisch gelesen — kein Server-Restart nötig. Die `_defaults` der
Klasse definieren, welche weiteren Felder pro Charakter überschreibbar sind
(`_get_effective_config`).

## Marketplace-Installation

Der Content-Marketplace kennt den Pack-Typ `skill_package`
(`app/core/skill_package_io.py`). Ein Paket-ZIP (`plugin.yaml` an der Wurzel bzw.
genau ein Paketordner) wird nach `plugins/installed/<id>/` entpackt, danach
`discover_packages(force=True)` + `reload_skills()`.

Anders als Content-Packs enthält ein Skill-Paket **ausführbaren Code**. Deshalb:
Admin-Rolle (der ganze Router hängt an `require_admin`) **und** eine explizite
In-App-Trust-Bestätigung — der Request muss `confirm_code=true` im Body tragen, sonst
antwortet die Route mit **428**. Absolute Pfade und `..` im Archiv werden abgelehnt.
Deinstallation = Ordner löschen + Reload (R7).

`plugins/installed/` ist komplett gitignored, damit Repo-Inhalt und installierter
Inhalt nie kollidieren. NSFW- und andere private Pakete werden ausschließlich so
verteilt — nie in diesem SFW-Repo.

Veröffentlichen: ein fertiges Paket-ZIP geht mit
`./.venv/bin/python scripts/marketplace_publish.py [--instance <dir>] --world worlds/<welt> --catalog "<Katalog>"
--type skill_package --zip <paket>.zip --name "<Name>" [--thumb <bild>]` in den Katalog
(Katalog-URL und Token sind Instanz-Config; `--instance` ist per Default `<repo>/instance`) — als
Release-Asset des Katalog-Repos (`packs-skill_package`), dieselbe Ablage wie der Publish-Button
(`app/core/marketplace_store.py`). Private Pakete gehören in einen privaten Forgejo-Katalog.

## Pakete im Repo

| Paket | Skill-IDs | Beschreibung |
|---|---|---|
| `act` | `act` | Konkrete Handlung in der Szene, vom Storyteller-LLM erzählt (Verb über die Core-Act-Engine) |
| `cat` | — | Spezies Katze — Body-Slots, minimale Kleidungs-Topologie, eigene Silhouette (`conflicts: [human]`) |
| `consume_item` | `consume_item` | Gegenstand aus dem eigenen Inventar konsumieren (Effekte, Conditions) |
| `decency_exempt` | `allow_exposed`, `require_decency` | Kleiderordnungs-Ausnahme — AllowExposed/RequireDecency, bewusst persistenter Zustand |
| `human` | — | Spezies Mensch — Body-Slots, Kleidungs-Slot-Topologie, UI-Silhouette |
| `instagram` | `instagram`, `instagram_comment`, `instagram_reply` | Posting-Verb, Reaktions-Verben, Social-Reaktionen, Pending-Posts-Block im Thought-Prompt |
| `interact` | `interact` | Paar-Interaktion — zwei anwesende Charaktere spielen einen Paar-Clip an einem Anker (`on_load` registriert `pair_verb_name` und `tool_decision.open_questions` — die offenen Einladungen mit genauem Ja/Nein-Aufruf für das Tool-LLM; der Rollenspiel-Hinweis an die Eingeladene ist reine Prosa) |
| `knowledge` | `knowledge_extract`, `knowledge_search` | Wissens-Extraktion aus Dateien (LLM) und Suche über die extrahierten Memories |
| `markdown_writer` | `markdown_writer` | Charaktere schreiben Markdown-Dateien (Tagebuch, Notizen) in ihr eigenes Verzeichnis |
| `movement` | `setlocation`, `go_to_character`, `cancel_travel` | Strukturierte Bewegung — benannte Orte, getaktete Reisen, Ziel-Auflösung über Personen |
| `n8n` | `n8n` | Ruft n8n-Workflows per Webhook und gibt die JSON-Antwort an das LLM zurück |
| `notify_user` | `notify_user` | SendNotification — der Charakter schickt dem aktiven Avatar proaktiv eine Systemnachricht |
| `party` | `invite_to_party`, `join_party`, `leave_party` | Gemeinsames Reisen — Leader bewegt, Follower werden mitgezogen |
| `retrospect` | `retrospect` | Reflexion — verdichtet Erlebtes zu Beliefs/Lessons/Goals in den Soul-Dateien |
| `romantic_interests` | — | Freitext-Feld für romantische/sexuelle Interessen (Beziehungs-Core) |
| `rp` | — | Rollenspiel-Paket — RP-Regeln und die RP-Status-Stats |
| `searx` | `searx` | Websuche über eine selbst gehostete SearX-Instanz |
| `send_message` | `send_message` | Textnachricht an einen NICHT anwesenden Charakter (optional mit Bildanhang aus demselben Turn) |
| `share_secret` | `share_secret` | Tell a character in the same room a secret you own or know (records knowledge via `secrets.add_known_by`, which emits `secret.learned`; the ids come from the quest prompt block) |
| `set_pose` | `set_pose` | Setzt die aktuelle Pose (Katalog-Key + Anzeige-Detail) |
| `sleep` | `sleep`, `wakeup` | Schlaf-Flag setzen und den Charakter währenddessen von der Karte nehmen |
| `take_photo` | `image_generation` | Der Charakter macht ein Foto / erzeugt ein Bild (Verb über den Core-Bild-Service) |
| `talk_to` | `talk_to` | Dialog von Angesicht zu Angesicht, in Hörweite |
| `transformation` | `transform`, `revert`, `reveal_identity` | A leading character holding a power item turns into one of its LINKED characters (a body swap through `linked_characters.swap_presence` — one mind, two bodies): the trigger (item, phrases, cooldown, duration, a condition on the body and a transform activity while it lasts). `transform` is opt-in per leader. Definitions are rows of the package table `transformation_definitions`, edited in the package's own character sub-tab (Game-Admin → Characters → <character> → **Transformation**, shown when `transform` is enabled for the character or its leader); `on_load` creates the `transformation_*` tables and registers the avatar's phrase intercept (`play.say_intercept`), the panel provider `character_panel:transformation`, the `linked.expected_present` provider, a reset store and the tick. Knowers are a record secret of the leader's mind (`source_ref = transformation:<body>`), edited in the same tab (details: [Package `transformation`](#package-transformation)) |
| `undress` | `undress`, `get_dressed` | Aus-/Anziehen für Freitext-Garderoben |
| `wet` | `enter_water`, `dry_off` | Nässe-Zustand — Schwimm-Ausnahme solange nass, Auto-Trocknung per TTL |

Destination-bound party invitations: Destination-bound consent lasts only for that proposal. If accepting it creates a new party, the added follower leaves automatically when the trip completes, or when it is cancelled, fails or expires. Without an activity this happens on arrival; with an agreed activity it happens at that activity's actual end. A party that already existed before the proposal remains intact. Plain invitations without a destination remain ordinary parties until someone leaves.

Drei weitere Ordner unter `plugins/` sind **Symlinks in ein privates Repo** und
gehören nicht zu diesem SFW-Repo; ohne dieses Repo existieren sie schlicht nicht.

## Package `transformation`

A leading character who carries a power item turns into one of its **linked characters** — a **body
swap** (`app.core.linked_characters`, spec `docs/superpowers/specs/2026-11-05-linked-characters-design.md`).
The linked character (the *body*, e.g. Glut for the leader Tilda) is a full character of its own — name,
appearance, portrait, images, 3D model, wardrobe, Instagram, stats, goals — and shares the leader's mind
(memories, thoughts, secrets, own-direction feelings) through the core. Only one family member stands in
the world: a transform makes the leader dormant and puts the body exactly where it stood (location, room,
point, yaw, seat, activity); a revert does the reverse. The package is the TRIGGER: the power item, the
spoken phrases, cooldown and GAME-time duration, the state flag `is_transformed` and a condition on the
body while it lasts, a private narrator line for the present knowers, and who knows the secret. Nothing
masks a name, an appearance or an image; the body's character name is the label everywhere.

**Editor** — Game-Admin → Characters → <character> → **Transformation**, a character sub-tab of its own
(the package's character panel, `panel.py`, with `tab_label`; contract in [Character panels](#character-panels)).
`transform` is **opt-in**: no per-character setting = off (`default_enabled_for` and the manifest's
`default_enabled: false`; `revert` and `reveal_identity` stay on by default, so a body can always turn
back). The tab shows when `transform` is enabled for the character in its Skills tab, or — on a linked
body — for its leader (`tab_visible`); never for a temporary NPC. On a LEADER three sections:
**Transformations** — one card per definition the character leads, those whose power item it holds
first, badge "holds the item" (the linked character to become — a `select` of `bodies_of(leader)` —,
power item, enabled; transform/revert phrase; max duration, cooldown, activity, effect on the body;
short fields side by side on the 12-column grid); **Linked characters** — the core block
`linked_characters` (its bodies, link an existing character) plus the action **Create linked character**,
which asks only for a name (`create_linked(leader, name)`: a new dormant body from the leader's template);
the new character opens in the editor right away (`open_character`) so its appearance can be filled in,
and it is selectable on the definition cards; **Knowers** — one card `knowers:<body>` per body
(character checkboxes: who knows that the body is the leader). Status line (ordinary self / transformed into <body> since … / on cooldown until …) and test
actions: **Transform now** (engine source `admin`, `ignore_cooldown=True` — the admin overrides a running
cooldown; any other refusal, including a swap refusal state, shows its reason), **Revert now** (shows a
swap refusal's reason), **Give <item> to <leader>** (moves the item from its current holder). On a linked
BODY the tab has one section: the core block (its leader with "Open", shared soul sections, unlink) above
one status card per definition that turns its leader into it, with **Revert now** while it stands in the
world.

**Storage** — three package tables in `world.db`; the leader sits in the column `character_name` of all
three, so the core's character-deletion sweep removes a deleted leader's rows. A table of the earlier
persona shape is dropped and re-created once (no data migration).

`transformation_definitions` (world content: NOT part of the reset store), one row per (leader, item):

| Column | Meaning |
|---|---|
| `id` | Stable id, a slug of the body's name at creation (`glut`, `glut_2`, …) |
| `character_name` | The leader (API key `leader`); fixed at creation |
| `body` | The linked character the leader turns into (must be linked to the leader when chosen) |
| `item_id` | The power item — `UNIQUE(character_name, item_id)`: one definition per leader and item. The leader must carry it to transform; the swap moves it to the body, the revert back |
| `activation_phrase` / `revert_phrase` | What the avatar says to transform (as the leader) / to return (as the body) |
| `max_duration_minutes` | GAME minutes until the transformation ends by itself; default 60, `0` = until reverted |
| `cooldown_minutes` | GAME minutes after a revert before the leader can use this definition again; default 30 |
| `transform_activity` | Activity of the body while the transformation takes place; default `transforming` |
| `condition_id` | Condition applied to the BODY while it stands in the world (removed on revert); empty = none. The tick keeps it there: a lost condition is applied again, an edited one replaces the old; an unknown or switched-off condition is logged once and shown as a badge on the definition card (`engine.condition_problem`) |
| `enabled` | Default on; off = this transformation cannot start, and a running one is reverted on the next tick (reason `disabled`, retried while refused) |
| `updated_at` | SYSTEM stamp of the last write |

`transformation_active` — `{leader, body, def_id, started_game, until_game, snapshot}` (snapshot:
`item_id`, `condition_id` as applied, the transform activity's `pose_key`); `transformation_cooldown` —
`(leader, def_id) → until_game`. Both are the leader's `reinit` reset store. The defaults are the
constants in `definitions.py`. **Save rules** (refused inline, nothing saved): body and item required;
the body is a linked character of the leader; the item is not used by another definition of the leader
and exists when (re)chosen; minutes ≥ 0; the body of a running transformation cannot change. Deleting is
refused while the transformation runs; it removes the definition's cooldowns, the knowers stay (they
belong to the body). `definitions.load()` skips a disabled row and, with one warning per row, one
lacking its leader, body or item.

**Engine** (`engine.py`) — `transform(leader, def_id)`: the definition is the leader's, nothing runs,
the leader carries the item, the cooldown (unless the admin), the body is linked → `swap_presence(leader,
body, items=[item_id])` (refused in a swap refusal state: journey or movement target, asleep, pair
interaction or invitation, furniture action, reading, party — `linked_characters.SWAP_REFUSAL_TEXT`).
Then the condition and the flag go onto the body, the transform activity is struck on it, the active row
is recorded and the present knowers get the narration "<leader> transforms into <body>.". `revert(leader,
reason=…)`: the in-game paths (verb, phrase) need the item on the body; the automatic (`expired`,
`item_lost`) and the admin's revert do not → `swap_presence(body, leader, items=[item_id])`; then the
condition and flag leave the body, the transform activity is cleared on the leader if the swap carried it
back, the leader's cooldown starts, "<body> turns back into <leader>." for the present knowers. The
`world_tick` hook reverts what ran out (`expired`), a transformation whose definition was switched off
(`disabled`) and a body that no longer carries the item (`item_lost`, wherever it stands); a refused
automatic revert stays and is retried on every following tick — never forced. The `reinit` reset store
never deletes the active row while its body stands in the world (the core refuses a re-init of a dormant
leader: "revert first"). The package answers the provider `linked.expected_present` with the body while a
transformation runs, so the core's family repair keeps the body in the world.

**Verbs** (one class `TransformationSkill`, all `always_load`):
- `transform` — offered to a leader who carries the item of one of its definitions, while not on
  cooldown. Input `{}`, or `{"into": "<body>"}` when it can become several.
- `revert` — the clearing verb of `is_transformed`; offered only to a body standing in the world for its
  leader. Needs the power item.
- `reveal_identity` — `{"target": "<name>"}` (a present character, casefolded): makes that person a knower
  of "<body> is secretly <leader>" (`knowers.add`); a private line tells the two of them. Usable by the
  present body and by the leader (`{"as": "<body>"}` picks one).

**Prompts** — the core gives a body the one-mind identity line (system prompt). The package adds the
secrecy text to the scene state (`character.prompt_context` / `character.thought_context`, volatile):
the present body reads "You are <body>, and secretly <leader>. Nobody may learn that you are <leader>,
except <knowers>." plus who present does not know; a present knower reads "<body> here is secretly
<leader>." plus who present does not know. Non-knowers get nothing.

**Avatar phrases** — provider `play.say_intercept`: when the avatar (a leader holding the item) says a
definition's `activation_phrase`, or the avatar is the present body and says the running definition's
`revert_phrase`, the message never reaches the room; it becomes a private line for the avatar and the
present knowers and the swap runs (the swap switches the player to the other family member). Matching is
casefolded, punctuation-trimmed and needs the phrase as a contiguous word run. A refusal (already
transformed, cooldown, a swap refusal state, …) adds a storyteller hint for the avatar alone.

**Knowers** are ONE record secret per body, created through `secrets.add_secret(body, …)` — so it is
stored at the mind (the leader) and carries `body`: "<body> is secretly <leader>.", `source_ref =
transformation:<body>`, `known_by` = the knowers (as minds). A knower's prompt reads "About <body>: <body>
is secretly <leader>.". The family always knows; every other check goes through `secrets.knows`.
Characters → Secrets shows the same secret.

**Core surface it uses**:
- `app.core.linked_characters`: `swap_presence`, `leader_of`, `mind_of`, `bodies_of`, `create_linked`,
  `EXPECTED_PRESENT_PROVIDER`;
- the provider `play.say_intercept` (`app.routes.play.SAY_INTERCEPT_CAPABILITY`);
- `app.core.effect_application.apply_character_effects` for the condition, `set_state_flag`,
  `set_pose_intent` / `clear_pose_intent` for the flag and the activity, `perception.record_private_line`
  for the narration, the hooks `character.prompt_context` / `character.thought_context`;
- `app.models.secrets` (`add_secret`, `add_known_by`, `update_secret`, `knows`) for the knowers;
- a `reinit` reset store (`app.core.character_reset.register_reset_store`) for `transformation_active` /
  `transformation_cooldown`;
- the character panel provider `character_panel:transformation` (`app.core.character_panels`).

## Best Practices

- **Abhängigkeits-Richtung:** Pakete dürfen Core-Engines importieren und rufen
  (`app.models`/`app.core` — Compliance, Stats, Pathfinder); das Core referenziert
  niemals ein Paket (R1). Externe Services (HTTP, Env, Config) über `self.ctx`.
- **Nur öffentliche Core-Funktionen rufen** — kein `_privater_name` aus einem
  Core-Modul. Was ein Paket braucht, gehört als benannte Funktion nach
  `docs/skill-core-api.md`.
- **Lebenszyklus vollständig deklarieren** — wer ein Flag setzt, deklariert Löser,
  Prompt-Sichtbarkeit und Zerfall (R3).
- **`_defaults` definieren** — für Per-Character-Config und `get_config_fields()`.
- **Profil-Schreiber sperren** — jedes Read-Modify-Write auf einem Profil läuft unter
  `keyed_lock("character_profile", name)`, in der dokumentierten Lock-Reihenfolge
  (`docs/skill-core-api.md` → „Sperren").
- **Lösch-Test** — Paketordner entfernen ⇒ Feature weg, Server startet ohne Reste,
  nichts anderes bricht (R7). Das ist die Definition von „fertig".

Exported meshes use at most four deform influences per vertex across the entire
mesh. Keep the four largest weights, breaking ties by skin joint index, then
renormalize. Counts and posed edge-stretch metrics describe that final
representation, matching the browser's `JOINTS_0`/`WEIGHTS_0` consumption.

### Extension motion layers (P3)

Package body-slot `rigs` declarations remain the base physics values.
Declared `length` defaults to 1 in [0.5,3]; declared `girth` defaults to 1 in
[0.5,2]. Both layer package → world → character, multiply state pose factors,
and clamp effective values to [0.25,4]. `scale_axis` is declaration-only,
`centroid` (default) or `bone`; it is copied to runtime payload groups and cannot
be overridden as motion. A leaf using `bone` scales length along bind-frame +Y
and girth perpendicular to it. Other leaves use their weighted centroid;
links with a successor keep the axis toward that joint. Core declares
`extension_motion.groups` as a **world** setting: arbitrary package group IDs map
to partial overrides of `length`, `girth`, `freq_hz`, `zeta`, `gravity`, `spill`, `flatten`, `stretch`, `spread`, `flatten_floor`, `translate`, `gain`,
`max_deg`, `sag_max_deg`, `spill_max_deg`, `head_sag`, `axis_gain`, `squash`, `rest_max_deg`, `straighten_deg` and `freetext_clothing_gain`. Missing values inherit the package; no group IDs are named in core.
Game-Admin → Setup → Extension motion lists loaded declarations from the admin-only
`GET /admin/world-settings/extension-motion` endpoint and saves through the existing
world-settings endpoint. Reset removes the override so future package defaults flow through.

Effective order: package → world override → slot attribute-profile multipliers →
absolute character overrides → bounce/weight → clothing product and lift → state bone pose. The character
3D panel's Extension bones box shows Bounce/Weight sliders and Advanced numeric physics and Reset removes that
character's group override. Its Save sends the changed fields `{signature, groups: {group_id: {motion: {field: value}}}}` (null = back to the default)
to admin-only `POST /characters/{name}/model3d/extension-settings`; profile storage
is `model3d_opts.extension_motion`, validated and saved under
`keyed_lock("character_profile", name)`. Raw fields and ranges match world overrides; Bounce/Weight are character-only.
The existing mesh-option route is independent.

After character overrides, every distinct worn item whose occupied slots or `outfit_piece.covers` hit
the body slot's `covered_by` contributes its `motion_damping` (0..1, default 1)
to the clothing product `c`. Mirrored occupied slots count once; hidden layers still count.
A partial cover contributes `1 - (1 - motion_damping)/2`; full coverage takes
precedence for the same item. Without any resolved outfit pieces, non-empty `outfit_description` or `outfit_worn`
contributes the group's `freetext_clothing_gain` (0..1, default 1). Empty or whitespace-only
text contributes 1; worn pieces take precedence. `apply_clothing=False` bypasses both factors.
The clothing product holds the whole motion the way `bounce` does: `gain`,
`max_deg`, `translate` and `spill` are multiplied by `c`, and for `c < 1`
`freq_hz` and `zeta` by `1/sqrt(max(c, 1e-4))`; the effective clamps after the
state layer still apply. Example: `c = .25` multiplies gain, swing limit,
follow-through and spill by .25 and doubles frequency and damping ratio.

Leather holds: a garment-template piece with a leather fabric (`garment_template.holds_body`; not a jacket or a cape)
that fully covers the group sets `gain`, `max_deg`, `translate`, `spill`, `gravity`, both sag limits, `flatten`, `stretch`
and the rest angle to 0, whatever its damping, lift and the active states say: it moves in one piece with the body.

Clothing lift (after the clothing product, before states): for each distinct
worn piece the slots it fully covers (occupied slots and `covers`) are
intersected with the keys of the group's `clothing_lift_default`; if none
hit, its `partially_covers` are. The piece's value is its own
`outfit_piece.lift` (0..1) when set, else the largest declared default among
the hit slots; a partial hit counts half. The group's `lift` is the MAXIMUM
over pieces (0 without any hit). Then `gravity *= 1 - lift`,
`sag_max_deg *= 1 - lift`, and the rest angle becomes
`clamp(state_rest + lift * rest_max_deg, ±rest_max_deg)` with the effective
`rest_max_deg` (positive = toward the body front/up for a forward-and-down
lever, see the rest axis below). Example with `{underwear_top: .25, top: 0}`
and `rest_max_deg 30`: a bra without its own value gives lift .25 → rest 7.5°,
gravity and sag × .75; a top with `lift .6` worn over it raises lift to .6;
a top that only partially covers `underwear_top` with no value gives .125.
The shared character template's `motion_gravity_scale` (0..3, default 1) is transported separately as group `gravity_scale=m`:
`a_g=gravity*(m*g-R_anchor*g_rest)`. Thus upright m=1 gives zero, m=2 adds sag,
and m=.5 lifts. Static equilibrium `e=a_g/omega²` (after removing inward axial force) is bounded
by `sag_max_deg` (default: declared `max_deg`); flatten supplies the direct length target. The spring has no gravity
term and swings around `T'=T+e`; its dynamic limit is `max_deg`, independent of sag.
The dynamic angle stays linear below half the limit, then smoothly saturates with
tanh; gain scales the saturated displacement, preserving static sag even at zero.
`axis_gain: [lateral, vertical, longitudinal]` defaults to `[1,1,1]`; each
entry must be a finite number in [0,1] (booleans are rejected). It is supported
only in package physics, world overrides and absolute character overrides, never
in `attribute_profiles` multipliers or declared state poses. Both editors expose
all three gains. Static sag, flatten, spill and rest pose are unaffected.
At each step decompose only `d=p-T'`: longitudinal along `u=unit(T'-head)`,
vertical along projected bind-pose body up rotated with the anchor, and lateral
as the remainder. For a vertical lever use projected bind body front instead;
if bind geometry cannot define front, bind world +Z is the deterministic fallback.
Filter the three components before the existing soft dynamic angle and gain.
Only the filtered longitudinal component changes dynamic length; transverse
motion rotates the static lever without stretching it. Final squash limits
and volume compensation still apply.

These settings change `motion.rev`, never the extension rig fingerprint or mesh.


### State bone pose and neutral mesh inputs (P4)

The Setup motion editor, character overrides and state pose editor share preview hints:
`live` covers `rest_deg`, `rest_max_deg`, state `length` and `girth` (visible immediately); `motion` covers
`freq_hz` (`freq` in state poses), `zeta`, `gain`, `axis_gain`, `max_deg` and `bounce` (play a clip);
`tilt` covers `weight`, `gravity`, `head_sag`, `spill_max_deg`, `sag_max_deg`, `flatten`, `stretch`, `spread`, `flatten_floor`, `spill`, `translate` and `squash` (use Tilt,
since the upright rest shape already carries gravity). Character `motion_gravity_scale`
is visible upright when different from 1; otherwise use Tilt. Group enabled/flip and
mesh-operation parameters are `rebuild`: they take effect after Rebuild extension bones.

The values belong to the PACKAGE (owner decision 2026-11-20): a rig group may declare
named poses, and a state in `prompt_filters` only NAMES one per group. The manifest key
`rigs[].poses` maps pose ids (letters, digits, `_`, `-`) to non-empty mappings of the
fields below plus an optional `rigid` (0 or 1):

```yaml
rigs:
  - id: example_group
    # … id/op/chains/params as usual
    poses:
      raised: {rest_deg: 24, gravity: 0.5, freq: 0.8, flatten: 2, spill: 0}
      held: {rest_deg: 60, length: 1.2, gain: 0, rigid: 1}
    preview_pose: raised   # optional: pre-selected in Poses → Places
```

`rigs[].preview_pose` (optional string, default `""`) names one of the group's own `poses`; any other
value rejects the rig. Game-Admin → Poses → Places shows, on the base body, one pose picker per group that
declares poses (Rest + its pose ids) and pre-selects this pose; `""` pre-selects Rest. It changes only that
preview, never a state or a running scene (`GET /characters/{c}/figure?plain=1` →
`plain_body.extension.groups[i].preview_pose`; motion via `GET /characters/{c}/base-body/pose-motion`).

A state's `bone_pose` is then `{"<group id>": "<pose id>"}`, e.g.
`{"bone_pose":{"example_group":"raised"}}`. Saving, moving and importing a state refuse
(400 / `ValueError`) a value that is not a string, a group no loaded package declares and a
pose the group does not declare; the message names the cause (and the declared poses).
Game-Admin → States offers, per group that declares poses, a dropdown (— none — / the pose
ids); a group without poses is not offered. A pose is validated with the manifest: unknown
fields, non-finite or out-of-range numbers, `rigid` other than 0/1 and a field the group's
`controls` exclude reject the rig (`rigid` is no control). A boot migration
(`app/core/bone_pose_migration.py`) rewrote stored raw values once: values equal to a declared
pose (its `rigid` aside) → that id; no match but exactly one pose declared → that id with a
WARNING naming the dropped values; a group without poses (or several, none matching) → the entry
removed with a WARNING; a group no visible package declares stays for a later boot.

`rigid: 1` makes the chain a RIGID SHAFT while the pose is active: it moves only at its root
link — the inner links get no swing, sag share or squash/stretch of their own, and the partner
contact and the channel's radial guidance turn the whole shaft at the root (the depth scale and
`straighten_deg` stay as they are). The payload carries `rigid` (0…1, the largest over the
active poses, 0 without one; part of `motion.rev`); both renderers blend it over 1.5 s like the
other state fields. The rule is `packages/scene-render/src/secondaryMotion.ts` (RIGID SHAFT).

`rest_deg` is an absolute signed angle in degrees in `[-180,180]`, independent
of package defaults. Runtime clamps it to ± the effective `rest_max_deg`
(package → world → attribute profile → character override).
Front is derived generically from the bind pose: take the horizontal component
of (mean chain-root head minus mean declared-parent joint head). If that vector
is meaningfully zero, use the horizontal component of (mean target centroid
minus mean chain-root head). Up is bind-pose world/model up. Only for groups
with exactly one root, inspect the root parent's direct Bone children, excluding
the root and every Bone declared in any extension group of the payload. Choose
the pair with the widest horizontal separation. Use it only when its separation
is greater than 1e-4 bind world units and at least 0.25 times the largest
horizontal distance from the parent head to any candidate head. Set front to
normalize(up cross normalize(horizontal(head_a - head_b))), choosing its sign
to have a positive dot product with the original front. If the absolute dot
product is below 1e-6, or no pair qualifies, retain the original front. The root
may sit off the midline, so this pair supplies front independently of its lateral
offset. Paired and multi-root groups retain the original front. All group front
consumers use this corrected direction. For groups with exactly one root, define
the body lateral axis X as
normalize(front cross up), signed to match the existing lever cross projected
front for a sagittal lever. The root lever L points to the child head, or to
its weighted centroid when there is no child. Project L into the sagittal
plane: L_s = L - dot(L, X) X. Let C rotate unit(L) onto unit(L_s), or be
identity when L_s is effectively zero. Store X and C in the root bone-local
frame using the inverse bind world rotation. Each frame uses
restQ = R(X_local, rest) * slerp(identity, C_local, f), where f is the root's
existing blended smoothstep straightening fraction (zero when straighten_deg
is zero). Centering acts first: rest zero preserves the natural hanging lean;
straightening fades that lean proportionally, while disabled straightening
preserves its lateral component through the raise. Paired and multi-root
groups retain their existing per-root axis: project front perpendicular to
the lever u, then normalize(u cross projected_front); use up for a lever
parallel to front. Store that axis in the root anchor frame.
The rest angle rotates the chain at its ROOT link. Children inherit that
rotation; optional `straighten_deg` removes their relative bind bends as
described below. With its default 0, the chain rotates rigidly. Compute T' and static sag around
this rotated rest. max_deg and soft saturation limit ONLY dynamic deviation
from T'; rest is limited only by the effective rest_max_deg. Paired groups
rotate each chain root about its own derived axis. Negative angles move in the
opposite direction. Changes blend over 1.5 real seconds with smoothstep.
`gravity`, `freq`, `zeta`, `gain`, `flatten` and `spill` are finite, nonnegative
multipliers; `freq` multiplies `freq_hz`, not its square. Values may exceed 1.
Gain/flatten/spill results clamp to [0,1] after all active states. Missing keys
leave values unchanged; explicit zero is retained. Multiple active states use
the maximum present rest angle, the product of each multiplier and the largest `rigid`.
A stored pose name a group no longer declares is ignored by motion resolution.

The enabled/tag/evaluated-expression rule is identical to image modifiers.
Tag and expression transitions, including tag expiry, change `motion.rev`;
the 3D clients smoothly blend the rest angle and scalar fields over 1.5 real
seconds. Frequency zero disables the spring and its static equilibrium offset;
particle propagation remains finite. States never change the mesh fingerprint,
`model_sig` or `model_rev`. State values apply after clothing gain.

World saves, moves between shared and world storage, and states ZIP
export/import preserve `bone_pose` (the pose names). Marketplace `states` installation and
plugin `on_load` code using `content_io.import_states_from_zip` use the same
validated import path; there is no separate state field whitelist for plugins.

All T-pose views and animal mesh-input renders use neutral outfit signatures
and `apply_state_modifiers=False`. Generation, uploads, finished-job retrieval,
Improvements and model selection reject retired `<sig>-s<fp>` forks. Cache GC
removes these files and their tiers, textures, raw and prerig derivatives.
A character whose only mesh is such a fork has no usable model until a neutral
model is available. The default-pose picture is keyed by the outfit alone as
well and shows no state; its former `<sig>-p<fp>` files are retired forks like
`-s`. Expressions are made without states, too. The image modifiers of
chat, profile and gallery images continue to apply.


### Extension motion calibration: spill, static pull and character sliders

`spill_max_deg` is finite in [0,180], defaulting server-side to the group's
`sag_max_deg` when omitted; every resolved payload carries a number. Lying paired
spill is `spill*spill_max_deg*f_in` degrees, independent of the force sag limit.
For sag 5, spill maximum 30, spill .5 and f_in=1, the outward target is 15 degrees.
`head_sag` is finite in [0,1], default 1: **vertical static pull when not upright**.
After force sag limits, let d be the static force displacement and U the anchor's
bind-pose body up in the current world frame. Replace only that displacement by
`d + (head_sag-1)*(d·U)*U`. Flatten and spill are applied subsequently;
front/back and lateral force components, rest pose and dynamics remain unchanged.
Final length rendering preserves this post-limit static target even with squash [1,1].

Per-character `model3d_opts.extension_motion[group]` stores `bounce` and `weight`
next to raw overrides. Both are finite in [.5,1.5], default 1. Resolution order:
package → world → attribute profile → raw character overrides → bounce/weight →
clothing → state. The provisional mapping is a **calibration point**:
bounce b multiplies gain (clamp 1) and max_deg by b, and freq_hz and zeta by
`b^-0.5`; weight w multiplies gravity, sag_max_deg, spill_max_deg, flatten and stretch (both clamp 1)
and translate (clamp 1) by w. Angle limits remain capped at 180 degrees.
For raw gain .6, max 20, frequency 4, zeta .5, gravity 2, sag 5, spill maximum 30,
flatten .5 and translate .6, b=1.25/w=.8 yield .75, 25, 3.577708764,
.4472135955, 1.6, 4, 24, .4 and .48 respectively before clothing/state.
The client consumes these effective numbers without applying the sliders again.

The character Extension bones editor shows Bounce and Weight sliders with
range .5..1.5, step .05 and value labels. Raw fields are under collapsed Advanced;
Save/Revert/Reset retain draft semantics. Bounce uses the motion preview hint;
Weight, spill_max_deg, head_sag, stretch, spread and flatten_floor use Tilt. World overrides expose the raw
fields but do not accept character sliders. Motion changes leave mesh fingerprints
unchanged. Editor defaults precede raw character overrides and sliders.

### Bind-relative calibration and state extent

Setup and character Advanced expose `stretch`, `spread` and `flatten_floor` with Tilt
hints. Attribute profiles may multiply both fields. Weight additionally maps
`stretch -> min(1,stretch*w)` (and `flatten -> min(1,flatten*w)`).
The admin Tilt follows its sliders at at most 120 degrees per real second,
including simultaneous forward/sideways movement.

For anchor turns faster than 360 degrees/s, every spring substep bounds both
the dynamic deviation increment and its magnitude. With static lever length r
and the link's immutable bind share `share_j`,
`B=r*sin(min(pi/2,max_deg*share_j*pi/180))`: increment <= `B*min(1,120*h)`,
magnitude <= B. On a cap hit velocity follows the target; non-finite spring
results reset to the current substep target. The existing soft angular limit
still bounds rendered deviation around the static target. A one-frame 90-degree
jump stays within the whole-chain budget `max_deg*1.05`, with each link limited
by its allocated `max_deg*share_j`; normal motion retains exact propagation.
Gaps, reset and LOD transitions clear anchor history with particle history.

A declared pose (`rigs[].poses.<id>`) additionally accepts optional `length` and `girth`,
each finite in [.5,2], default multiplier 1. Active states multiply these fields
(e.g. length 1.5*.5=.75, girth .8*1.5=1.2), preserving sparse storage and
ZIP import/export. Effective products blend with smoothstep over 1.5 real
seconds, including interrupted transitions and far LOD, like `rest_deg`.
They scale the immutable lever and both perpendicular directions respectively
on top of the static/dynamic deformation; they do not change volume compensation.
State editor hints are `live`. Resolved payloads always include numeric
`stretch`, `spread`, `flatten_floor`, `length` and `girth`; all five affect only motion
revision, leaving mesh fingerprints unchanged.

### Independent rig templates and rest-angle straightening

A slot's `rigs[].templates` optionally selects templates independently of package
`apply_to`: a non-empty name list, `"*"`, or `{feature: humanoid}` uses the same
selector semantics. When present, it replaces the slot/package applicability
for this rig only. `rigs[].applies_to` remains the condition map and still filters
profile fields and stored slot attributes (case-insensitive AND conditions).
Without `rigs[].templates`, existing package and slot applicability remains.
This never activates the owning slot's prompt fragments, attribute editor,
coverage, silhouette or clothing topology on additional templates. Motion
attribute profiles and item coverage are taken only from active slots.
`rigs[].apply_to` is rejected to keep template selectors and conditions unambiguous.

```yaml
rigs:
  - # Add these keys to an existing declaration with id/op/chains/params.
    templates: [example-template]
    applies_to: {gender: [female]}
    straighten_deg: 60
    freetext_clothing_gain: 0.25
```

`straighten_deg` is finite in [0,180], default 0 (off). For each non-root
chain link, reduce the bind relative bend by `smoothstep(clamp(abs(rest_effective)
/ straighten_deg,0,1))`, using the same 1.5-second rest transition. At zero rest,
bends remain unchanged. At or above the threshold every link points along its
parent. With two 20-degree joints, rest 90/threshold 60 leaves 0 degrees; rest
30 leaves 10 degrees per joint; threshold 0 leaves 20 degrees. Negative rest
uses the same absolute fraction. Changing the threshold (including enabling,
disabling and interrupted transitions) blends the derived straightening amount
over 1.5 seconds, so a threshold passing through zero cannot cause a snap. Rest rotation is still root-only; bind front
and pureWorld scale isolation remain unchanged. Paired one-link groups have
no non-root links and are unaffected. Straightening is geometric, independent
of imported bone axes, and uses the next head or terminal weighted centroid.

Both `straighten_deg` and `freetext_clothing_gain` are package physics defaults,
world `extension_motion.groups` overrides and character Advanced overrides
in `model3d_opts.extension_motion`. Both are included in effective motion payloads
and `motion.rev`, excluded from mesh fingerprints and declared state poses. Preview
hints are `live` for straightening and `motion` for free-text clothing gain.
Non-empty free text without resolved item pieces supplies clothing factor k
from `freetext_clothing_gain`; blank text supplies k=1. Item pieces override
this fallback. Temporary NPCs use the same normalize → extension → LOD pipeline,
rebuild route and Improvements batch; the 3D panel shows Extension bones whenever
resolved groups exist, independently of inventory/outfit-system features.

### Rig controls

A rig may declare `controls`, a non-empty list of unique names from
`extension_rig.MOTION_FIELDS` plus `bounce` and `weight`. Omitting it allows
all controls. Invalid names, duplicates and empty lists reject the rig.
This declaration does not affect the mesh fingerprint.

The character toolbar, motion editors and States editor show only declared
controls. Explicit declarations show character motion fields directly;
otherwise they remain under Advanced. Declared pose fields map `freq`
to `freq_hz`, `rest_deg` to `rest_max_deg`, and other names to themselves.
World and character overrides reject excluded fields for known groups, and a
declared pose that sets one rejects the rig. At runtime, excluded stored overrides
are ignored, so a changed declaration takes effect without rewriting stored data.

### Procedural mesh parts

A slot may declare `mesh_part` to select a separate mesh-input variant. The
switch remains an ordinary body-editor attribute; the core uses generic slot
and rig identifiers only.

```yaml
body_slots:
  - id: example_slot
    attributes:
      switch: {type: select, options: ["off", "on"]}
      size: {type: select, options: [small, large]}
    mesh_part:
      switch: switch
      tpose_prompt: "flat {size} slot"
      lora_patterns: ["*example*"]
      rigs:
        example_part:
          params: {radius: 0.02}
          attribute_params:
            size_factor: {attribute: size, values: {small: 1.0, large: 1.5}}
    rigs:
      - id: example_part
        op: appendage_chain
        chains:
          - - {bone: ExamplePart, parent: Hips}
            - {bone: ExampleTip, parent: ExamplePart}
        rigid_tail: 1
        params: {} # Supply the normal appendage_chain parameters for switch off.
      - id: example_pods
        op: attached_part_bone
        applies_to: {attributes.switch: ["on"]}
        chains: [[{bone: ExamplePods, parent: Hips}]]
```

`mesh_part.switch` must name a declared select with the string option `"on"`.
`rigs` maps rig IDs from the same slot to `params` and `attribute_params`.
Each attribute parameter names a declared attribute and maps a subset of its
options to finite numbers (booleans are rejected). Unmapped attribute values
leave the operation default in place. `tpose_prompt` is optional; when given
it is a non-empty string with the usual fragment placeholders, and without it
the mesh input names nothing for the active part (Ruling A74a). The full-body
reference (occasion `base_reference`) never names the slot's
own texts, switch on or off (Ruling A93b); `reference_prompt` (optional, non-empty,
the usual placeholders — a missing value drops it) says what the region shows there
instead while the slot is uncovered — or a mapping `{by: <attribute>, values: {<option>: text}, default: text}`
that picks the text by the slot's value of that attribute, the default (optional) for any other (Ruling A101) —
and `reference_negative` (optional, non-empty,
plain text) joins those renders' negative while it is uncovered (Ruling A95).
Both texts can differ per image model (Ruling A103): `reference_prompt` as a mapping (its `by`/`values`
may be left out for one plain `default` text) and `reference_negative` as `{default: text}` take an optional
`backends` list, e.g.

```yaml
reference_prompt:
  by: type
  values: {a: "slot text a", b: "slot text b"}
  backends:
    - match: "*model-x*"          # case-insensitive glob over the rendering backend's name AND its model id
      values: {a: "slot text a for model x"}
      default: "slot text for model x when the value is unset"
reference_negative:
  default: "region detail"
  backends:
    - {match: "*model-x*", default: "other region detail"}
```

The first entry whose `match` fits the backend that actually renders wins; without one the base text applies
exactly as before. Inside an entry a value it does not name falls back to the base's text for that value, then to
the entry's `default`, then to the base's `default`. An entry needs `match` and at least one of `values` /
`default`; `values` only where the base has `by`, never on the negative. Because the backend is resolved after
the prompt is built, the full-body reference sends every combination of entries along (payload
`backend_variants`, `full_body_reference.backend_variants`) and the image service picks the one for the
resolved backend at the same point it picks `prompt_by_family` (`service.apply_backend_variant`) — also on a
routing re-run on the next chain entry; the stored prompt is the one sent. The tile's preview shows the base text.
`lora_patterns` is an optional list of
non-empty glob strings; matching is case insensitive for active exposed mesh
inputs. Operation-specific parameters are validated at execution. Old singular
rig and size declarations are rejected. A malformed declaration rejects the package.

When the slot applies, its stored switch equals `"on"` and the mesh was rendered
for the part, each declared group keeps its ID and chains. "Rendered for the
part" means the stored model's `mesh_variant` carries the slot token
`|mesh:<package>.<slot>=on` — which it only does when the slot was exposed in
that model's outfit (without a stored model, the worn outfit decides the same
way). A base body is rendered unclothed, so its record carries the token of its
front image, never the worn outfit's; an older base record without one takes the
token from that front's sidecar while the front is still the image the model was
built from, and otherwise none (Ruling A49). The base body builds the part; an
outfit model built on it that covers the slot is rebuilt from the clean
source without it, and inherits no collision capsule of a group it does not
carry. Otherwise the switch reads `"off"` for every rig condition: no part op
and no group conditioned on `attributes.<switch>: ["on"]` is built over
clothing or over anatomy the generator drew itself. An `appendage_chain` becomes `attached_part`; other
operations keep their op. Parameters combine the declared rig parameters and
mapped attribute values. Build versions are tracked per part operation in the
mesh fingerprint. `inset_part` permits empty chains and produces no motion group.

**What the part looks like belongs to the package**: the slot key `part_shapes`, one entry per `mesh_part` rig whose
operation is `attached_part` or `inset_part`:

```yaml
part_shapes:
  <rig id>: {build: 1, params: {length: 0.12, pods: {down: 0.02}}}
```

`params` are settings of the Blender operation (the full list with neutral values is `DEFAULTS` / `ITEMS` in
`app/blender/scripts/attached_part.py` and `inset_part.py`); they lie UNDER the rig's own `params` and attribute
values, merged key by key (lists are replaced whole). Raise `build` (a whole number from 1) with every change of the
numbers: from 2 on it is part of the mesh fingerprint, so every stored model that carries the part is built again. The
core has no shape of its own. For a part without a declared shape (a package older than this key) a stored model that
carries it is refused untouched, with the reason; any other model is published without the part and is due again once
the package declares it. A malformed entry is logged and dropped, the slot stays.
Attribute declarations may use `applies_to`, with profile fields or
`attributes.<key>` mapped to non-empty scalar lists, using the same condition
syntax as rig declarations; for this visibility check `null` also matches an empty
value (rig conditions keep empty and null apart). The editor updates visibility
as values change; hidden values remain stored and available to prompts.

The companion
`attached_part_bone` accepts only one-link chains and empty parameters. The Blender builder creates the swept part and optional pods as a second skinned
mesh with its own baked material. The companion carries the pods; without it
they follow the anchor bone. Other rig operations keep their existing rules.

Only mesh-input occasions `tpose` and `tpose_view` replace an exposed slot's
fragment with `tpose_prompt` (or drop it when the slot declares none) and
suppress its slot LoRAs. Covered slots, ordinary
expressions, outfit previews and pose references retain their normal behavior.
The main render and enabled extra views share the mesh variant. Changing the
switch schedules missing T-pose inputs followed by the missing mesh, regardless
of the character's automatic-generation option. Generation runs outside profile
locks; disabled media is logged. Busy mesh lanes are retried while the requested
signature remains current. Main and extra-view prompts share a captured slot
profile, so a later switch edit cannot poison an earlier variant’s reference.

`model_refs.current_outfit_state` is the mesh-input signature. Exposed active
slots append sorted `|mesh:<package>.<slot>=on` tokens before hashing. Ordinary
outfit/expression/pose keys remain unchanged. Reference and mesh manifests store
`mesh_variant` so GC can validate either cached variant after switching back.
Nearest-model fallback requires the same variant. Stored extension metadata
records `group_ops` and both part operations’ `group_params`; both operations expose
status and reason in the model panel's Part row. Only `attached_part` exposes
`protrusion_mm` and a protrusion warning. Built parts are green;
a protrusion above `protrusion_warn_mm` (default 12 mm) is yellow; failures show
the reason in red. The builder measures protrusion on the body before flattening and reports it even
when the flattening hides it. Publication continues after a failed part
build: the clean body and other successful extensions are published, with the
failure reason retained in the part group metrics.


The staged prerig passes through `attached_part`, then `inset_part`, then
`extension_bones` for ordinary groups and the humanoid validator. Companion
groups are only passed to `attached_part`. Attached part nodes carry
`extras.attached_part` equal to their group ID. An inset part replaces body
faces with a subdivided, displaced skin patch welded into the body; its second
material carries the same marker in its extras. Before the patch is cut, the
skin the mesher modelled in the region is levelled onto the surface around it,
the way a `pair_tip` part levels its source (`level`: `enabled`, the fit's
`sigma` and `tukey` width, the `wall_rise` that ends the region beside the
midline, the `depth` [below, above] that still counts as the region's skin, and
the `relax` steps that spread levelled folds, the `min_half_width` under which
the channel between the legs is too narrow to build on — the part ends a fade
before it, while the levelling runs on down the channel to where the legs close
over its midline — and the depth `under` the surface beyond which skin left
beneath fades out instead of being lifted; defaults and the measurements
behind them in `inset_part.py`). The record carries `source_smooth` and
`source_level` (`bump_mm` [before, after] above the fitted surface, like the
tip's; `angle_deg` shows where the levelled region ends, `part_end_s` where a
shortened part ends). Since build 7 the group metrics also carry the pocket's `opening` (centre and
inward axis, glTF bind space) that a `regions` entry with `from_rig` reads ("Optional `regions` declaration
(channels)" above). Since build 8 the part's skin weights follow the `pelvis` rule (Ruling A117): `bone` (default
`Hips`) carries at least `share` of each part vertex's weight (0 = off, the interpolated body weights stay), blended
by a smoothstep over a band around the welded border that reaches `ring` × the part's deepest border distance
inwards and `spread` × that distance outwards along the surrounding skin (other groups shrink in proportion; skin
past the band and vertices already above the floor keep their weights). Without it the region rides the thighs and
turns away with them when the hips flex; the record carries `pelvis` (resolved bone, band in metres, vertices
raised). Faces the levelling turned over are mended, slivers of
the levelled skin are flipped, and slivers of the displaced patch are flipped
or collapsed before it is placed. Body meshes remain first, and
face texture preservation checks ignore marked nodes and material primitives.
LOD decimates the joined inset body as one mesh, retaining its second material
and baked texture. Each failed part operation keeps its incoming body, including
any preceding successful part, and records the group failure independently.

`pods.ellipsoids: []` omits the pods; `ridges: []` omits the ridges.
The operation accepts one nonempty chain of at least two links and at most one
single-link companion per request. Bone names and parents come from `chains`;
base names accept the Mixamo prefix. The final link carries the tip rigidly.
The body needs metre coordinates, front -Y/up +Z, a skinned mesh, a UV map and
an embedded basecolor texture. Missing anchors or unusable texture patches
produce a failed group rather than an inferred attachment.

`mesh_part.rigs.<id>.params` accepts the following defaults. Lengths are **metres**,
except `protrusion_warn_mm` (millimetres) and the reported `skin_patch_cm`.
Nested mappings can override individual keys; unknown keys at any depth,
nonfinite numbers, booleans as numbers and invalid intervals are rejected.
`size_factor` is supplied by the declaration's size table. Length/radius scale
by that factor; pod dimensions scale by `(1 + .55*(size_factor-1))*pod_scale`.
The pods hang plumb from the root: `down` (scaled) runs along world down and
`back` (metres, like each ellipsoid's `back`) along world back (+Y), not along
the skin normal. With the defaults the union's top (the last ellipsoid: `down`
-.008, z radius .016) sits at the root's height, so the part leaves the body at
the pods' upper front (Ruling A65).
Ridge radii `r0`/`r1` are metres. `tip_offset` is a fraction subtracted from
`tip_start`, and relief terms are `[amplitude, frequency, angular_phase, offset]`.
The underside ridge (phase pi) starts at `t0` .5 and the web (`pod_web`: the sweep-pods
union radius `k_tip_pods + blend*s*w^2(3-2w)`, `w = 1 - t/until`) reaches to `until` .55: with
`t0` .1 and `until` .4 the ridge ran through the junction with the pouch and the web ended
where the hanging sweep lies on the pouch, and a lifted chain turned both into a crest on the
midline that shaded as a dark vertical band (Ruling A88).

```yaml
anchor_bone: Hips
anchor_drop: 0.09
root_sink: 0.006
length: 0.095
radius: 0.0165
bend: [[0.85, 0.5, 0.38], [0.25, 0.97, 0.7]] # front, down, length fraction
inner_extension: 0.015
base_fraction: 0.15
girth_max: 1.0
tip_start: 0.728
tip_rim: 0.012
tip_girth: 1.05
first_link_start: 0.1
relief:
  amplitude: 0.00035
  terms: [[0.6, 3.1, 2, 0], [0.4, 7.3, -3, 1.3]]
  start: 0.1
  rise: 0.06
  end_offset: 0.02
  fall: 0.05
ridges:
  - {t0: 0.12, tip_offset: 0.04, phase: 0.45, wobble: 0.25, freq: 1.4, offset: 0.5, r0: 0.0015, r1: 0.0008}
  - {t0: 0.2, tip_offset: 0.08, phase: -0.6, wobble: 0.2, freq: 1.1, offset: 2.1, r0: 0.0012, r1: 0.0007}
  - {t0: 0.5, tip_offset: 0.02, phase: 3.141592653589793, wobble: 0.03, freq: 1, offset: 0, r0: 0.0007, r1: 0.0005}
ridge_blend: 0.0018
pod_scale: 1.2
pods:
  down: 0.024   # x pod scale: the union's top sits at the root's height
  back: 0.010
  blend: 0.008
  ellipsoids:
    - {lateral: 0.012, down: 0.006, back: 0, radii: [0.014, 0.011, 0.024]}
    - {lateral: -0.012, down: 0.002, back: 0, radii: [0.014, 0.011, 0.024]}
    - {lateral: 0, down: 0.012, back: 0, radii: [0.016, 0.0095, 0.013]}
    - {lateral: 0, down: -0.008, back: 0.006, radii: [0.016, 0.012, 0.016]}
pod_web: {blend: 0.016, until: 0.55} # sweep-pods blend radius near the root (blend scales with size_factor)
pod_link: 0.7
pod_link_distance: 0.03
k_tip_pods: 0.004
k_body: 0.016
body_window: {radius: 0.03, fall: 0.02, recede: 2} # radius and fall scale with size_factor
skin_sink: 0.0008
hidden_band: {lateral: 0.025, above: -0.02, radius: 0.045, depth: 0.006}
flatten: {lateral: 0.055, down: 0.035, below: 0.065, above: 0.01, front: 0.03, normal_front: 0.2, iterations: 150, wall_reach: 0.03, blend: 10}
reweight: {from: 0.045, to: 0.095}
tone: {shaft: [0.9, 0.83, 0.8], tip: [1.04, 0.84, 0.82]}
border_lift: 0.010
seam: {tuck: 0.0004, band: 0.006, normal_band: 0.012}
texture: {bake: 1024, patch_max: 256, flood: 0.07, blur: 9}
voxel: 0.0014
smooth: {iterations: 2, factor: 0.5}
decimate: 0.3
protrusion_warn_mm: 12
```

`bend` defines the two quadratic Bezier control legs. The sweep radius is constant
(1) up to `tip_start`; an optional base flare `girth_max/(1+w(girth_max-1))`,
`w=t/base_fraction`, widens the root (1.0 = straight). At `tip_start` a short rim
steps smoothly up to `tip_girth` over `tip_rim` of the length, then the rounded cap
uses `tip_girth*(1-u**2.4)**.55`.
Flattening relaxes the front window and moves coincident seam copies together,
only inward. The displacement is then averaged with its neighbours' `blend` times
over the skin within `wall_reach` of the window (held at zero beyond): each window
vertex had moved along its own normal and its neighbours outside the window not at
all, and on a coarse body the window's edge became a serrated line of creases, lit
like a torn edge under the part (Ruling A65e). A double-walled body's inner wall
within `wall_reach` moves with the skin point in front of it (a ray against the
wall's normal): flattened deeper than the wall, the skin lay behind it, the
outer-skin test dropped it as an inner wall, and a client that draws front faces
only looked into the hollow body. Radial reweighting transfers only `*UpLeg` weights to the anchor.
The body union is confined to `body_window`: beyond `radius + fall` the body field
sinks `recede` metres per metre of distance into the body, so where the part merely
touches skin there (a pod on a thigh or in a fold) it keeps its own closed surface
instead of a cut edge that a pose pulls open (Ruling A65c). The hidden band retains
up to `depth` under the skin. An open border loop besides the attachment's (the one
passing closest to the root) whose vertices mostly lie in the outer half of the fall
(blend radius under `k_body / 2`) and not deep in the body (median skin distance
above two voxels under the skin) is a hole, cut where the union no longer forms a
fillet: the build runs the surface net again with the body field sunk within
`k_body` of that loop's vertices, up to three times. A pod rising out of the skin
nearer the root keeps its fillet loop. The fillet settles on the skin sunk `skin_sink` deep, so it
leaves the skin nearly tangent instead of rising steeply out of it (Ruling A65b).
After smoothing and decimation the seam pass lands the fillet share and the strip
within `seam.band` (along the mesh) of every open border onto the skin: a vertex
standing `h` above the landing level `seam.tuck` under the skin moves down by
`h * max(s(1 - h/band), strip) * share` (`s` the smoothstep, `share` the larger of the
fillet share and the strip), so an open border ends `tuck` under the skin and the
profile meets it tangentially; a border edge in a fold is landed twice more against
the nearest skin. A border vertex beside its nearest skin face rather than over it
(the offset more than 60 degrees off the face normal: the nearest point lies on the
rim a left-out inner wall or crease leaves, often centimetres away) is judged by six
axis rays' crossings of the outer skin (`OuterSkin.inside_beside`, which a check
uses too): inside it stays, outside it lands on the nearest skin point. Landing it
along that face's normal walked it through the body (Ruling A65e). An edge standing on the skin showed as a dark serrated line
(Ruling A65c). The seam
smoke (`scripts/smoke_attached_part_seam.py`) derives the remaining crease by hand.
Its normals turn to the body's interpolated corner normals over `seam.normal_band`,
and by the same share its baked texels take the body's texel at the nearest
outer-skin point (two extra EMIT bakes: share and position per texel). The share
is scaled by `s(clamp(2 (n . nb), 0, 1))` (`n` the part's own normal, `nb` the
body's): only skin the part grows out of lends its normal. In a fold the nearest
skin is the opposite wall facing the part, and its normal turned the part's
underside inside out (Ruling A65d). The pods' midline ridge (`pods.folds.raphe`,
`raphe_width` 0.005, both x pod scale) rises at most 4.9 degrees; at 0.0018 (13.4 degrees) it shaded as a thin line.
The fillet's weights are the nearest body polygon's corner weights, interpolated by
inverse distance (the nearest vertex alone stepped along the seam). Every open border
and its strip take them too (share `max(fillet share, strip)`), `*UpLeg` included: on
the part's own weights a border rose up to 4 mm off the skin when the chain lifted.
The part's faces wind counter-clockwise seen from outside, so its normals face out.
Texture detail comes from the body's UV island at its original texel scale;
the tip uses a blurred patch. Vertex colours are converted from sRGB to linear
before a one-sample Cycles CPU emission bake (margin 8), then a Principled
material uses the single baked atlas at roughness .55.

Per-group metrics include `status`, `reason`, `size_factor`, `protrusion_mm`,
`flattened_vertices`, `reweighted_vertices`, `part_tris`, `skin_patch_px`,
`skin_patch_cm`, `tip_vertices`, `border_vertices`, `seam_opposed_normals` (seam
vertices whose normal share an opposite skin wall reduced), and `seam_vertices` (moved onto the
skin by the seam pass), `hole_border_vertices` (border vertices of holes the build
closed), `hole_border_vertices_left`, `inner_wall_moved` (inner-wall vertices moved
with the window) and `window_skin_lost` (skin faces around the window the outer-skin
test would take for an inner wall after flattening; 0 when the walls stay apart). It is a
diagnostic only: skin and inner wall are classified once on the body as delivered and the
skin field keeps that classification after the flatten. Classified again, a wall the
flattened skin passed read as skin; facing the hollow above a sweep hanging below the
body, it put the sweep's middle "inside" and the union cut a gash across it (Ruling A98). Geometry metrics use the
final reduced mesh. `protrusion_mm` tells whether the generated body still carries a
part: how far anything on the midline 2–16 cm below the anchor reaches in front of the
belly line 6–12 cm above it, measured on the original body before flattening. A drawn
part measured +40 mm, a part-less body with a soft rounding 0 mm (it stays behind the line).

### Rigid chain tails

`rigs[].rigid_tail` is a declaration-only integer, default 0, satisfying
`0 <= rigid_tail < len(chain)` for every chain. It is transported in motion
payloads and excluded from mesh fingerprints and editable motion fields.
The last N links follow their parent's deformed position and rotation while
keeping their own bind size: they inherit no extension scale and receive no
independent sag, swing, straightening or state length/girth. At least the root
remains driven. For two unit links, parent length 1.5 moves the rigid tip head
1.5 units from the parent head while the tip's own axes remain unit length.
Removing the group or disposing motion restores the original bind transforms.


Packages with per-character derived state register reset handlers in `on_load`
using `app.core.character_reset.register_reset_store`. See
[Character reset stores](skill-core-api.md#character-reset-stores) for scopes,
transaction ownership, failure reporting and queued-work requirements.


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

`streaming.turn_tools(tools, facts, rp_first=...)` returns `(offered, hidden)`:
a list preserving input order and a tool-name-to-reason dictionary. It first
applies `decision_tools` (in-person suppression when a respond partner is
present), then pose-setter exclusion in rp_first, inactive `cleared_by` flag
exclusion, then each package availability hook. `inactive_clearing_tools`
reads flag declarations generically; a clearing verb stays available if any
state it clears is active. Existing `decision_tools` mapping callers keep
receiving mappings; list callers receive lists. The core names no skill.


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

`hooks.register_provider(capability, fn, owner="<package id>", multiple=True)`
registers an independent contributor, idempotent per capability and owner.
`hooks.get_providers(capability)` returns all contributors in registration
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
