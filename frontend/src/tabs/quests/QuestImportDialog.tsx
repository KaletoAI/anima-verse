import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { importPack, importPreview, importSuggest, questError } from './api'
import type { ImportPreview, ImportRole, PackSource } from './api'
import { IssueList } from './IssueList'
import { questErrorText } from './questsModel'
import type { Issue, Role, RoleKind } from './questsModel'
import { StartRunDialog } from './StartRunDialog'

/**
 * Import a quest or story pack (quest stage 5): the preview lists every role — pinned to an entity this world has,
 * missing (the pack and the catalog that offers it are named; the admin may rebind it to another entity here), or
 * open — plus unknown catalog types. Open roles and rebound missing roles are bound in the role picker (Suggest asks
 * the tool LLM first; its proposal is only a default). Import stays disabled while anything refuses it; the server
 * checks the same again (422 `refused`).
 */
export function QuestImportDialog({ source, onClose, onImported }: {
  source: PackSource | null
  onClose: () => void
  onImported: (result: { type: 'quest' | 'story'; id: string }) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [picks, setPicks] = useState<Record<string, Record<string, string>>>({})
  const [rebindKeys, setRebindKeys] = useState<string[]>([])
  const [issues, setIssues] = useState<Issue[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [binding, setBinding] = useState(false)

  useEffect(() => {
    setPreview(null); setPicks({}); setRebindKeys([]); setIssues([]); setError('')
    if (!source) return
    let live = true
    setBusy(true)
    importPreview(source)
      .then((p) => { if (live) setPreview(p) })
      .catch((e) => { if (live) setError(questErrorText(questError(e), t)) })
      .finally(() => { if (live) setBusy(false) })
    return () => { live = false }
  }, [source, t])

  const openRoles = useMemo(() => (preview?.roles || []).filter((r) => r.status === 'open'), [preview])
  const rebindSet = useMemo(() => new Set(rebindKeys), [rebindKeys])
  const pickerRoles: Role[] = useMemo(
    () => (preview?.roles || [])
      .filter((r) => r.status === 'open' || (r.status === 'missing' && rebindSet.has(r.key)))
      .map((r) => ({ key: r.key, kind: r.kind as RoleKind, description: r.description })),
    [preview, rebindSet],
  )
  const activePreviewIssues = useMemo(
    () => (preview?.issues || []).filter((i) => {
      if (i.code === 'missing_dependency' && i.path.startsWith('roles.')) {
        const key = i.path.slice('roles.'.length)
        if (picks[key]) return false
      }
      return true
    }),
    [preview, picks],
  )
  const unfixable = useMemo(
    () => (preview?.issues || []).some((i) => i.code !== 'missing_dependency'),
    [preview],
  )
  const initial = useMemo(() => (Object.keys(picks).length ? picks : undefined), [picks])

  if (!source) return null
  const complete = (preview?.roles || []).every(
    (r) => (r.status !== 'open' && r.status !== 'missing') || Boolean(picks[r.key]),
  )

  const suggest = async () => {
    setBusy(true); setError('')
    try {
      const res = await importSuggest(source)
      setPicks((prev) => ({ ...res.bindings, ...prev }))
      if (!Object.keys(res.bindings).length) toast(t('No suggestion fits; bind the roles yourself.'), 'error')
    } catch (e) {
      setError(questErrorText(questError(e), t))
    } finally {
      setBusy(false)
    }
  }

  const doImport = async () => {
    setBusy(true); setIssues([]); setError('')
    try {
      const res = await importPack(source, picks)
      const id = String((res.type === 'quest' ? res.template?.id : res.story?.id) || '')
      toast(res.type === 'quest' ? t('Quest imported') : t('Story imported'))
      onImported({ type: res.type, id })
    } catch (e) {
      const err = questError(e)
      if (err.code === 'refused') { setIssues(err.issues); setError(t('The import was refused:')) }
      else setError(questErrorText(err, t))
    } finally {
      setBusy(false)
    }
  }

  const kindLabel: Record<string, string> = {
    character: t('Character'), location: t('Location'), room: t('Room'), item: t('Item'),
  }
  const status = (r: ImportRole) => {
    if (r.status === 'pinned') return <span>{t('Pinned')}: {r.label || r.key}</span>
    const b = picks[r.key]
    if (r.status === 'missing') {
      if (b) return <span>{Object.values(b).join(' / ')}</span>
      return (
        <>
          <span style={{ color: '#f85149' }}>
            {t('Missing')}: {r.pack_id}{r.label ? ` (${r.label})` : ''}
            {r.offered_by.length ? <> — {t('offered by {list}').replace('{list}', r.offered_by.join(', '))}</> : null}
          </span>
          {r.rebindable ? (
            <>
              {' '}
              <button className="ga-btn ga-btn-sm" type="button" disabled={busy}
                onClick={() => {
                  setRebindKeys((prev) => (prev.includes(r.key) ? prev : [...prev, r.key]))
                  setBinding(true)
                }}>
                {t('Bind another…')}
              </button>
            </>
          ) : null}
        </>
      )
    }
    return b ? <span>{Object.values(b).join(' / ')}</span> : <span style={{ color: '#e0a356' }}>{t('Not bound yet')}</span>
  }

  return createPortal(
    <div className="ga-modal-backdrop">
      <div className="ga-modal" role="dialog" aria-label={t('Import quest')} style={{ maxWidth: 760 }}>
        <div className="ga-modal-header">
          <span>{preview?.type === 'story' ? t('Import story') : t('Import quest')}{preview ? `: ${preview.name}` : ''}</span>
          <button type="button" className="ga-modal-close" onClick={onClose}>×</button>
        </div>
        <div className="ga-modal-body ga-form">
          {busy && !preview ? <p className="ga-form-hint">{t('Reading the pack…')}</p> : null}
          {preview?.summary ? <p className="ga-form-hint">{preview.summary}</p> : null}
          {preview ? preview.roles.map((r) => (
            <div key={r.key} className="ga-form-row" style={{ gap: 8, alignItems: 'baseline' }}>
              <code style={{ minWidth: 90 }}>{r.key}</code>
              <span style={{ minWidth: 70 }}>{kindLabel[r.kind] || r.kind}</span>
              <span style={{ flex: 1 }}>{r.description}</span>
              <span style={{ flex: 1 }}>{status(r)}</span>
            </div>
          )) : null}
          {preview && preview.roles.length === 0 ? <p className="ga-form-hint">{t('This quest has no roles to bind.')}</p> : null}
          {preview?.props.length ? (
            <p className="ga-form-hint">
              {t('Props in the pack: {list}').replace('{list}', preview.props.map(
                (p) => p.prop_id + (p.present ? ` (${t('already here')})` : '')).join(', '))}
            </p>
          ) : null}
          {preview?.validation.length ? (
            <p className="ga-form-hint">{t('The quest has authoring issues; it is imported as a draft.')}</p>
          ) : null}
          {activePreviewIssues.length ? (
            <div className="ga-quest-error" role="alert">
              <p>{t('This pack cannot be imported here:')}</p>
              <IssueList issues={activePreviewIssues} />
            </div>
          ) : null}
          {error ? (
            <div className="ga-quest-error" role="alert">
              <p>{error}</p>
              {issues.length ? <IssueList issues={issues} /> : null}
            </div>
          ) : null}
        </div>
        <div className="ga-modal-footer" style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
          {openRoles.length && !unfixable ? (
            <button className="ga-btn ga-btn-sm" type="button" disabled={busy} onClick={() => { void suggest() }}>{t('Suggest')}</button>
          ) : null}
          {pickerRoles.length && !unfixable ? (
            <button className="ga-btn ga-btn-sm" type="button" disabled={busy} onClick={() => setBinding(true)}>{t('Bind roles…')}</button>
          ) : null}
          <button className="ga-btn ga-btn-sm" type="button" onClick={onClose}>{t('Cancel')}</button>
          <button className="ga-btn ga-btn-sm ga-btn-primary" type="button"
            disabled={busy || !preview || activePreviewIssues.length > 0 || !complete}
            onClick={() => { void doImport() }}>{busy && preview ? t('Importing…') : t('Import')}</button>
        </div>
      </div>
      <StartRunDialog open={binding} templateId="" title={preview?.name || ''} roles={pickerRoles}
        initialBindings={initial} submitLabel={t('Use')}
        onClose={() => setBinding(false)} onStarted={() => setBinding(false)}
        onSubmitBindings={(b) => { setPicks((prev) => ({ ...prev, ...b })); setBinding(false) }} />
    </div>,
    document.body,
  )
}
