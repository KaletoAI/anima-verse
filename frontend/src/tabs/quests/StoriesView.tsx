import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ConfirmDialog, Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { loadCharacters } from '../../lib/refs'
import type { CharacterRef } from '../../lib/refs'
import { DetailToolbar } from '../../components/DetailToolbar'
import { ListHeader } from '../../components/ListHeader'
import { ListPane } from '../../components/ListPane'
import { StartRunDialog } from './StartRunDialog'
import { QuestImportDialog } from './QuestImportDialog'
import { ExportButton, PublishButton } from '../../components/ImportExport'
import {
  approveChapter, createStory, deleteStory, fetchStories, fetchStory, fetchTemplate, questError, storyAction,
  updateStory,
} from './api'
import type { PackSource, StoryChapterQuest, StoryDetail, StoryFrame, StoryListRow } from './api'
import { questErrorText } from './questsModel'
import type { Role } from './questsModel'
import type { PaneGuard } from './TemplatesView'

type Bindings = Record<string, Record<string, string>>

/** The role editor of one quest of an awaiting chapter. */
interface BindingEdit { templateId: string; title: string; roles: Role[]; initial: Bindings }

const POLL_INTERVAL_MS = 15_000
const MAX_CHAPTERS = 12
const MAX_TEXT_CHARS = 4000
const MAX_GOAL_CHARS = 1000

const STORY_STATE_LABELS: Record<string, string> = {
  draft: 'Draft',
  running: 'Running',
  halted: 'Halted',
  finished: 'Finished',
  stopped: 'Stopped',
}

const CHAPTER_STATE_LABELS: Record<string, string> = {
  pending: 'Being written',
  awaiting: 'Awaiting approval',
  open: 'Open',
  ended: 'Ended',
  failed: 'Failed',
  halted: 'Halted',
}

const RUN_STATE_LABELS: Record<string, string> = {
  preparing: 'Preparing',
  hidden: 'Hidden',
  open: 'Open',
  done: 'Done',
  failed: 'Failed',
  cancelled: 'Cancelled',
  broken: 'Broken',
}

function tagClass(state: string): string {
  if (['running', 'open', 'done', 'ended', 'finished', 'ready'].includes(state)) return 'ga-tag ga-status-ok'
  if (['halted', 'failed', 'broken'].includes(state)) return 'ga-tag ga-tag-missing'
  return 'ga-tag ga-status-paused'
}

function emptyFrame(): StoryFrame {
  return { title: '', premise: '', direction: '', cast_names: [], chapters: [{ goal: '', quests: 1 }], approval: 'auto' }
}

function frameOf(d: StoryDetail): StoryFrame {
  return {
    title: d.title, premise: d.premise, direction: d.direction, cast_names: [...d.cast_names],
    chapters: d.chapters.map((c) => ({ goal: c.goal, quests: c.quests })), approval: d.approval,
  }
}

/**
 * Quest stories (stage 4): the admin writes the FRAME — title, premise, where the story wants to go, an optional
 * cast and a fixed list of chapter goals (1–3 quests each) — and starts it. The chapters are written by the LLM
 * during play from the frame and the summaries of the earlier chapters; with approval "manual" each written chapter
 * waits here for Approve (its generated templates can be edited under Templates → Generated before that).
 * The chapters a started story already reached are read-only; later goals stay editable.
 */
export function StoriesView({ onGuard }: { onGuard?: (guard: PaneGuard | null) => void }) {
  const { t, lang } = useI18n()
  const { toast } = useToast()
  const [rows, setRows] = useState<StoryListRow[]>([])
  const [importSource, setImportSource] = useState<PackSource | null>(null)
  const importFileRef = useRef<HTMLInputElement | null>(null)
  const [detail, setDetail] = useState<StoryDetail | null>(null)
  const [frame, setFrame] = useState<StoryFrame | null>(null)
  const [saved, setSaved] = useState<string>('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [characters, setCharacters] = useState<CharacterRef[]>([])
  const [castPick, setCastPick] = useState('')
  const [askDelete, setAskDelete] = useState(false)
  const [askStop, setAskStop] = useState(false)
  const [pendingGo, setPendingGo] = useState<(() => void) | null>(null)
  /** The revision the frame in the editor was loaded at: Save sends it, so a frame edited elsewhere meanwhile is a
   *  409 `stale` instead of being overwritten (the poll refreshes `detail` but never the frame while it is dirty). */
  const [baseRevision, setBaseRevision] = useState(0)
  /** Bindings the admin chose for quests of the awaiting chapter (template id -> bindings), sent with Approve. */
  const [overrides, setOverrides] = useState<Record<string, Bindings>>({})
  const [bindingEdit, setBindingEdit] = useState<BindingEdit | null>(null)

  const dirty = !!frame && JSON.stringify(frame) !== saved
  // The poll reads these when its answer arrives, not when it was sent.
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty
  const openIdRef = useRef<string>('')

  const reloadList = useCallback(async () => {
    try { setRows(await fetchStories()) } catch (e) { setError(questErrorText(questError(e), t)) }
  }, [t])

  const show = useCallback((d: StoryDetail, keepDraft = false) => {
    if (openIdRef.current !== d.id) setOverrides({})
    openIdRef.current = d.id
    setDetail(d)
    if (!keepDraft) {
      const f = frameOf(d)
      setFrame(f)
      setSaved(JSON.stringify(f))
      setBaseRevision(d.revision)
    }
  }, [])

  const open = useCallback(async (id: string) => {
    try {
      show(await fetchStory(id, lang))
      setError('')
    } catch (e) {
      setError(questErrorText(questError(e), t))
    }
  }, [lang, show, t])

  useEffect(() => {
    void reloadList()
    loadCharacters().then(setCharacters).catch(() => setCharacters([]))
  }, [reloadList])

  // A running story changes on its own (chapters written, runs ended): poll the list and the open story.
  useEffect(() => {
    const id = window.setInterval(() => {
      void reloadList()
      if (detail && detail.id && (detail.state === 'running' || detail.state === 'halted')) {
        const wanted = detail.id
        fetchStory(wanted, lang).then((d) => {
          // Another story was opened meanwhile: this answer is for nobody.
          if (openIdRef.current !== wanted) return
          show(d, dirtyRef.current)
        }).catch(() => { /* next poll */ })
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [detail, lang, reloadList, show])

  const guard = useCallback<PaneGuard>((go) => {
    if (dirty) setPendingGo(() => go)
    else go()
  }, [dirty])

  useEffect(() => {
    onGuard?.(guard)
    return () => onGuard?.(null)
  }, [guard, onGuard])

  const inWorld = useMemo(
    () => characters.filter((c) => !c.temporary && c.status !== 'dormant' && c.status !== 'pooled'),
    [characters],
  )

  const reached = detail && detail.state !== 'draft' ? detail.current_chapter + 1 : 0
  const patch = (p: Partial<StoryFrame>) => setFrame((f) => (f ? { ...f, ...p } : f))
  const setChapter = (i: number, p: Partial<StoryFrame['chapters'][number]>) => setFrame((f) => {
    if (!f) return f
    const chapters = f.chapters.map((c, k) => (k === i ? { ...c, ...p } : c))
    return { ...f, chapters }
  })
  const moveChapter = (i: number, dir: -1 | 1) => setFrame((f) => {
    if (!f) return f
    const j = i + dir
    if (j < reached || j >= f.chapters.length) return f
    const chapters = [...f.chapters]
    ;[chapters[i], chapters[j]] = [chapters[j], chapters[i]]
    return { ...f, chapters }
  })

  const newStory = () => guard(() => {
    openIdRef.current = ''
    setOverrides({})
    setDetail(null)
    const f = emptyFrame()
    setFrame(f)
    setSaved('')
    setError('')
  })

  const save = async () => {
    if (!frame || busy) return
    setBusy(true)
    try {
      const d = detail ? await updateStory(detail.id, frame, baseRevision, lang) : await createStory(frame, lang)
      show(d)
      setError('')
      toast(t('Saved'), 'success')
      await reloadList()
    } catch (e) {
      setError(questErrorText(questError(e), t))
    } finally {
      setBusy(false)
    }
  }

  const act = async (action: 'start' | 'stop' | 'retry') => {
    if (!detail || busy) return
    setBusy(true)
    try {
      show(await storyAction(detail.id, action, lang), dirty)
      setError('')
      toast(action === 'start' ? t('Story started') : action === 'stop' ? t('Story stopped') : t('Retry started'), 'success')
      await reloadList()
    } catch (e) {
      setError(questErrorText(questError(e), t))
    } finally {
      setBusy(false)
    }
  }

  const approve = async (idx: number) => {
    if (!detail || busy) return
    setBusy(true)
    try {
      show(await approveChapter(detail.id, idx, overrides, lang), dirty)
      setOverrides({})
      setError('')
      toast(t('Chapter opened'), 'success')
    } catch (e) {
      setError(questErrorText(questError(e), t))
    } finally {
      setBusy(false)
    }
  }

  const editBindings = async (q: StoryChapterQuest) => {
    try {
      const tpl = await fetchTemplate(q.template_id)
      setBindingEdit({
        templateId: q.template_id, title: q.title || q.template_id,
        roles: (Array.isArray(tpl.roles) ? tpl.roles : []) as Role[],
        initial: overrides[q.template_id] || q.bindings || {},
      })
    } catch (e) {
      setError(questErrorText(questError(e), t))
    }
  }

  const doDelete = async () => {
    setAskDelete(false)
    if (!detail) return
    try {
      await deleteStory(detail.id)
      openIdRef.current = ''
      setDetail(null)
      setFrame(null)
      setSaved('')
      toast(t('Story deleted'), 'success')
      await reloadList()
    } catch (e) {
      setError(questErrorText(questError(e), t))
    }
  }

  const active = !!detail && (detail.state === 'running' || detail.state === 'halted')
  const currentRow = detail?.chapter_rows.find((c) => c.idx === detail.current_chapter)
  const canRetry = !!detail && (detail.state === 'halted' || (detail.state === 'running'
    && ['failed', 'awaiting', 'halted'].includes(currentRow?.state || '')))
  const frameLocked = !!detail && detail.state !== 'draft' && !active

  return (
    <div className="ga-twocol">
      <ListPane id="quest-stories" label={t('Stories')}>
        <ListHeader title={t('Stories')} onNew={newStory}
          extra={
            <>
              <button type="button" className="ga-btn ga-btn-sm" title={t('Import a story pack (ZIP)')}
                onClick={() => importFileRef.current?.click()}>{t('Import…')}</button>
              <input ref={importFileRef} type="file" accept=".zip" style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  e.target.value = ''
                  if (f) setImportSource({ file: f })
                }} />
            </>
          } />
        <ul className="ga-list">
          {rows.length === 0 ? (
            <li className="ga-list-empty">{t('No stories yet')}</li>
          ) : rows.map((row) => (
            <li key={row.id}>
              <button type="button" className={`ga-list-row${detail?.id === row.id ? ' is-active' : ''}`}
                onClick={() => guard(() => { void open(row.id) })}>
                <span className="ga-list-row-main">
                  <strong>{row.title || row.id}</strong>
                  {row.state !== 'draft' ? (
                    <span className="ga-list-row-sub">
                      — {t('Chapter {n} of {m}').replace('{n}', String(row.current_chapter + 1)).replace('{m}', String(row.chapters))}
                    </span>
                  ) : null}
                </span>
                <span className={tagClass(row.state)}>{t(STORY_STATE_LABELS[row.state] || row.state)}</span>
              </button>
            </li>
          ))}
        </ul>
      </ListPane>

      <section className="ga-twocol-right">
        {frame ? (
          <>
            <DetailToolbar
              title={detail ? detail.title || detail.id : t('New story')}
              onSave={frameLocked ? undefined : () => { void save() }}
              onCancel={() => { if (detail) void open(detail.id); else { setFrame(null); setSaved('') } }}
              onDelete={detail && !active ? () => setAskDelete(true) : undefined}
              disabled={busy}
              saveDisabled={!dirty || !frame.title.trim()}
              dirty={dirty}
              extra={detail ? (
                <>
                  {detail.state === 'draft' ? (
                    <button type="button" className="ga-btn ga-btn-sm" disabled={busy || dirty}
                      title={dirty ? t('Save the story first') : undefined}
                      onClick={() => { void act('start') }}>▶ {t('Start story')}</button>
                  ) : null}
                  {canRetry ? (
                    <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
                      onClick={() => { void act('retry') }}>{t('Write chapter again')}</button>
                  ) : null}
                  {active ? (
                    <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" disabled={busy}
                      onClick={() => setAskStop(true)}>{t('Stop story')}</button>
                  ) : null}
                  <ExportButton endpoint={`/quests/stories/${encodeURIComponent(detail.id)}/export`}
                    filename={`story-${detail.id}.zip`} disabled={dirty} />
                  <PublishButton packType="story" entityId={detail.id} defaultName={detail.title || detail.id} />
                </>
              ) : null}
            />
            <div className="ga-page-scroll ga-form ga-quest-form">
              {error ? <p className="ga-quest-error" role="alert">{error}</p> : null}
              {detail ? (
                <p className="ga-form-hint">
                  <span className={tagClass(detail.state)}>{t(STORY_STATE_LABELS[detail.state] || detail.state)}</span>{' '}
                  {t('At most {n} stories run at once (Setup → Story & events).').replace('{n}', String(detail.max_running))}
                </p>
              ) : null}
              {detail && detail.issues.length ? (
                <div className="ga-quest-error" role="alert">
                  <ul>{detail.issues.map((i, n) => <li key={n}>{t(i.message)}</li>)}</ul>
                </div>
              ) : null}
              <div className="ga-form-row">
                <Field label={t('Title')}>
                  <input className="ga-input" value={frame.title} maxLength={MAX_TEXT_CHARS} disabled={frameLocked}
                    onChange={(e) => patch({ title: e.target.value })} />
                </Field>
                <Field label={t('Approval')}>
                  <select className="ga-input" value={frame.approval} disabled={frameLocked}
                    onChange={(e) => patch({ approval: e.target.value as StoryFrame['approval'] })}>
                    <option value="auto">{t('Chapters open by themselves')}</option>
                    <option value="manual">{t('I approve each chapter')}</option>
                  </select>
                </Field>
              </div>
              <Field label={t('Premise')}>
                <textarea className="ga-textarea" rows={3} maxLength={MAX_TEXT_CHARS} value={frame.premise}
                  disabled={frameLocked} placeholder={t('What the story is about and how it begins')}
                  onChange={(e) => patch({ premise: e.target.value })} />
              </Field>
              <Field label={t('Where the story wants to go')}>
                <textarea className="ga-textarea" rows={2} maxLength={MAX_TEXT_CHARS} value={frame.direction}
                  disabled={frameLocked} onChange={(e) => patch({ direction: e.target.value })} />
              </Field>
              <Field label={t('Cast')}>
                <div className="ga-quest-picker">
                  <div>
                    {frame.cast_names.length ? frame.cast_names.map((name) => (
                      <span key={name} className="ga-tag" style={{ marginRight: 4 }}>
                        {name}
                        {!frameLocked ? (
                          <button type="button" className="ga-btn ga-btn-sm" aria-label={t('Remove')}
                            onClick={() => patch({ cast_names: frame.cast_names.filter((n) => n !== name) })}>×</button>
                        ) : null}
                      </span>
                    )) : <span className="ga-form-hint">{t('No cast — the chapters pick their characters freely.')}</span>}
                  </div>
                  {!frameLocked ? (
                    <div className="ga-form-row">
                      <select className="ga-input" value={castPick} aria-label={t('Add to the cast')}
                        onChange={(e) => setCastPick(e.target.value)}>
                        <option value="">{t('— add a character —')}</option>
                        {inWorld.filter((c) => !frame.cast_names.includes(c.name)).map((c) => (
                          <option key={c.name} value={c.name}>{c.display_name || c.name}</option>
                        ))}
                      </select>
                      <button type="button" className="ga-btn ga-btn-sm" disabled={!castPick}
                        onClick={() => { patch({ cast_names: [...frame.cast_names, castPick] }); setCastPick('') }}>
                        + {t('Add')}
                      </button>
                    </div>
                  ) : null}
                </div>
              </Field>

              <h4>{t('Chapter goals')}</h4>
              {frame.chapters.map((ch, i) => {
                const fixed = frameLocked || i < reached
                return (
                  <div key={i} className="ga-quest-step">
                    <div className="ga-form-row">
                      <Field label={t('Chapter {n}').replace('{n}', String(i + 1))}>
                        <textarea className="ga-textarea" rows={2} maxLength={MAX_GOAL_CHARS} value={ch.goal}
                          disabled={fixed} onChange={(e) => setChapter(i, { goal: e.target.value })} />
                      </Field>
                      <Field label={t('Quests')}>
                        <select className="ga-input ga-quest-num" value={ch.quests} disabled={fixed}
                          onChange={(e) => setChapter(i, { quests: Number(e.target.value) })}>
                          {[1, 2, 3].map((n) => <option key={n} value={n}>{n}</option>)}
                        </select>
                      </Field>
                      {!fixed ? (
                        <div className="ga-quest-move">
                          <button type="button" className="ga-btn ga-btn-sm" disabled={i <= reached}
                            aria-label={t('Move up')} onClick={() => moveChapter(i, -1)}>↑</button>
                          <button type="button" className="ga-btn ga-btn-sm" disabled={i >= frame.chapters.length - 1}
                            aria-label={t('Move down')} onClick={() => moveChapter(i, 1)}>↓</button>
                          <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" aria-label={t('Remove')}
                            onClick={() => patch({ chapters: frame.chapters.filter((_, k) => k !== i) })}>×</button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                )
              })}
              {!frameLocked && frame.chapters.length < MAX_CHAPTERS ? (
                <div>
                  <button type="button" className="ga-btn ga-btn-sm"
                    onClick={() => patch({ chapters: [...frame.chapters, { goal: '', quests: 1 }] })}>
                    + {t('Add chapter')}
                  </button>
                </div>
              ) : null}

              {detail && detail.chapter_rows.length ? (
                <>
                  <h4>{t('Story so far')}</h4>
                  {detail.chapter_rows.map((ch) => (
                    <div key={ch.idx} className="ga-quest-step ga-quest-run-detail">
                      <div>
                        <strong>{t('Chapter {n}').replace('{n}', String(ch.idx + 1))}</strong>{' '}
                        <span className={tagClass(ch.state)}>{t(CHAPTER_STATE_LABELS[ch.state] || ch.state)}</span>
                        {ch.opened_label ? <span className="ga-form-hint"> — {t('opened')} {ch.opened_label}</span> : null}
                        {ch.ended_label ? <span className="ga-form-hint"> — {t('ended')} {ch.ended_label}</span> : null}
                      </div>
                      <p className="ga-form-hint">{ch.goal}</p>
                      {ch.quests.length ? (
                        <ul>
                          {ch.quests.map((q, n) => (
                            <li key={n}>
                              {q.title || q.template_id}{' '}
                              {q.template_exists ? (
                                <span className={tagClass(q.template_state)}>
                                  {q.template_state === 'ready' ? t('Ready') : t('Draft')}
                                </span>
                              ) : <span className="ga-tag ga-tag-missing">{t('Template gone')}</span>}
                              {q.run_state ? (
                                <>{' '}<span className={tagClass(q.run_state)}>{t(RUN_STATE_LABELS[q.run_state] || q.run_state)}</span></>
                              ) : null}
                              {ch.state === 'awaiting' && ch.idx === detail.current_chapter && q.template_exists ? (
                                <>
                                  {' '}
                                  <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
                                    onClick={() => { void editBindings(q) }}>{t('Roles…')}</button>
                                  {overrides[q.template_id] ? <>{' '}<span className="ga-tag">{t('changed')}</span></> : null}
                                </>
                              ) : null}
                              {q.issues.length ? (
                                <ul className="ga-quest-error">
                                  {q.issues.map((i, k) => <li key={k}><code>{i.path || '—'}</code> {t(i.message)}</li>)}
                                </ul>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                      {ch.issues.length ? (
                        <div className="ga-quest-error" role="alert">
                          <ul>{ch.issues.map((i, k) => <li key={k}><code>{i.path || '—'}</code> {t(i.message)}</li>)}</ul>
                        </div>
                      ) : null}
                      {ch.summary ? <p><em>{ch.summary}</em></p> : null}
                      {ch.state === 'awaiting' && detail.state === 'running' && ch.idx === detail.current_chapter ? (
                        <div className="ga-form-row">
                          <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={busy}
                            onClick={() => { void approve(ch.idx) }}>{t('Approve chapter')}</button>
                          <span className="ga-form-hint">
                            {t('Fix its quests under Templates → Generated and their roles with Roles… first, or write the chapter again; Approve starts every quest of the chapter.')}
                          </span>
                        </div>
                      ) : null}
                    </div>
                  ))}
                </>
              ) : null}
            </div>
          </>
        ) : (
          <div className="ga-placeholder">
            {t('A story is a frame of chapter goals; its chapters are written during play from what happened before.')}
          </div>
        )}
      </section>

      <StartRunDialog
        open={!!bindingEdit}
        templateId={bindingEdit?.templateId || ''}
        title={bindingEdit?.title || ''}
        roles={bindingEdit?.roles || []}
        initialBindings={bindingEdit?.initial}
        submitLabel={t('Use these roles')}
        onSubmitBindings={(b) => {
          const tid = bindingEdit?.templateId
          if (tid) setOverrides((prev) => ({ ...prev, [tid]: b }))
          setBindingEdit(null)
        }}
        onClose={() => setBindingEdit(null)}
        onStarted={() => setBindingEdit(null)}
      />
      <QuestImportDialog source={importSource} onClose={() => setImportSource(null)}
        onImported={(res) => {
          setImportSource(null)
          void reloadList()
          if (res.type === 'story' && res.id) void open(res.id)
          else toast(t('The quest is in the Templates tab.'))
        }} />
      <ConfirmDialog open={askDelete} title={t('Delete story')}
        message={t('The story "{name}" and its chapters are deleted; generated quests that never ran go with it.')
          .replace('{name}', detail ? detail.title || detail.id : '')}
        confirmLabel={t('Delete')} danger
        onConfirm={() => { void doDelete() }} onClose={() => setAskDelete(false)} />
      <ConfirmDialog open={askStop} title={t('Stop story')}
        message={t('The story writes no more chapters and the open quests of its chapters are cancelled.')}
        confirmLabel={t('Stop story')} danger
        onConfirm={() => { setAskStop(false); void act('stop') }} onClose={() => setAskStop(false)} />
      <ConfirmDialog open={!!pendingGo} title={t('Discard unsaved changes?')}
        message={t('The open entry has changes that were never saved. Continuing discards them.')}
        confirmLabel={t('Discard')} danger
        onConfirm={() => { const go = pendingGo; setPendingGo(null); setFrame(null); setSaved(''); openIdRef.current = ''; go?.() }}
        onClose={() => setPendingGo(null)} />
    </div>
  )
}
