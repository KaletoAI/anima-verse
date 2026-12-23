import { useCallback, useEffect, useState } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost } from '../../lib/api'
import { formatDateTime, useClockSettings } from '../../lib/clockFormat'
import { formatBytes } from '../../lib/formatBytes'

/** GET /admin/build-export. `number` is null while no export was ever finished. */
interface BuildExportState {
  /** Exports follow the build by themselves. */
  enabled: boolean
  number: number | null
  created_at: string
  files: number
  bytes: number
  /** Everybody but temporary NPCs; `refusal` is "" for an accepted one, else the reason. */
  characters: Array<{ name: string; refusal: string }>
  /** Places that lost an entry condition because it names a character that is not accepted. */
  dropped_conditions: Array<{ id: string; name: string; conditions: number }>
  /** Items that look like a quest made them although nothing proves it. */
  suspects: Array<{ id: string; name: string }>
  run_open: boolean
}

const URL = '/admin/build-export'

/**
 * Game-Admin → Setup → Build export: write the build state of this world as one export and see the last one. It has no
 * part in the Setup toolbar: nothing here is a setting, both buttons act at once.
 */
export function BuildExport() {
  const { t } = useI18n()
  const clock = useClockSettings()
  const [state, setState] = useState<BuildExportState | null>(null)
  const [loadError, setLoadError] = useState('')
  const [busy, setBusy] = useState<'' | 'write' | 'mark'>('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [ticked, setTicked] = useState<string[]>([])

  const load = useCallback(async () => {
    try {
      setState(await apiGet<BuildExportState>(URL))
      setLoadError('')
    } catch (e) {
      setLoadError((e as Error).message)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  /** One button's work: its answer or its refusal stays on the page, and the page shows the state after it. */
  const act = async (kind: 'write' | 'mark', work: () => Promise<string>) => {
    setBusy(kind)
    setError('')
    setMessage('')
    try {
      setMessage(await work())
    } catch (e) {
      setError((e as Error).message)
    }
    await load()
    setBusy('')
  }

  const writeExport = () => act('write', async () => {
    const result = await apiPost<{ number: number; written: boolean }>(URL, {})
    return result.written ? t('Build export {number} is written.').replace('{number}', String(result.number))
      : t('Nothing has changed since the last export.')
  })

  const markPlayMade = () => act('mark', async () => {
    const { marked } = await apiPost<{ marked: number }>(`${URL}/play-made`, { ids: ticked })
    setTicked([])
    return t('Marked as made in play: {count}').replace('{count}', String(marked))
  })

  if (loadError) return <div className="ga-form">
    <p role="alert" className="ga-status-danger">{t('Failed to load')}: {loadError}</p>
    <div><button type="button" className="ga-btn ga-btn-sm" onClick={() => void load()}>{t('Reload')}</button></div>
  </div>
  if (!state) return <div>{t('Loading…')}</div>

  const refused = state.characters.filter((c) => c.refusal)

  return (
    <div className="ga-form" style={{ fontSize: 13 }}>
      <p className="ga-hint">
        {t('A build export is a copy of what has been built in this world: places, props, items, rules, quests and world settings. It contains no play progress, no users and no passwords.')}
      </p>
      {state.number === null ? <p>{t('No build export has been written yet.')}</p> : <>
        <div className="ga-atm-grid">
          <Field label={t('Last export')}><span>{t('No. {number}').replace('{number}', String(state.number))}</span></Field>
          <Field label={t('Written at')}><span>{formatDateTime(state.created_at, clock)}</span></Field>
          <Field label={t('Files')}><span>{state.files.toLocaleString()}</span></Field>
          <Field label={t('Size')}><span>{formatBytes(state.bytes) || '0 B'}</span></Field>
        </div>
        {state.enabled && <p className="ga-hint">
          {t('The export now follows changes by itself, including after a World Dev run.')}
        </p>}
      </>}
      {state.run_open && <p className="ga-field-warn">
        {t('A World Dev run is open. An export can be written once it is accepted or discarded.')}
      </p>}
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
        <button type="button" className="ga-btn ga-btn-primary" disabled={busy !== ''} onClick={() => void writeExport()}>
          {busy === 'write' ? t('Writing the export…') : t('Write build export')}
        </button>
        {busy === 'write' && <span role="status" className="ga-hint">{t('A large world takes a while.')}</span>}
        {message && <span role="status" className="ga-status-ok">{message}</span>}
        {error && <span role="alert" className="ga-status-danger">{error}</span>}
      </div>

      {refused.length > 0 && <section className="ga-fieldset">
        <div className="ga-fieldset-title">{t('Characters that are not accepted')}</div>
        <p className="ga-form-hint">
          {t('A character is accepted only when its age is a plain number of 18 or more. The export names the others with the reason and nothing else.')}
        </p>
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {refused.map((c) => <li key={c.name}>{c.name} <span className="ga-sched-muted">— {t(c.refusal)}</span></li>)}
        </ul>
      </section>}

      {state.dropped_conditions.length > 0 && <section className="ga-fieldset">
        <div className="ga-fieldset-title">{t('Places that lost an entry condition')}</div>
        <p className="ga-form-hint">
          {t('In the export these places lack the conditions that name a character who is not accepted. They may be open there although they are locked here.')}
        </p>
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {state.dropped_conditions.map((d) => <li key={d.id}>
            {d.name} <span className="ga-sched-muted">— {t('Conditions')}: {d.conditions}</span>
          </li>)}
        </ul>
      </section>}

      {state.suspects.length > 0 && <section className="ga-fieldset">
        <div className="ga-fieldset-title">{t('Items that may come from a quest')}</div>
        <p className="ga-form-hint">
          {t('The id of these items looks like a quest created them, but nothing proves it. An item marked as made in play is left out of the next export. The mark cannot be removed here.')}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {state.suspects.map((item) => <label key={item.id} className="ga-check-row">
            <input type="checkbox" checked={ticked.includes(item.id)} disabled={busy !== ''}
              onChange={(e) => setTicked(e.target.checked ? [...ticked, item.id] : ticked.filter((id) => id !== item.id))} />
            <span>{item.name || item.id} <span className="ga-sched-muted">· {item.id}</span></span>
          </label>)}
        </div>
        <div style={{ marginTop: 8 }}>
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy !== '' || !ticked.length}
            onClick={() => void markPlayMade()}>
            {busy === 'mark' ? t('Marking…') : t('Mark as made in play')}
          </button>
        </div>
      </section>}
    </div>
  )
}
