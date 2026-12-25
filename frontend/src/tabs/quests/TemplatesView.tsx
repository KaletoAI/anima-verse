import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { DetailToolbar } from '../../components/DetailToolbar'
import { ListHeader } from '../../components/ListHeader'
import { ListPane } from '../../components/ListPane'
import { guardedInterval } from '../../lib/guardedPoll'
import { useDiscardGuard, useDraft } from '../../lib/useDraft'
import { GenerateDialog } from './GenerateDialog'
import { IssueList } from './IssueList'
import { StartRunDialog } from './StartRunDialog'
import { QuestImportDialog } from './QuestImportDialog'
import type { PackSource } from './api'
import { ExportButton, PublishButton } from '../../components/ImportExport'
import { TemplateForm } from './TemplateForm'
import {
  createTemplate, deleteTemplate, fetchCatalog, fetchGenerateJobs, fetchTemplate, fetchTemplates, questError,
  updateTemplate,
} from './api'
import type { GenerateJob, TemplateListRow, TemplateRow } from './api'
import {
  ORIGIN_LABELS, canKeep, canSave, cleanTranslations, clientIssues, draftToRow, emptyDraft, generateJobActive,
  questErrorText, rowToDraft,
} from './questsModel'
import type { Catalog, Issue, TemplateDraft, TemplateFilter } from './questsModel'

const GENERATE_PHASE_TEXTS: Record<string, string> = {
  draft: 'Writing the draft…',
  structure: 'Building the quest…',
  validate: 'Checking the quest…',
  repair: 'Repairing the quest…',
}

function generatePhaseLabel(job: GenerateJob, t: (s: string) => string): string {
  if (job.status === 'pending' || !job.phase) return t('Waiting for the queue…')
  return t(GENERATE_PHASE_TEXTS[job.phase] || 'Checking the quest…')
}

/** The guard of the open pane: run `fn` now, or after the admin agreed to drop unsaved edits. */
export type PaneGuard = (fn: () => void) => void

/**
 * The template editor: the list of quest templates on the left, the open one on the right. A template that has
 * no id yet is new (created by Save). Save sends `base_revision`; a 409 `stale` offers Reload, a 422 `invalid`
 * shows the issue list — the way out of it is to save the template as a draft (the state select on Basics).
 */
export function TemplatesView({ onGuard, onStarted }: {
  onGuard?: (guard: PaneGuard | null) => void
  /** Called after a run was started from the open template (the tab switches to Runs). */
  onStarted?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [rows, setRows] = useState<TemplateListRow[] | null>(null)
  const [filter, setFilter] = useState<TemplateFilter>('library')
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const { draft, setDraft, load: loadDraft, dirty } = useDraft<TemplateDraft>()
  const { guard, dialog: discardDialog } = useDiscardGuard(dirty)
  const [issues, setIssues] = useState<Issue[]>([])
  const [error, setError] = useState('')
  const [stale, setStale] = useState(false)
  const [saving, setSaving] = useState(false)
  // The list, "+ New" and Copy stay clickable while a save is in flight; they do nothing until it ends, so the
  // save's answer never replaces a template the admin opened meanwhile (a ref: the callbacks are memoised).
  const savingRef = useRef(false)
  const [pendingDelete, setPendingDelete] = useState(false)
  const [starting, setStarting] = useState(false)
  const [pinning, setPinning] = useState(false)
  const [importSource, setImportSource] = useState<PackSource | null>(null)
  const importFileRef = useRef<HTMLInputElement | null>(null)
  const [generating, setGenerating] = useState(false)
  const [job, setJob] = useState<GenerateJob | null>(null)
  const [proposed, setProposed] = useState<Record<string, Record<string, Record<string, string>>>>({})
  const handledJobRef = useRef('')
  // The pinned roles (stage 5) as start-dialog bindings; memoised so the dialog does not reseed on every render.
  const pinnedDeps = draft?.dependencies
  const pinnedBindings = useMemo(() => {
    if (!pinnedDeps || pinnedDeps.length === 0) return undefined
    const out: Record<string, Record<string, string>> = {}
    for (const d of pinnedDeps) {
      out[d.role] = Object.fromEntries(Object.entries(d.binding).map(([k, v]) => [k, String(v)]))
    }
    return out
  }, [pinnedDeps])
  const invalidMessage = t('A ready template must have no issues. Fix them, or set the state to Draft and save.')

  useEffect(() => {
    onGuard?.(guard)
    return () => onGuard?.(null)
  }, [guard, onGuard])

  const reload = useCallback(async () => {
    try {
      setRows(await fetchTemplates(filter))
    } catch (e) {
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
      setRows((prev) => prev || [])
    }
  }, [filter, t, toast])

  useEffect(() => { reload() }, [reload])
  useEffect(() => {
    fetchCatalog().then(setCatalog).catch((e) => {
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
      setCatalog({ conditions: [], prerequisites: [], effects: [], role_kinds: [] })
    })
  }, [t, toast])

  useEffect(() => {
    let cancelled = false
    fetchGenerateJobs().then((jobs) => {
      if (cancelled) return
      const active = jobs.find((j) => generateJobActive(j))
      if (active) setJob((prev) => prev ?? active)
    }).catch(() => {})
    return () => { cancelled = true }
  }, [])

  const activeTaskId = job && generateJobActive(job) ? job.task_id : ''
  useEffect(() => {
    if (!activeTaskId) return
    return guardedInterval(async () => {
      const jobs = await fetchGenerateJobs()
      const match = jobs.find((j) => j.task_id === activeTaskId)
      if (match) setJob(match)
    }, 2000)
  }, [activeTaskId])

  const show = useCallback((row: TemplateRow) => {
    loadDraft(rowToDraft(row))
    setIssues(Array.isArray(row.issues) ? row.issues : [])
    setError('')
    setStale(false)
  }, [loadDraft])

  const open = useCallback(async (id: string) => {
    try {
      show(await fetchTemplate(id))
    } catch (e) {
      toast(t('Error') + ': ' + questErrorText(questError(e), t), 'error')
    }
  }, [show, t, toast])

  const newTemplate = useCallback(() => guard(() => {
    if (savingRef.current) return
    loadDraft(emptyDraft())
    setIssues([])
    setError('')
    setStale(false)
  }), [guard, loadDraft])

  const editTemplate = useCallback((row: TemplateListRow) => guard(() => {
    if (!savingRef.current) void open(row.id)
  }), [guard, open])

  useEffect(() => {
    if (!job || generateJobActive(job) || job.state !== 'done') return
    if (handledJobRef.current === job.task_id) return
    handledJobRef.current = job.task_id
    const finished = job
    void (async () => {
      await reload()
      if (finished.template_id) {
        setProposed((prev) => ({ ...prev, [finished.template_id]: finished.bindings || {} }))
        guard(() => { void open(finished.template_id) })
      }
      toast(
        finished.issues.length > 0
          ? t('Quest generated with {n} issue(s)').replace('{n}', String(finished.issues.length))
          : t('Quest generated'),
      )
      setJob((cur) => (cur?.task_id === finished.task_id ? null : cur))
    })()
  }, [guard, job, open, reload, t, toast])

  const copyTemplate = useCallback(() => {
    if (savingRef.current) return
    setDraft((prev) => (prev
      ? {
          ...prev,
          id: '',
          revision: 0,
          state: 'draft',
          origin: 'admin',
          kept: true,
          title: `${prev.title} (copy)`.trim(),
          translations: cleanTranslations(prev.translations),
        }
      : prev))
    setIssues([])
    setStale(false)
    setError('')
  }, [setDraft])

  const fail = useCallback((e: unknown) => {
    const err = questError(e)
    if (err.code === 'stale') {
      setStale(true)
      setError(t('This template was changed elsewhere since you opened it. Reload it to continue; your edits here are lost.'))
    } else if (err.code === 'invalid') {
      setIssues(err.issues)
      setError(invalidMessage)
    } else {
      setError(questErrorText(err, t))
    }
    toast(t('Error') + ': ' + questErrorText(err, t), 'error')
  }, [invalidMessage, t, toast])

  const save = useCallback(async () => {
    if (!draft) return
    if (!draft.title.trim()) {
      setError(t('The quest needs a title'))
      return
    }
    setSaving(true)
    savingRef.current = true
    setError('')
    setStale(false)
    const body = draftToRow(draft)
    try {
      let saved: TemplateRow
      if (!draft.id) {
        // A new template is always created as a draft; "ready" is a second save against the new revision.
        const { state, ...createBody } = body
        saved = await createTemplate(createBody)
        if (state === 'ready') {
          show(saved)
          await reload()
          try {
            saved = await updateTemplate(saved.id, { state: 'ready' }, saved.revision)
          } catch (e) {
            // The template IS stored now, as a draft: say so, and keep the admin's "Ready" as an unsaved edit so
            // the next Save (after fixing the issues) sets it ready.
            const err = questError(e)
            setDraft((prev) => (prev ? { ...prev, state: 'ready' } : prev))
            const reason = err.code === 'invalid'
              ? t('{n} issue(s), listed below').replace('{n}', String(err.issues.length))
              : questErrorText(err, t)
            if (err.code === 'invalid') setIssues(err.issues)
            const text = t('Saved as a draft — not ready yet: {reason}').replace('{reason}', reason)
            setError(text)
            toast(text, 'error')
            return
          }
        }
      } else {
        saved = await updateTemplate(draft.id, body, draft.revision)
      }
      show(saved)
      toast(t('Saved'))
      await reload()
    } catch (e) {
      fail(e)
    } finally {
      setSaving(false)
      savingRef.current = false
    }
  }, [draft, fail, reload, setDraft, show, t, toast])

  const reloadOpen = useCallback(() => {
    if (draft?.id) void open(draft.id)
  }, [draft, open])

  const keep = useCallback(async () => {
    if (!draft || !canKeep(draft) || dirty || savingRef.current) return
    setSaving(true)
    savingRef.current = true
    setError('')
    setStale(false)
    try {
      const saved = await updateTemplate(draft.id, { kept: true }, draft.revision)
      show(saved)
      toast(t('Kept in the library'))
      await reload()
    } catch (e) {
      fail(e)
    } finally {
      setSaving(false)
      savingRef.current = false
    }
  }, [dirty, draft, fail, reload, show, t, toast])

  const doDelete = useCallback(async () => {
    setPendingDelete(false)
    if (!draft?.id) return
    try {
      await deleteTemplate(draft.id)
      toast(t('Deleted'))
      loadDraft(null)
      setIssues([])
      await reload()
    } catch (e) {
      const text = questErrorText(questError(e), t)
      setError(text)
      toast(t('Error') + ': ' + text, 'error')
    }
  }, [draft, loadDraft, reload, t, toast])

  if (rows === null || catalog === null) return <div className="ga-loading">{t('Loading…')}</div>

  const serverIssuePaths = new Set(issues.map((i) => i.path))
  const allIssues = draft
    ? [...issues, ...clientIssues(draft, catalog.effects).filter((i) => !serverIssuePaths.has(i.path))]
    : issues

  return (
    <div className="ga-twocol">
      <ListPane id="quest-templates" label={t('Quest templates')}>
        <ListHeader title={t('Quest templates')} onNew={newTemplate} onCopy={copyTemplate}
          copyDisabled={!draft || !draft.id}
          extra={
            <>
              <select className="ga-input" value={filter} aria-label={t('Show templates')}
                onChange={(e) => setFilter(e.target.value as TemplateFilter)}>
                <option value="library">{t('Library')}</option>
                <option value="generated">{t('Generated')}</option>
                <option value="all">{t('All')}</option>
              </select>
              <button type="button" className="ga-btn ga-btn-sm" disabled={generateJobActive(job)}
                onClick={() => setGenerating(true)}>
                ✨ {t('Generate with LLM')}
              </button>
              <button type="button" className="ga-btn ga-btn-sm" title={t('Import a quest pack (ZIP)')}
                onClick={() => importFileRef.current?.click()}>
                {t('Import…')}
              </button>
              <input ref={importFileRef} type="file" accept=".zip" style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  e.target.value = ''
                  if (f) setImportSource({ file: f })
                }} />
            </>
          } />
        {job ? (
          generateJobActive(job) || job.state === 'done' ? (
            <div className="ga-hint" role="status" style={{ marginBottom: 8 }}>
              {generatePhaseLabel(job, t)}
            </div>
          ) : (
            <div className="ga-hint ga-quest-error" role="alert" style={{ marginBottom: 8 }}>
              <p>
                <strong>{t('Generation failed')}</strong>
                {job.error ? ` — ${job.error}` : ''}
              </p>
              {job.issues.length ? <IssueList issues={job.issues} /> : null}
              <button type="button" className="ga-btn ga-btn-sm" onClick={() => setJob(null)}>
                {t('Dismiss')}
              </button>
            </div>
          )
        ) : null}
        <ul className="ga-list">
          {rows.length === 0 ? (
            <li className="ga-list-empty">{t('No quest templates yet')}</li>
          ) : rows.map((row) => {
            const active = !!draft && draft.id === row.id
            return (
              <li key={row.id}>
                <button type="button" className={`ga-list-row${active ? ' is-active' : ''}`}
                  onClick={() => editTemplate(row)}>
                  <span className="ga-list-row-main">
                    <strong>{row.title || row.id}</strong>
                    {row.open_runs ? (
                      <span className="ga-list-row-sub">— {t('{n} open').replace('{n}', String(row.open_runs))}</span>
                    ) : null}
                  </span>
                  {row.origin && row.origin !== 'admin' ? (
                    <span className="ga-tag">{t(ORIGIN_LABELS[row.origin] || row.origin)}</span>
                  ) : null}
                  {row.kept === false ? (
                    <span className="ga-tag ga-status-paused">{t('Not kept')}</span>
                  ) : null}
                  <span className={`ga-tag${row.state === 'ready' ? ' ga-status-ok' : ''}`}>
                    {row.state === 'ready' ? t('Ready') : t('Draft')}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      </ListPane>

      <section className="ga-twocol-right">
        {draft ? (
          <>
            <DetailToolbar
              title={draft.id ? draft.title || draft.id : t('New quest template')}
              onSave={save}
              onDiscard={draft.id ? () => { void open(draft.id) } : undefined}
              onCancel={draft.id ? undefined : () => { loadDraft(null); setIssues([]); setError('') }}
              onDelete={draft.id ? () => setPendingDelete(true) : undefined}
              disabled={saving}
              saveDisabled={!canSave(draft, dirty)}
              dirty={dirty}
              extra={
                <>
                  {canKeep(draft) ? (
                    <button type="button" className="ga-btn ga-btn-sm"
                      disabled={dirty || saving}
                      title={dirty ? t('Save or discard your edits first') : undefined}
                      onClick={() => { void keep() }}>
                      {t('Keep')}
                    </button>
                  ) : null}
                  {draft.id && !(draft.origin !== 'admin' && draft.origin !== 'import' && !draft.kept) ? (
                    <>
                      <ExportButton endpoint={`/quests/templates/${encodeURIComponent(draft.id)}/export`}
                        filename={`quest-${draft.id}.zip`} disabled={dirty} />
                      <PublishButton packType="quest" entityId={draft.id} defaultName={draft.title || draft.id} />
                    </>
                  ) : null}
                  <button type="button" className="ga-btn ga-btn-sm"
                    disabled={!draft.id || dirty || draft.state !== 'ready' || saving}
                    title={draft.id && !dirty && draft.state === 'ready' ? undefined : t('Save the template as ready first')}
                    onClick={() => setStarting(true)}>
                    {t('Start run')}
                  </button>
                </>
              }
            />
            {error || (!stale && allIssues.length) ? (
              <div className="ga-hint ga-quest-error" role="alert">
                {error ? <p>{error}</p> : null}
                {stale ? (
                  <button type="button" className="ga-btn ga-btn-sm" onClick={reloadOpen}>{t('Reload')}</button>
                ) : null}
                {!stale && allIssues.length ? (
                  <IssueList issues={allIssues} />
                ) : null}
              </div>
            ) : null}
            <TemplateForm draft={draft} catalog={catalog} issues={allIssues}
              onPinRoles={() => setPinning(true)}
              onChange={(next) => setDraft(next)} onStructureChange={() => {
                setIssues([])
                setError((e) => (e === invalidMessage ? '' : e))
              }} />
          </>
        ) : (
          <div className="ga-placeholder">{t('Click a quest template or create a new one.')}</div>
        )}
      </section>

      <ConfirmDialog
        open={pendingDelete}
        title={t('Delete quest template')}
        message={t('Quest template "{name}" is deleted. Runs that already ended keep their own copy.')
          .replace('{name}', draft ? draft.title || draft.id : '')}
        confirmLabel={t('Delete')}
        danger
        onConfirm={() => { void doDelete() }}
        onClose={() => setPendingDelete(false)}
      />
      <GenerateDialog open={generating} onClose={() => setGenerating(false)}
        onSubmitted={(taskId) => {
          setJob({
            task_id: taskId, status: 'pending', phase: '', state: '', ok: false,
            template_id: '', title: '', bindings: {}, issues: [], error: null,
          })
        }} />
      {draft && draft.id ? (
        <StartRunDialog open={starting} templateId={draft.id} title={draft.title || draft.id} roles={draft.roles}
          initialBindings={proposed[draft.id] || pinnedBindings}
          onClose={() => setStarting(false)}
          onStarted={() => {
            setStarting(false)
            toast(t('Run started'))
            void reload()
            onStarted?.()
          }} />
      ) : null}
      {draft ? (
        <StartRunDialog open={pinning} templateId={draft.id} title={draft.title || draft.id} roles={draft.roles}
          initialBindings={pinnedBindings} submitLabel={t('Pin')} allowPartial
          onClose={() => setPinning(false)} onStarted={() => setPinning(false)}
          onSubmitBindings={(bindings) => {
            setPinning(false)
            setDraft({ ...draft, dependencies: Object.entries(bindings).map(([role, binding]) => ({ role, binding })) })
          }} />
      ) : null}
      <QuestImportDialog source={importSource} onClose={() => setImportSource(null)}
        onImported={(res) => {
          setImportSource(null)
          void reload()
          if (res.type === 'quest' && res.id) void open(res.id)
          else if (res.type === 'story') toast(t('The story is in the Stories tab as a draft.'))
        }} />
      {discardDialog}
    </div>
  )
}
