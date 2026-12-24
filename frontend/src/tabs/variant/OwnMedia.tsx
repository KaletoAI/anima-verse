import { useCallback, useEffect, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost, apiPut } from '../../lib/api'
import { VariantLists } from './VariantList'
import { KINDS, keyOf, nameOf, type Named } from './types'

const ASK_AGAIN_MS = 5_000

interface MediaRow extends Named {
  kind: string
  id: string
  medium: string
  why: 'out of date' | 'missing'
  /** The place of a prop variant in its prop: it has no name of its own. */
  variant?: number
  /** How many jobs of a backend it takes; the server builds the others itself. */
  jobs: number
  /** What the server is asked about it while it is being made. */
  job: string
  running: boolean
  /** The request that makes exactly this medium; null for a model whose picture has to come first. */
  make: { method: 'POST' | 'PUT'; path: string; body: unknown } | null
}
interface OwnMediaState {
  media_enabled: boolean
  rows: MediaRow[]
}

const MEDIA: Record<string, string> = {
  model: 'Model', '3D model': '3D model', picture: 'Picture', 'picture and model': 'Picture and model', 'screen pictures': 'Pictures on the screen', day: 'Picture by day', night: 'Picture by night',
  'building-front': 'Building from the front', 'building-back': 'Building from the back', 'building-left': 'Building from the left', 'building-right': 'Building from the right',
}
const WHY: Record<MediaRow['why'], string> = { 'out of date': 'Model out of date', missing: 'Own medium missing' }

const keyOfRow = (row: MediaRow) => keyOf(row.medium, row)

/** What it lacks, asked when the overrides open and when `state` is another one. */
function useOwnMedia(state: string) {
  const { lang } = useI18n()
  const [said, setSaid] = useState<OwnMediaState | null>(null)
  const [error, setError] = useState('')
  const load = useCallback(async (): Promise<OwnMediaState | null> => {
    try {
      const now = await apiGet<OwnMediaState>(`/admin/variant/media?lang=${encodeURIComponent(lang)}`)
      setSaid(now)
      setError('')
      return now
    } catch (e) {
      setError((e as Error).message)
      return null
    }
  }, [lang])
  useEffect(() => { void load() }, [load, state])
  /** Which of these jobs run, without a comparison; null when that could not be asked. */
  const askRunning = useCallback(async (jobs: string[]): Promise<{ media_enabled: boolean; running: string[] } | null> => {
    try {
      const query = jobs.map((job) => `job=${encodeURIComponent(job)}`).join('&')
      const now = await apiGet<{ media_enabled: boolean; running: string[] }>(`/admin/variant/media/running?${query}&lang=${encodeURIComponent(lang)}`)
      setSaid((old) => old && old.media_enabled !== now.media_enabled ? { ...old, media_enabled: now.media_enabled } : old)
      setError('')
      return now
    } catch (e) {
      setError((e as Error).message)
      return null
    }
  }, [lang])
  return { said, error, load, askRunning }
}

/** Models that show another description, and pictures that are still the base's. Each row makes its own medium and goes when it is there. */
function OwnMedia({ media, blocked }: { media: ReturnType<typeof useOwnMedia>; blocked: boolean }) {
  const { t } = useI18n()
  const { said, error, load, askRunning } = media
  /** The jobs that were running when last asked, and those started here that ended without a medium that fits. */
  const [runs, setRuns] = useState<ReadonlySet<string>>(new Set())
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set())
  const [asking, setAsking] = useState('')
  const [refused, setRefused] = useState<{ job: string; text: string } | null>(null)
  const rows = said?.rows
  useEffect(() => { if (rows) setRuns(new Set(rows.filter((row) => row.running).map((row) => row.job))) }, [rows])

  useEffect(() => {
    if (!runs.size) return
    let there = true, busy = false
    const look = async () => {
      const now = await askRunning([...runs])
      const over = now ? [...runs].filter((job) => !now.running.includes(job)) : []
      if (there && over.length && await load()) setEnded((all) => new Set([...all, ...over]))
    }
    const again = setInterval(() => {
      if (document.hidden || busy) return
      busy = true
      void look().finally(() => { busy = false })
    }, ASK_AGAIN_MS)
    return () => { there = false; clearInterval(again) }
  }, [runs, askRunning, load])

  const make = async ({ job, jobs, make: request }: MediaRow) => {
    if (!request) return
    setAsking(job)
    setRefused(null)
    setEnded((all) => new Set([...all].filter((one) => one !== job)))
    try {
      const now = await askRunning([job])
      if (!now || (jobs > 0 && !now.media_enabled)) return
      if (!now.running.includes(job)) await (request.method === 'PUT' ? apiPut : apiPost)(request.path, request.body)
      if (request.method === 'PUT') await load()       // built before the answer
      else setRuns((all) => new Set([...all, job]))
    } catch (e) {
      setRefused({ job, text: (e as Error).message })
      await load()      // most often the list is no longer true
    } finally {
      setAsking('')
    }
  }

  const cost = (jobs: number) => jobs === 0 ? t('no job, the server builds it') : jobs === 1 ? t('1 job') : t('{count} jobs').replace('{count}', String(jobs))
  if (!said) return error ? null : <p>{t('Loading…')}</p>
  if (!said.rows.length) return <p className="ga-hint">
    {t('The models of props and the pictures and models of items, places and rooms fit what this variant says of them.')}{' '}
    {t('Not checked: the pictures of characters who wear a changed item.')}
  </p>
  return <div className="ga-variant-list">
    {!said.media_enabled && <p className="ga-field-warn">{t('Making pictures and models is switched off on this server. What takes a job cannot be made now.')}</p>}
    <table className="ga-sched-table">
      <thead><tr><th>{t('Name')}</th><th>{t('Picture or model')}</th><th>{t('Cost')}</th><th /></tr></thead>
      <tbody>{said.rows.map((row) => {
        const key = keyOfRow(row), running = runs.has(row.job)
        const medium = t(MEDIA[row.medium] ?? row.medium), name = row.variant === undefined ? nameOf(row, t) : `${t('Variant')} ${row.variant + 1}`
        return <tr key={key} data-media={`${row.kind}:${row.id}:${row.medium}`}>
          <td className="ga-variant-name">
            {row.inside.length > 0 && <div className="ga-sched-muted">{row.inside.join(' › ')}</div>}
            <strong>{name}</strong>
            <div className="ga-sched-muted">{t(KINDS[row.kind] ?? row.kind)}</div>
          </td>
          <td>{medium}<div className="ga-sched-muted">{t(WHY[row.why])}</div></td>
          <td>{cost(row.jobs)}</td>
          <td>
            {running ? <span role="status">{t('Is being made…')}</span>
              : !row.make ? <span className="ga-sched-muted">{t('First the picture from the front.')}</span>
              : <button type="button" className="ga-btn ga-btn-sm" disabled={blocked || asking !== '' || (row.jobs > 0 && !said.media_enabled)} aria-label={`${t('Make')}: ${name}, ${medium} (${cost(row.jobs)})`}
                onClick={() => void make(row)}>{t('Make')}</button>}
            {!running && ended.has(row.job) && <div className="ga-field-warn">{t('It has ended, and the medium still does not fit. The task queue and the log of the server say why.')}</div>}
            {refused?.job === row.job && <div role="alert" className="ga-status-danger">{t(refused.text)}</div>}
          </td>
        </tr>
      })}</tbody>
    </table>
  </div>
}

const MEDIA_HINT = 'A text or a setting of this variant is not that of the base, and what shows it is still the base’s or was made before. No sync makes a picture or a model. “Make” starts exactly this one; the row goes when it fits again.'

/** The own versions, with the pictures and models they lack. */
export function Overrides({ blocked, state, ...lists }: Omit<Parameters<typeof VariantLists>[0], 'extra' | 'blocked'> & { blocked: boolean; state: string }) {
  const media = useOwnMedia(state)
  return <>
    {media.error && <p role="alert" className="ga-status-danger">{media.error}</p>}
    <VariantLists {...lists}
      extra={{ label: 'Own media', hint: MEDIA_HINT, count: media.said ? media.said.rows.length : null, body: <OwnMedia media={media} blocked={blocked} /> }} />
  </>
}
