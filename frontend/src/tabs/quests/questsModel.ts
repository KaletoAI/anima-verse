/**
 * The pure model of the Quests tab: the template draft the editor works on, its conversion from and to the
 * server row, and small helpers the form needs. No components and no imports but types (the node test
 * `questsModel.test.mjs` loads this file on its own).
 *
 * Shapes follow the plan decisions: an expression is D7 (`{}` = always true, a leaf `{type, params}`, or one of
 * `all` / `any` / `not`); a step is D8; issue paths are D7 (dot-joined, 0-based indices).
 */

export type RoleKind = 'character' | 'location' | 'room' | 'item'
export interface Role { key: string; kind: RoleKind; description: string }
// eslint-disable-next-line @typescript-eslint/no-empty-object-type -- `{}` IS the "always true" expression (D7)
export type Expr = {} | { type: string; params: Record<string, unknown> } | { all: Expr[] } | { any: Expr[] } | { not: Expr }
export interface EffectEntry { key: string; type: string; params: Record<string, unknown>; permanent: boolean }
export interface RoleNote { role: string; text: string }
export interface Step { id: string; text: string; hint: string; condition: Expr; on_done: EffectEntry[]; role_notes: RoleNote[] }
export type TemplateFilter = 'library' | 'generated' | 'all'

export interface LanguageOption { value: string; label: string; label_de?: string }
export const DEFAULT_TEXT_LANGUAGES: readonly LanguageOption[] = [
  { value: 'de', label: 'German', label_de: 'Deutsch' },
  { value: 'en', label: 'English', label_de: 'Englisch' },
]

export interface TextTranslation {
  title?: string
  summary?: string
  locked_text?: string
  steps?: Record<string, string>
}
export type TranslationsMap = Record<string, TextTranslation>

export function generatedParam(f: TemplateFilter): '0' | '1' | 'all' {
  if (f === 'generated') return '1'
  if (f === 'all') return 'all'
  return '0'
}

export const ORIGIN_LABELS: Record<string, string> = { auto: 'Auto', story: 'Story', import: 'Imported' }

export interface TemplateDraft {
  id: string; revision: number; readonly origin: string; readonly kept: boolean
  title: string; summary: string; gm_notes: string
  giver_role: string
  state: 'draft' | 'ready'; roles: Role[]; setup_effects: EffectEntry[]; steps: Step[]; rewards: EffectEntry[]
  start_condition: Expr
  prerequisites: { condition: Expr; locked_text: string }; time_limit_h: number
  /** Stage 5: how the quest repeats (cooldown in game hours) and the roles pinned to one exact entity. */
  repeat_mode: 'manual' | 'once' | 'cooldown'; repeat_cooldown_h: number
  dependencies: { role: string; binding: Record<string, unknown> }[]
  translations: TranslationsMap
}
export interface Issue { path: string; code: string; message: string }

/** One parameter of a catalog type (D5: the config_schema field vocabulary plus `key`). */
export interface ParamSpec {
  key: string
  type: 'str' | 'text' | 'int' | 'float' | 'bool' | 'select' | 'role' | 'target' | string
  label?: string
  description?: string
  default?: unknown
  min?: number
  max?: number
  step?: number
  choices?: string[]
  choice_labels?: string[]
  required?: boolean
  role_kinds?: RoleKind[]
  object_kinds?: string[]
  placeholders?: boolean
  avatar_default?: boolean
}
/** A public type descriptor of `GET /quests/catalog`. */
export interface CatalogType {
  id: string
  kind: 'condition' | 'prerequisite' | 'effect' | string
  label: string
  description: string
  params: ParamSpec[]
  signals?: string[]
  object_kind?: string
  object_kind_when?: [string, string][]
  needs_open_run?: boolean
  step_only?: boolean
}
export interface Catalog {
  conditions: CatalogType[]
  prerequisites: CatalogType[]
  effects: CatalogType[]
  role_kinds: RoleKind[]
}

export const ROLE_KINDS: RoleKind[] = ['character', 'location', 'room', 'item']
const SECONDS_PER_HOUR = 3600

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** A deep copy of a JSON value (an expression), so a draft never shares objects with the row it came from. */
function copyExpr(value: unknown): Expr {
  return isObject(value) ? (JSON.parse(JSON.stringify(value)) as Expr) : {}
}

function copyParams(value: unknown): Record<string, unknown> {
  return isObject(value) ? (JSON.parse(JSON.stringify(value)) as Record<string, unknown>) : {}
}

function readEffects(raw: unknown): EffectEntry[] {
  if (!Array.isArray(raw)) return []
  return raw.map((entry) => {
    if (!isObject(entry)) return { key: '', type: '', params: {}, permanent: false }
    return {
      key: str(entry.key),
      type: str(entry.type),
      params: copyParams(entry.params),
      permanent: entry.permanent === true,
    }
  })
}

function readRoleNotes(raw: unknown): RoleNote[] {
  if (!Array.isArray(raw)) return []
  return raw.map((entry) => {
    if (!isObject(entry)) return { role: '', text: '' }
    return { role: str(entry.role), text: str(entry.text) }
  })
}

function writeEffect(e: EffectEntry): Record<string, unknown> {
  const out: Record<string, unknown> = { key: e.key, type: e.type, params: copyParams(e.params) }
  if (e.permanent === true) out.permanent = true
  return out
}

/** Normalized deep copy of `translations`, omitting empty strings, unknown step ids (when `allowedStepIds` is passed),
 *  empty `steps` maps and empty language entries. */
export function cleanTranslations(raw: unknown, allowedStepIds?: ReadonlySet<string>): TranslationsMap {
  if (!isObject(raw)) return {}
  const out: TranslationsMap = {}
  for (const [code, entry] of Object.entries(raw)) {
    if (!code || !isObject(entry)) continue
    const next: TextTranslation = {}
    for (const key of ['title', 'summary', 'locked_text'] as const) {
      const val = entry[key]
      if (typeof val === 'string' && val !== '') next[key] = val
    }
    if (isObject(entry.steps)) {
      const steps: Record<string, string> = {}
      for (const [sid, val] of Object.entries(entry.steps)) {
        if (!sid || (allowedStepIds && !allowedStepIds.has(sid))) continue
        if (typeof val === 'string' && val !== '') steps[sid] = val
      }
      if (Object.keys(steps).length > 0) next.steps = steps
    }
    if (Object.keys(next).length > 0) out[code] = next
  }
  return out
}

/** Update `translations[lang][field]` on `draft` (emptying drops the key, and the language entry once empty). */
export function setTranslationField(
  draft: TemplateDraft,
  lang: string,
  field: 'title' | 'summary' | 'locked_text',
  value: string,
): TemplateDraft {
  if (!lang) return draft
  const cur = draft.translations[lang] || {}
  const nextLang: TextTranslation = { ...cur, [field]: value }
  if (cur.steps) nextLang.steps = { ...cur.steps }
  return {
    ...draft,
    translations: cleanTranslations({ ...draft.translations, [lang]: nextLang }),
  }
}

/** Update `translations[lang].steps[stepId]` on `draft` (emptying drops the step key). */
export function setStepTranslation(
  draft: TemplateDraft,
  lang: string,
  stepId: string,
  value: string,
): TemplateDraft {
  if (!lang || !stepId) return draft
  const cur = draft.translations[lang] || {}
  const nextSteps: Record<string, string> = { ...(cur.steps || {}), [stepId]: value }
  return {
    ...draft,
    translations: cleanTranslations({ ...draft.translations, [lang]: { ...cur, steps: nextSteps } }),
  }
}

/** Remove the step at `index` and drop any step translations whose id no remaining step carries. */
export function removeStep(draft: TemplateDraft, index: number): TemplateDraft {
  if (index < 0 || index >= draft.steps.length) return draft
  const steps = draft.steps.filter((_, j) => j !== index)
  const stepIds = new Set(steps.map((s) => s.id).filter(Boolean))
  return {
    ...draft,
    steps,
    translations: cleanTranslations(draft.translations, stepIds),
  }
}

/** Rename the id of the step at `index` and carry its translated step texts to `nextId` (dropping them if blank). */
export function renameStepId(draft: TemplateDraft, index: number, nextId: string): TemplateDraft {
  if (index < 0 || index >= draft.steps.length) return draft
  const oldId = draft.steps[index].id
  const steps = draft.steps.map((s, j) => (j === index ? { ...s, id: nextId } : s))
  const stepIds = new Set(steps.map((s) => s.id).filter(Boolean))
  if (!oldId || oldId === nextId || steps.some((s) => s.id === oldId)) {
    return { ...draft, steps, translations: cleanTranslations(draft.translations, stepIds) }
  }
  const raw: Record<string, unknown> = {}
  for (const [code, entry] of Object.entries(draft.translations)) {
    if (!entry.steps || !(oldId in entry.steps)) {
      raw[code] = entry
      continue
    }
    const nextSteps: Record<string, string> = { ...entry.steps }
    const moved = nextSteps[oldId]
    delete nextSteps[oldId]
    if (nextId && !(nextId in nextSteps)) nextSteps[nextId] = moved
    raw[code] = { ...entry, steps: nextSteps }
  }
  return { ...draft, steps, translations: cleanTranslations(raw, stepIds) }
}

/** The editor draft of a template row (`GET /quests/templates/{id}`); `time_limit_s` becomes game hours. A row
 *  without an id (a new template) gets `id: ''` and revision 0. */
export function rowToDraft(row: unknown): TemplateDraft {
  const r = isObject(row) ? row : {}
  const roles = Array.isArray(r.roles) ? r.roles : []
  const steps = Array.isArray(r.steps) ? r.steps : []
  const prerequisites = isObject(r.prerequisites) ? r.prerequisites : {}
  const seconds = typeof r.time_limit_s === 'number' && Number.isFinite(r.time_limit_s) ? r.time_limit_s : 0
  const repeat = isObject(r.repeat) ? r.repeat : {}
  const repeatMode = repeat.mode === 'once' || repeat.mode === 'cooldown' ? repeat.mode : 'manual'
  const cooldown = typeof repeat.cooldown_s === 'number' && Number.isFinite(repeat.cooldown_s) ? repeat.cooldown_s : 0
  const deps = Array.isArray(r.dependencies) ? r.dependencies : []
  return {
    id: str(r.id),
    revision: typeof r.revision === 'number' ? r.revision : 0,
    origin: str(r.origin) || 'admin',
    kept: r.kept !== false,
    title: str(r.title),
    summary: str(r.summary),
    gm_notes: str(r.gm_notes),
    giver_role: str(r.giver_role),
    state: r.state === 'ready' ? 'ready' : 'draft',
    roles: roles.map((role) => {
      const o = isObject(role) ? role : {}
      return { key: str(o.key), kind: str(o.kind) as RoleKind, description: str(o.description) }
    }),
    setup_effects: readEffects(r.setup_effects),
    steps: steps.map((step) => {
      const o = isObject(step) ? step : {}
      return {
        id: str(o.id),
        text: str(o.text),
        hint: str(o.hint),
        condition: copyExpr(o.condition),
        on_done: readEffects(o.on_done),
        role_notes: readRoleNotes(o.role_notes),
      }
    }),
    rewards: readEffects(r.rewards),
    start_condition: copyExpr(r.start_condition),
    prerequisites: { condition: copyExpr(prerequisites.condition), locked_text: str(prerequisites.locked_text) },
    time_limit_h: seconds / SECONDS_PER_HOUR,
    repeat_mode: repeatMode,
    repeat_cooldown_h: cooldown / SECONDS_PER_HOUR,
    dependencies: deps.filter(isObject).map((d) => ({
      role: str(d.role), binding: isObject(d.binding) ? { ...d.binding } : {},
    })),
    translations: cleanTranslations(r.translations),
  }
}

/** The stored `repeat` of a draft: {} for manual, {mode: 'once'}, or the cooldown in whole game seconds. */
export function repeatOf(d: TemplateDraft): Record<string, unknown> {
  if (d.repeat_mode === 'once') return { mode: 'once' }
  if (d.repeat_mode === 'cooldown') {
    const h = Number.isFinite(d.repeat_cooldown_h) ? d.repeat_cooldown_h : 0
    return { mode: 'cooldown', cooldown_s: Math.max(0, Math.round(h * SECONDS_PER_HOUR)) }
  }
  return {}
}

/** The body fields of a draft (the editable template keys). `id` is the URL and `revision` travels as
 *  `base_revision`, so neither is part of it. Prerequisites without a condition and without a lock text are
 *  `{}`, as the server stores "no prerequisites". */
export function draftToRow(d: TemplateDraft): Record<string, unknown> {
  const prereqEmpty = isEmptyExpr(d.prerequisites.condition) && !d.prerequisites.locked_text
  const stepIds = new Set(d.steps.map((s) => s.id).filter(Boolean))
  return {
    title: d.title,
    summary: d.summary,
    gm_notes: d.gm_notes,
    giver_role: d.giver_role,
    roles: d.roles.map((r) => ({ key: r.key, kind: r.kind, description: r.description })),
    setup_effects: d.setup_effects.map(writeEffect),
    steps: d.steps.map((s) => {
      const step: Record<string, unknown> = { id: s.id, text: s.text, hint: s.hint, condition: copyExpr(s.condition) }
      if (s.on_done.length > 0) step.on_done = s.on_done.map(writeEffect)
      if (s.role_notes.length > 0) step.role_notes = s.role_notes.map((n) => ({ role: n.role, text: n.text }))
      return step
    }),
    rewards: d.rewards.map(writeEffect),
    start_condition: copyExpr(d.start_condition),
    prerequisites: prereqEmpty ? {} : { condition: copyExpr(d.prerequisites.condition), locked_text: d.prerequisites.locked_text },
    time_limit_s: Math.max(0, Math.round((Number.isFinite(d.time_limit_h) ? d.time_limit_h : 0) * SECONDS_PER_HOUR)),
    translations: cleanTranslations(d.translations, stepIds),
    repeat: repeatOf(d),
    dependencies: d.dependencies.map((x) => ({ role: x.role, binding: { ...x.binding } })),
    state: d.state,
  }
}

/** The issues at `path` or below it — a prefix match on whole path segments, so `steps.1` finds
 *  `steps.1.condition.params.item` but not `steps.10.text`. */
export function issuesAt(issues: Issue[], path: string): Issue[] {
  return issues.filter((i) => i.path === path || i.path.startsWith(path + '.'))
}

/** The first free step id of the form `s<n>`, counting from 1. */
export function newStepId(steps: Step[]): string {
  const taken = new Set(steps.map((s) => s.id))
  let n = 1
  while (taken.has('s' + n)) n += 1
  return 's' + n
}

/** The roles whose kind is one of `kinds`, in their order. */
export function rolesOfKinds(roles: Role[], kinds: RoleKind[]): Role[] {
  return roles.filter((r) => kinds.includes(r.kind))
}

/** True for `{}` (the always-true expression). */
export function isEmptyExpr(expr: Expr): boolean {
  return isObject(expr) && Object.keys(expr).length === 0
}

/** The default parameter values of a type: every spec entry that declares a `default`. */
export function defaultParams(type: CatalogType | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const p of type?.params || []) if (p.default !== undefined) out[p.key] = p.default
  return out
}

/** What a role picker holds while the admin chooses: the union of the D6 binding keys. */
export interface RolePick { name?: string; location_id?: string; room_id?: string; item_id?: string }

/** The keys of a role kind's binding (D6), in their order. */
const BINDING_KEYS: Record<RoleKind, (keyof RolePick)[]> = {
  character: ['name'],
  location: ['location_id'],
  room: ['location_id', 'room_id'],
  item: ['item_id'],
}

/** The D6 binding of a role of `kind` built from a picker's state — only the keys of that kind, and `null` while
 *  one of them is still empty (a room needs its location AND its room) or the kind is unknown. */
export function bindingFor(kind: RoleKind, pick: RolePick): Record<string, string> | null {
  const keys = BINDING_KEYS[kind]
  if (!keys) return null
  const out: Record<string, string> = {}
  for (const k of keys) {
    const v = pick[k]
    if (typeof v !== 'string' || !v) return null
    out[k] = v
  }
  return out
}

/** True when every role has a complete binding among `picks` (keyed by role key). */
export function bindingsComplete(roles: Role[], picks: Record<string, unknown>): boolean {
  return roles.every((r) => {
    const pick = picks[r.key]
    return isObject(pick) && bindingFor(r.kind, pick as RolePick) !== null
  })
}

/** Seed a Start-run role picker from a proposed D6 binding: keeps only non-empty string values of `kind`'s keys. */
export function pickFromBinding(kind: RoleKind, binding: unknown): RolePick {
  const keys = BINDING_KEYS[kind]
  if (!keys || !isObject(binding)) return {}
  const out: RolePick = {}
  for (const k of keys) {
    const v = binding[k]
    if (typeof v === 'string' && v) out[k] = v
  }
  return out
}

/** True when a picker no longer holds what it was opened with; one that was cleared or half chosen counts too. */
export function pickChanged(kind: RoleKind, pick: RolePick | undefined, opened: RolePick | undefined): boolean {
  return (BINDING_KEYS[kind] || []).some((k) => (pick?.[k] || '') !== (opened?.[k] || ''))
}

/** True while a `quest_generate` job is still pending or running in the task queue. */
export function generateJobActive(job: { status?: string } | null | undefined): boolean {
  return !!job && (job.status === 'pending' || job.status === 'running')
}

/** The run states of a quest run (stage 1): not yet ended first, then the ended ones. */
export const RUN_STATES = ['preparing', 'hidden', 'open', 'done', 'failed', 'cancelled', 'broken'] as const
export type RunState = typeof RUN_STATES[number]
export const RUN_OPEN_STATES: readonly string[] = ['preparing', 'hidden', 'open']

/** "current / count" with the current step 1-based; a done run (current_step == count) stays at count. */
export function stepProgress(current: number, count: number): string {
  const n = Math.max(0, count)
  return `${Math.min(Math.max(0, current) + 1, n)} / ${n}`
}

/** A fresh, empty template draft (no id: not yet created). */
export function emptyDraft(): TemplateDraft {
  return rowToDraft({})
}

/** The `{role}` placeholders a player text may use: one per declared role key, in role order, duplicates and
 *  blank keys left out (e.g. "{giver} {place} {thing}"); "" without roles. */
export function placeholderList(roles: Role[]): string {
  const keys: string[] = []
  for (const r of roles) if (r.key.trim() && !keys.includes(r.key)) keys.push(r.key)
  return keys.map((k) => `{${k}}`).join(' ')
}

/** `list` with the entry at `from` moved to `to` (both clamped to the list); the same array when nothing moves. */
export function moveItem<T>(list: T[], from: number, to: number): T[] {
  if (from < 0 || from >= list.length) return list
  const target = Math.max(0, Math.min(list.length - 1, to))
  if (target === from) return list
  const next = list.slice()
  const [item] = next.splice(from, 1)
  next.splice(target, 0, item)
  return next
}

/** The options whose label contains `query` (case-insensitive, trimmed; an empty query keeps all). The option whose
 *  value is `selected` always stays, so a select never loses the value it shows. */
export function filterOptions<T>(options: T[], query: string, label: (o: T) => string, value: (o: T) => string,
  selected: string): T[] {
  const q = query.trim().toLowerCase()
  if (!q) return options
  return options.filter((o) => (selected && value(o) === selected) || label(o).toLowerCase().includes(q))
}

/** True only for a stored template draft whose `kept` flag is false. */
export function canKeep(d: TemplateDraft | null): boolean {
  return !!d && Boolean(d.id) && d.kept === false
}

/** The English text of each /quests route refusal `code` (app/routes/quests.py), translated by the caller. */
export const ERROR_CODE_TEXTS: Record<string, string> = {
  has_open_runs: 'End the open runs of this template before deleting it.',
  stale: 'The template changed since it was loaded.',
  not_found: 'It does not exist (any more).',
  refused: 'The run was refused.',
  invalid: 'The template has issues.',
  bad_json: 'The request was not valid JSON.',
  bad_request: 'The input was refused.',
  busy: 'A quest is already being generated.',
  revision_required: 'Load the template again before saving.',
  too_large: 'The template is too large to save.',
}

/** A /quests refusal as one line for the admin: the translated text of its `code` — for `bad_request` followed by
 *  the server's (English) reason, which names the field — or the server's message for an unknown code. */
export function questErrorText(err: { code: string; message: string }, t: (s: string) => string): string {
  const text = ERROR_CODE_TEXTS[err.code]
  if (!text) return err.message
  return err.code === 'bad_request' && err.message ? `${t(text)} ${err.message}` : t(text)
}

/** Fixed short English text per issue `code`, translated on display (`issueText`). */
export const ISSUE_CODE_TEXTS: Record<string, string> = {
  unbound: 'This role is not bound.',
  character_retired: 'This character is retired in this world.',
  unknown_role: 'No role of that name exists.',
  wrong_kind: 'This role has the wrong kind here.',
  wrong_role_kind: 'This role has the wrong kind here.',
  required: 'This field is required.',
  missing_param: 'A required parameter is missing.',
  bad_param: 'This value is not valid.',
  bad_value: 'This value is not valid.',
  bad_key: 'This key is not valid.',
  duplicate: 'This value is used twice.',
  unknown_type: 'This type is not installed in this world.',
  type_not_registered: 'This type is not installed in this world.',
  unknown_key: 'This field is not known.',
  too_many: 'Too many entries.',
  not_allowed_here: 'This is not allowed here.',
  shape: 'This entry has the wrong form.',
  unknown_target: 'This target does not exist.',
  unknown_character: 'This character does not exist.',
  not_yet_created: 'This object is only created later in the quest.',
  giver_required: 'A giver role is required.',
  repeat_once: 'This quest runs only once.',
  already_running: 'A run of this quest is already open.',
  not_ready: 'Only a ready template can be started.',
}

/** Display text of an issue: a message with its own translation (client issues and warnings) wins; otherwise a
 *  known issue `code` maps to its translated short sentence, and any other code returns the server message unchanged. */
export function issueText(issue: { code: string; message: string }, t: (s: string) => string): string {
  const own = t(issue.message)
  if (own !== issue.message) return own
  const text = ISSUE_CODE_TEXTS[issue.code]
  return text ? t(text) : issue.message
}

/** A D7 / import / story issue path as a readable breadcrumb (e.g. `steps.0.when.params.role` ->
 *  "Step 1 › Condition › role"); "" for an empty path. */
export function issuePathLabel(path: string, t: (s: string) => string): string {
  if (!path) return ''
  const segs = path.split('.')
  const out: string[] = []
  const isIndex = (s: string | undefined): s is string => s !== undefined && /^\d+$/.test(s)
  const num = (s: string) => String(Number(s) + 1)

  for (let i = 0; i < segs.length; i += 1) {
    const seg = segs[i]
    const next = segs[i + 1]
    if (seg === 'params') {
      if (next !== undefined) {
        out.push(next)
        i += 1
      }
    } else if (seg === 'roles' && next !== undefined) {
      out.push(isIndex(next) ? t('Role {n}').replace('{n}', num(next)) : `${t('Role')} ${next}`)
      i += 1
    } else if (seg === 'bindings' && next !== undefined) {
      out.push(`${t('Role')} ${next}`)
      i += 1
    } else if (seg === 'steps' && isIndex(next)) {
      out.push(t('Step {n}').replace('{n}', num(next)))
      i += 1
    } else if (seg === 'on_done' && isIndex(next)) {
      out.push(`${t('On completion')} #${num(next)}`)
      i += 1
    } else if (seg === 'setup_effects' && isIndex(next)) {
      out.push(`${t('Setup')} #${num(next)}`)
      i += 1
    } else if (seg === 'rewards' && isIndex(next)) {
      out.push(t('Reward {n}').replace('{n}', num(next)))
      i += 1
    } else if (seg === 'dependencies' && isIndex(next)) {
      out.push(t('Pinned role {n}').replace('{n}', num(next)))
      i += 1
    } else if (seg === 'quests' && isIndex(next)) {
      out.push(t('Quest {n}').replace('{n}', num(next)))
      i += 1
    } else if (seg === 'all' || seg === 'any') {
      out.push(seg === 'all' ? t('All of') : t('Any of'))
      if (isIndex(next)) {
        out.push(`#${num(next)}`)
        i += 1
      }
    } else if (seg === 'not') {
      out.push(t('Not'))
    } else if (seg === 'when' || seg === 'condition') {
      out.push(t('Condition'))
    } else if (seg === 'title') {
      out.push(t('Title'))
    } else if (seg === 'summary') {
      out.push(t('Summary'))
    } else if (seg === 'gm_notes') {
      out.push(t('GM notes'))
    } else if (seg === 'start_condition') {
      out.push(t('Start condition'))
    } else if (seg === 'prerequisites') {
      out.push(t('Requirements'))
    } else if (seg === 'locked_text') {
      out.push(t('Locked text'))
    } else if (seg === 'translations') {
      out.push(t('Translations'))
    } else if (seg === 'time_limit_s') {
      out.push(t('Time limit'))
    } else if (seg === 'repeat') {
      out.push(t('Repeat'))
    } else if (seg === 'type') {
      out.push(t('Type'))
    } else if (seg === 'key') {
      out.push(t('Key'))
    } else {
      out.push(seg)
    }
  }
  return out.join(' › ')
}

/** Resolve the object kind of one effect entry, mirroring `quest_catalog.entry_object_kind` (declarative part). */
export function entryObjectKind(type: CatalogType | undefined, params: Record<string, unknown>): string {
  if (!type) return ''
  for (const [key, kind] of type.object_kind_when || []) {
    const val = params[key]
    if (typeof val === 'string' && val.trim()) return kind
  }
  return type.object_kind || ''
}

function parseNonNeg(text: string, where: string): number {
  if (!/^\d+$/.test(text)) throw new Error(`Unknown scope position: ${where}`)
  return Number(text)
}

/** Reachable roles and effect objects at template position `where`, mirroring `quest_engine.scope_at` (D4). */
export function scopeAt(
  draft: TemplateDraft,
  where: string,
  effectTypes: CatalogType[],
): { roles: Record<string, string>; objects: Record<string, string>; later: string[] } {
  const setup = draft.setup_effects || []
  const stepEffects = (draft.steps || []).map((s) => s.on_done || [])
  const rewards = draft.rewards || []

  let reachable: EffectEntry[]
  if (where === 'start' || where === 'prereq') {
    reachable = [...setup]
  } else if (where.startsWith('step:')) {
    const parts = where.split(':')
    if (parts.length !== 2) throw new Error(`Unknown scope position: ${where}`)
    const idx = parseNonNeg(parts[1], where)
    reachable = [...setup]
    for (let s = 0; s < Math.min(idx, stepEffects.length); s += 1) reachable.push(...stepEffects[s])
  } else if (where.startsWith('on_done:')) {
    const parts = where.split(':')
    if (parts.length !== 3) throw new Error(`Unknown scope position: ${where}`)
    const idx = parseNonNeg(parts[1], where)
    const j = parseNonNeg(parts[2], where)
    reachable = [...setup]
    for (let s = 0; s < Math.min(idx, stepEffects.length); s += 1) reachable.push(...stepEffects[s])
    if (idx < stepEffects.length) reachable.push(...stepEffects[idx].slice(0, j))
  } else if (where.startsWith('setup:')) {
    const parts = where.split(':')
    if (parts.length !== 2) throw new Error(`Unknown scope position: ${where}`)
    const j = parseNonNeg(parts[1], where)
    reachable = setup.slice(0, j)
  } else if (where.startsWith('reward:')) {
    const parts = where.split(':')
    if (parts.length !== 2) throw new Error(`Unknown scope position: ${where}`)
    const j = parseNonNeg(parts[1], where)
    reachable = [...setup]
    for (const entries of stepEffects) reachable.push(...entries)
    reachable.push(...rewards.slice(0, j))
  } else {
    throw new Error(`Unknown scope position: ${where}`)
  }

  const roles: Record<string, string> = {}
  for (const r of draft.roles || []) {
    if (r.key.trim() && !(r.key in roles)) roles[r.key] = r.kind || ''
  }

  const byId = new Map(effectTypes.map((t) => [t.id, t]))
  const objects: Record<string, string> = {}
  for (const entry of reachable) {
    if (entry.key && !(entry.key in objects)) {
      objects[entry.key] = entryObjectKind(byId.get(entry.type), entry.params || {})
    }
  }

  const later: string[] = []
  const seenLater = new Set<string>()
  for (const list of [setup, ...stepEffects, rewards]) {
    for (const entry of list) {
      if (entry.key && !(entry.key in objects) && !seenLater.has(entry.key)) {
        seenLater.add(entry.key)
        later.push(entry.key)
      }
    }
  }

  return { roles, objects, later }
}

/** Reachable target keys for `param` at `where`: fitting role keys first, then fitting reachable effect keys. */
export function targetOptions(
  draft: TemplateDraft,
  where: string,
  param: ParamSpec,
  effectTypes: CatalogType[],
): string[] {
  const scope = scopeAt(draft, where, effectTypes)
  const allowedRoles = param.role_kinds || []
  const allowedObjects = param.object_kinds || []
  const out: string[] = []
  if (allowedRoles.length) {
    for (const [key, kind] of Object.entries(scope.roles)) {
      if (allowedRoles.includes(kind as RoleKind)) out.push(key)
    }
  }
  if (allowedObjects.length) {
    for (const [key, kind] of Object.entries(scope.objects)) {
      if (!(key in scope.roles) && kind && allowedObjects.includes(kind)) out.push(key)
    }
  }
  return out
}

/** Client-side authoring issues (D1: a step without a condition; rewards targeting non-permanent effect keys). */
export function clientIssues(draft: TemplateDraft, effectTypes: CatalogType[] = []): Issue[] {
  const out: Issue[] = []
  draft.steps.forEach((step, i) => {
    if (!isObject(step.condition) || isEmptyExpr(step.condition)) {
      out.push({ path: `steps.${i}.condition`, code: 'required', message: 'A step needs a condition' })
    }
  })
  if (effectTypes.length && draft.rewards.length) {
    const nonPermanent = new Set<string>()
    for (const e of draft.setup_effects || []) {
      if (e.key && e.permanent !== true) nonPermanent.add(e.key)
    }
    for (const step of draft.steps || []) {
      for (const e of step.on_done || []) {
        if (e.key && e.permanent !== true) nonPermanent.add(e.key)
      }
    }
    if (nonPermanent.size) {
      const byId = new Map(effectTypes.map((t) => [t.id, t]))
      draft.rewards.forEach((entry, i) => {
        const t = byId.get(entry.type)
        if (!t) return
        for (const spec of t.params || []) {
          if (spec.type !== 'target') continue
          const val = entry.params?.[spec.key]
          if (typeof val === 'string' && nonPermanent.has(val)) {
            out.push({
              path: `rewards.${i}.params.${spec.key}`,
              code: 'not_permanent',
              message: 'A reward can only use a permanent object: this one is removed when the quest ends',
            })
          }
        }
      })
    }
  }
  return out
}

function walkLeaves(expr: Expr, visit: (leaf: { type: string; params: Record<string, unknown> }) => void): void {
  if (!isObject(expr)) return
  if ('type' in expr && typeof expr.type === 'string') {
    visit({ type: expr.type, params: isObject(expr.params) ? expr.params : {} })
    return
  }
  if ('all' in expr && Array.isArray(expr.all)) {
    for (const child of expr.all) walkLeaves(child, visit)
  } else if ('any' in expr && Array.isArray(expr.any)) {
    for (const child of expr.any) walkLeaves(child, visit)
  } else if ('not' in expr && isObject(expr.not)) {
    walkLeaves(expr.not as Expr, visit)
  }
}

/** Non-blocking authoring hints: e.g. a `found_item` condition pointing at a non-hidden or zero-difficulty placement. */
export function draftWarnings(draft: TemplateDraft): Issue[] {
  const byKey = new Map<string, EffectEntry>()
  for (const entry of draft.setup_effects || []) {
    if (entry.key && !byKey.has(entry.key)) byKey.set(entry.key, entry)
  }
  for (const step of draft.steps || []) {
    for (const entry of step.on_done || []) {
      if (entry.key && !byKey.has(entry.key)) byKey.set(entry.key, entry)
    }
  }
  const out: Issue[] = []
  draft.steps.forEach((step, i) => {
    walkLeaves(step.condition, (leaf) => {
      if (leaf.type !== 'found_item') return
      const key = typeof leaf.params.placement === 'string' ? leaf.params.placement : ''
      if (!key) return
      const entry = byKey.get(key)
      if (!entry) return
      const hiddenOk = entry.type === 'place_item' && entry.params.hidden === true && Number(entry.params.difficulty) > 0
      if (!hiddenOk) {
        out.push({
          path: `steps.${i}.condition`,
          code: 'not_hidden',
          message: 'This placement is not hidden: the avatar sees it without searching. Use a hidden "Place an item" with a difficulty above 0.',
        })
      }
    })
  })
  return out
}

/** The first free effect key of the form `e<n>`, counting from 1, avoiding all role keys and effect keys. */
export function newEffectKey(draft: TemplateDraft): string {
  const taken = new Set<string>()
  for (const r of draft.roles || []) if (r.key) taken.add(r.key)
  for (const e of draft.setup_effects || []) if (e.key) taken.add(e.key)
  for (const s of draft.steps || []) for (const e of s.on_done || []) if (e.key) taken.add(e.key)
  for (const e of draft.rewards || []) if (e.key) taken.add(e.key)
  let n = 1
  while (taken.has('e' + n)) n += 1
  return 'e' + n
}
