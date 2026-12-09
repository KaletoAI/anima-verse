/** One function per /quests endpoint the Quests tab calls — no logic, just the call — plus the reader of the
 *  route's error shape (`{code, message[, issues | current]}`, see the docstring of app/routes/quests.py). */
import { ApiError, apiDelete, apiGet, apiPost, apiPostForm, apiPut } from '../../lib/api'
import { DEFAULT_TEXT_LANGUAGES, generatedParam } from './questsModel'
import type { Catalog, Issue, LanguageOption, TemplateFilter } from './questsModel'

let languagesPromise: Promise<LanguageOption[]> | null = null

/** Available languages from `GET /i18n/languages` (`shared/config/languages.json`), cached for the session. */
export function fetchLanguages(): Promise<LanguageOption[]> {
  if (!languagesPromise) {
    languagesPromise = apiGet<{ languages?: LanguageOption[] }>('/i18n/languages')
      .then((d) => (Array.isArray(d.languages) && d.languages.length > 0 ? d.languages : [...DEFAULT_TEXT_LANGUAGES]))
      .catch(() => {
        languagesPromise = null
        return [...DEFAULT_TEXT_LANGUAGES]
      })
  }
  return languagesPromise
}

/** A row of `GET /quests/templates`. */
export interface TemplateListRow {
  id: string
  title: string
  state: 'draft' | 'ready'
  origin?: string
  kept?: boolean
  revision: number
  updated_at?: string
  open_runs: number
}

/** A full template as the server answers it (GET, POST, PUT), with its authoring issues. */
export type TemplateRow = Record<string, unknown> & { id: string; revision: number; issues: Issue[] }

export function fetchCatalog(): Promise<Catalog> {
  return apiGet<Catalog>('/quests/catalog')
}

export async function fetchTemplates(filter: TemplateFilter = 'library'): Promise<TemplateListRow[]> {
  const data = await apiGet<{ templates?: TemplateListRow[] }>(`/quests/templates?generated=${generatedParam(filter)}`)
  return data.templates || []
}

export function fetchTemplate(id: string): Promise<TemplateRow> {
  return apiGet<TemplateRow>(`/quests/templates/${encodeURIComponent(id)}`)
}

/** Create a template; the server always stores it as a `draft` (`state` is not a create field). */
export function createTemplate(body: Record<string, unknown>): Promise<TemplateRow> {
  return apiPost<TemplateRow>('/quests/templates', body)
}

export function updateTemplate(id: string, body: Record<string, unknown>, baseRevision: number): Promise<TemplateRow> {
  return apiPut<TemplateRow>(`/quests/templates/${encodeURIComponent(id)}`, { ...body, base_revision: baseRevision })
}

export function deleteTemplate(id: string): Promise<unknown> {
  return apiDelete(`/quests/templates/${encodeURIComponent(id)}`)
}

/** Where a quest/story pack to import comes from: an uploaded ZIP or a pack of a configured catalog. */
export type PackSource = { file: File } | { catalogId: string; packId: string }

/** One role of a pack as the import preview reports it (a story's cast members are character roles). */
export interface ImportRole {
  key: string
  kind: string
  description: string
  status: 'pinned' | 'missing' | 'open'
  binding: Record<string, string> | null
  pack_id: string
  label: string
  offered_by: string[]
  rebindable: boolean
}

/** `POST /quests/import/preview`. */
export interface ImportPreview {
  type: 'quest' | 'story'
  name: string
  summary: string
  roles: ImportRole[]
  unknown_types: string[]
  props: { prop_id: string; present: boolean }[]
  issues: Issue[]
  validation: Issue[]
}

function packForm(source: PackSource, extra: Record<string, string> = {}): FormData {
  const fd = new FormData()
  if ('file' in source) fd.append('file', source.file)
  else { fd.append('catalog_id', source.catalogId); fd.append('pack_id', source.packId) }
  for (const [k, v] of Object.entries(extra)) fd.append(k, v)
  return fd
}

export function importPreview(source: PackSource): Promise<ImportPreview> {
  return apiPostForm<ImportPreview>('/quests/import/preview', packForm(source))
}

export function importSuggest(source: PackSource): Promise<{ bindings: Record<string, Record<string, string>>; dropped: string[] }> {
  return apiPostForm('/quests/import/suggest', packForm(source))
}

export function importPack(source: PackSource, bindings: Record<string, Record<string, string>>):
  Promise<{ type: 'quest' | 'story'; template?: TemplateRow; story?: Record<string, unknown> }> {
  return apiPostForm('/quests/import', packForm(source, { bindings: JSON.stringify(bindings) }))
}

/** One entry of a run's step log: who fulfilled which step (0-based) at which game stamp; `game_label` is that
 *  stamp as a finished server label. */
export interface StepLogEntry { step: number; avatar: string; mind?: string; game_ts?: string; game_label?: string }

/** One created world object tracked for a quest run. */
export interface RunObject { kind: string; label: string; permanent: boolean; status: string }

/** One payout batch of a quest run (`setup`, `step:<i>` or `reward`). */
export interface RunPayout { position: string; state: string; issues: Issue[] }

/** One cached LLM judgement verdict for the current step of an open quest run. */
export interface RunJudgement { mind: string; avatar: string; state: string; reason: string; judged_at: string | null }

/** A row of `GET /quests/runs` (`_run_row` in app/routes/quests.py); the labels are finished server strings. */
export interface RunRow {
  id: string
  template_id?: string
  origin?: string
  story_id?: string
  chapter_index?: number
  story_title?: string
  title: string
  state: string
  current_step: number
  step_count: number
  step_log: StepLogEntry[]
  bindings: Record<string, Record<string, string>>
  /** role key -> display label, frozen when the run started (a character's, location's, room's or item's name). */
  binding_labels: Record<string, string>
  issues: Issue[]
  started_game_label: string
  expires_label: string
  objects: RunObject[]
  payouts: RunPayout[]
  judgements?: RunJudgement[]
}

/** Runs, every not yet ended one first; `state` ('' = all) narrows to one state. */
export async function fetchRuns(state: string, lang: string): Promise<RunRow[]> {
  const qs = new URLSearchParams({ lang })
  if (state) qs.set('state', state)
  const data = await apiGet<{ runs?: RunRow[] }>(`/quests/runs?${qs.toString()}`)
  return data.runs || []
}

/** End a not yet ended run as cancelled; `ok` is false when it had already ended. */
export function cancelRun(id: string): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>(`/quests/runs/${encodeURIComponent(id)}/cancel`, {})
}

/** Re-arm failed payouts of a run (and clear a preparing run's issues); `ok` is false when nothing is pending retry. */
export function retryRun(id: string): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>(`/quests/runs/${encodeURIComponent(id)}/retry`, {})
}

/** Start a run of a ready template; a refusal is 422 `refused` with issues. */
export function startRun(templateId: string, bindings: Record<string, Record<string, string>>): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(`/quests/templates/${encodeURIComponent(templateId)}/start`, { bindings })
}

/** A row of `GET /quests/generate/jobs` (`quest_authoring.recent_jobs`). */
export interface GenerateJob {
  task_id: string
  status: string
  phase: string
  state: string
  ok: boolean
  template_id: string
  title: string
  bindings: Record<string, Record<string, string>>
  issues: Issue[]
  error: string | null
  created_at?: string | null
  completed_at?: string | null
  request?: { brief: string; giver: string }
}

/** Enqueue an admin LLM quest generation job (`202` with `{task_id}`); sends `giver` only when non-empty. */
export function generateQuest(brief: string, giver: string): Promise<{ task_id: string }> {
  const body: Record<string, unknown> = { brief }
  const g = giver.trim()
  if (g) body.giver = g
  return apiPost<{ task_id: string }>('/quests/generate', body)
}

/** Recent `quest_generate` jobs, newest first. */
export async function fetchGenerateJobs(): Promise<GenerateJob[]> {
  const data = await apiGet<{ jobs?: GenerateJob[] }>('/quests/generate/jobs')
  return data.jobs || []
}

/** The parts of a /quests error the form acts on. `code` is '' for anything that is not such an error
 *  (a network failure, say); `message` is always set. */
export interface QuestError { status: number; code: string; message: string; issues: Issue[] }

export function questError(e: unknown): QuestError {
  if (e instanceof ApiError) {
    const d = e.detail && typeof e.detail === 'object' ? (e.detail as Record<string, unknown>) : {}
    return {
      status: e.status,
      code: typeof d.code === 'string' ? d.code : '',
      message: typeof d.message === 'string' ? d.message : e.message,
      issues: Array.isArray(d.issues) ? (d.issues as Issue[]) : [],
    }
  }
  return { status: 0, code: '', message: (e as Error)?.message || String(e), issues: [] }
}


// --- Stories (quest stage 4) ---------------------------------------------------------------------

/** One chapter goal of a story frame. */
export interface ChapterGoal { goal: string; quests: number }

/** A row of `GET /quests/stories`. */
export interface StoryListRow {
  id: string
  title: string
  state: string
  approval: 'auto' | 'manual'
  chapters: number
  current_chapter: number
  chapter_state: string
  revision: number
}

/** One quest of a story chapter as the detail answers it. */
export interface StoryChapterQuest {
  template_id: string
  title: string
  template_state: string
  template_exists: boolean
  kept: boolean
  bindings: Record<string, Record<string, string>>
  ok: boolean
  issues: Issue[]
  run_id: string
  run_state: string
}

/** One chapter the running story reached. */
export interface StoryChapterRow {
  idx: number
  goal: string
  state: string
  summary: string
  issues: Issue[]
  quests: StoryChapterQuest[]
  opened_label: string
  ended_label: string
}

/** `GET /quests/stories/{id}`: the frame plus the chapters it reached. */
export interface StoryDetail {
  id: string
  title: string
  premise: string
  direction: string
  cast_names: string[]
  chapters: ChapterGoal[]
  approval: 'auto' | 'manual'
  state: string
  current_chapter: number
  issues: Issue[]
  revision: number
  chapter_rows: StoryChapterRow[]
  max_running: number
}

/** The editable frame fields of a story. */
export interface StoryFrame {
  title: string
  premise: string
  direction: string
  cast_names: string[]
  chapters: ChapterGoal[]
  approval: 'auto' | 'manual'
}

export async function fetchStories(): Promise<StoryListRow[]> {
  const data = await apiGet<{ stories?: StoryListRow[] }>('/quests/stories')
  return data.stories || []
}

export function fetchStory(id: string, lang: string): Promise<StoryDetail> {
  return apiGet<StoryDetail>(`/quests/stories/${encodeURIComponent(id)}?lang=${encodeURIComponent(lang)}`)
}

export function createStory(frame: StoryFrame, lang: string): Promise<StoryDetail> {
  return apiPost<StoryDetail>(`/quests/stories?lang=${encodeURIComponent(lang)}`, frame)
}

export function updateStory(id: string, frame: StoryFrame, baseRevision: number, lang: string): Promise<StoryDetail> {
  return apiPut<StoryDetail>(`/quests/stories/${encodeURIComponent(id)}?lang=${encodeURIComponent(lang)}`,
    { ...frame, base_revision: baseRevision })
}

export function deleteStory(id: string): Promise<unknown> {
  return apiDelete(`/quests/stories/${encodeURIComponent(id)}`)
}

/** `start` / `stop` / `retry` a story; refusals are 409 with a code (`cap`, `bad_state`, `no_chapters`). */
export function storyAction(id: string, action: 'start' | 'stop' | 'retry', lang: string): Promise<StoryDetail> {
  return apiPost<StoryDetail>(
    `/quests/stories/${encodeURIComponent(id)}/${action}?lang=${encodeURIComponent(lang)}`, {})
}

/** Open an awaiting chapter; `bindings` (template id -> role bindings) replaces the proposed bindings of those quests.
 *  Any quest that cannot start refuses the whole chapter (422 `invalid` with issues). */
export function approveChapter(
  id: string, idx: number, bindings: Record<string, Record<string, Record<string, string>>>, lang: string,
): Promise<StoryDetail> {
  return apiPost<StoryDetail>(
    `/quests/stories/${encodeURIComponent(id)}/chapters/${idx}/approve?lang=${encodeURIComponent(lang)}`, { bindings })
}
