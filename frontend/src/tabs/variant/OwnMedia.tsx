import { useCallback, useEffect, useRef, useState } from 'react'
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
  running: boolean
  /** The request that makes exactly this medium. */
  make: { method: 'POST' | 'PUT'; path: string; body: unknown }
}
interface OwnMediaState {
  media_enabled: boolean
  rows: MediaRow[]
}

const MEDIA: Record<string, string> = {
  model: 'Model', picture: 'Picture', 'picture and model': 'Picture and model', 'screen pictures': 'Pictures on the screen', day: 'Picture by day', night: 'Picture by night',
  'building-front': 'Building from the front', 'building-back': 'Building from the back', 'building-left': 'Building from the left', 'building-right': 'Building from the right',
}
const WHY: Record<MediaRow['why'], string> = { 'out of date': 'Model out of date', missing: 'Own medium missing' }
const OFF = 'Making pictures and models is switched off on this server, so nothing was started. It is switched on under Settings → Media Generation.'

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
  return { said, error, load }
}

/** Models that show another description, and pictures that are still the base's. Each row makes its own medium and goes when it is there. */
function OwnMedia({ media, blocked }: { media: ReturnType<typeof useOwnMedia>; blocked: boolean }) {
  const { t } = useI18n()
  const { said, error, load } = media
  /** Started here: how many times in a row it was seen not running since. A job shows a moment after it is asked for. */
  const [started, setStarted] = useState<ReadonlyMap<string, number>>(new Map())
  const [asking, setAsking] = useState('')
  const [refused, setRefused] = useState<{ key: string; text: string | null } | null>(null)      // null: media are off
  const there = useRef(true)
  useEffect(() => { there.current = true; return () => { there.current = false } }, [])

  const see = useCallback(async () => {
    const now = await load()
    if (!now || !there.current) return
    setStarted((all) => new Map([...all].flatMap(([key, quiet]) => {
      const row = now.rows.find((one) => keyOfRow(one) === key)
      return row ? [[key, row.running ? 0 : quiet + 1] as const] : []
    })))
  }, [load])

  const waits = !!said?.rows.some((row) => row.running) || [...started.values()].some((quiet) => quiet < 2)
  useEffect(() => {
    if (!waits) return
    const again = setInterval(() => { if (!document.hidden) void see() }, ASK_AGAIN_MS)
    return () => clearInterval(again)
  }, [waits, see])

  const make = async (row: MediaRow) => {
    const key = keyOfRow(row)
    setAsking(key)
    setRefused(null)
    setStarted((all) => new Map([...all].filter(([one]) => one !== key)))
    try {
      const now = await load()
      const wanted = now?.rows.find((one) => keyOfRow(one) === key)      // the place of a prop variant can have moved since the list was made
      if (!now || !wanted || wanted.running) return
      if (wanted.jobs > 0 && !now.media_enabled) {
        setRefused({ key, text: null })
        return
      }
      await (wanted.make.method === 'PUT' ? apiPut : apiPost)(wanted.make.path, wanted.make.body)
      setStarted((all) => new Map(all).set(key, 0))
      await see()
    } catch (e) {
      setRefused({ key, text: (e as Error).message })
    } finally {
      setAsking('')
    }
  }

  const cost = (jobs: number) => jobs === 0 ? t('no job, the server builds it') : jobs === 1 ? t('1 job') : t('{count} jobs').replace('{count}', String(jobs))
  if (!said) return error ? null : <p>{t('Loading…')}</p>
  if (!said.rows.length) return <p className="ga-hint">{t('Every picture and model fits what this variant says.')}</p>
  return <div className="ga-variant-list">
    {!said.media_enabled && <p className="ga-field-warn">{t('Making pictures and models is switched off on this server. What takes a job cannot be made now.')}</p>}
    <table className="ga-sched-table">
      <thead><tr><th>{t('Name')}</th><th>{t('Picture or model')}</th><th>{t('Cost')}</th><th /></tr></thead>
      <tbody>{said.rows.map((row) => {
        const key = keyOfRow(row), quiet = started.get(key), runs = row.running || (quiet !== undefined && quiet < 2)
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
            {runs ? <span role="status">{t('Is being made…')}</span>
              : <button type="button" className="ga-btn ga-btn-sm" disabled={blocked || asking !== ''} aria-label={`${t('Make')}: ${name}, ${medium} (${cost(row.jobs)})`}
                onClick={() => void make(row)}>{t('Make')}</button>}
            {!runs && quiet !== undefined && <div className="ga-field-warn">{t('It has ended, and the medium still does not fit. The task queue and the log of the server say why.')}</div>}
            {refused?.key === key && <div role="alert" className="ga-status-danger">{refused.text ?? t(OFF)}</div>}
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
