import { useEffect, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { KINDS, ownId, type Parked, type Spot } from './types'

const keyOf = (spot: Spot) => JSON.stringify([spot.place, spot.room])

/**
 * What stood in a room or place the base has deleted: each object can be set down in another room or deleted. Both take effect at once.
 */
export function ParkedList({ state, blocked, onSetDown, onDelete }: {
  /** Loaded again whenever this changes. */
  state: string
  blocked: boolean
  onSetDown: (one: Parked, spot: Spot, where: string) => void
  onDelete: (one: Parked) => void
}) {
  const { t, lang } = useI18n()
  const [said, setSaid] = useState<{ parked: Parked[]; rooms: Spot[] } | null>(null)
  const [error, setError] = useState('')
  const [chosen, setChosen] = useState<Record<number, string>>({})
  const [asking, setAsking] = useState<Parked | null>(null)

  useEffect(() => {
    const abort = new AbortController()
    apiGet<{ parked: Parked[]; rooms: Spot[] }>(`/admin/variant/parked?lang=${encodeURIComponent(lang)}`, { signal: abort.signal })
      .then((now) => { setSaid(now); setError('') })
      .catch((e: Error) => { if (!abort.signal.aborted) setError(e.message) })
    return () => abort.abort()
  }, [state, lang])

  const plainName = (spot: Spot) => `${spot.place_name} › ${spot.room_name || t('Ground')}`
  const names = (said?.rooms ?? []).map(plainName)
  const twice = new Set(names.filter((name, i) => names.indexOf(name) !== i))
  /** With the ids where two rooms are called the same. */
  const nameOf = (spot: Spot) => plainName(spot) + (twice.has(plainName(spot)) ? ` (${spot.place} › ${spot.room})` : '')

  return <div className="ga-variant-list">
    <ConfirmDialog open={asking !== null} danger title={t('Delete')} confirmLabel={t('Delete')}
      message={t('“{name}” is deleted for good. “Undo last sync” does not bring it back.').replace('{name}', () => asking ? `${asking.name} (${ownId(asking.object_id)})` : '')}
      onConfirm={() => { if (asking) onDelete(asking); setAsking(null) }} onClose={() => setAsking(null)} />
    <p className="ga-form-hint">{t('These are your own objects. They stood in a room or place that the base has deleted. Choose a room for each and set it down there, or delete it. Both take effect at once, without a sync. Until then they are nowhere in the world.')}</p>
    {error && <p role="alert" className="ga-status-danger">{t('Failed to load')}: {error}</p>}
    {!said && !error && <p>{t('Loading…')}</p>}
    {said && said.parked.length === 0 && <p className="ga-hint">{t('Nothing is parked.')}</p>}
    {said && said.parked.length > 0 && <table className="ga-sched-table">
      <thead><tr><th>{t('Object type')}</th><th>{t('Name')}</th><th>{t('Stood in')}</th><th>{t('New room')}</th></tr></thead>
      <tbody>{said.parked.map((one) => {
        const spot = said.rooms.find((room) => keyOf(room) === chosen[one.id])
        return <tr key={one.id} data-parked={one.id}>
          <td>{t(KINDS[one.kind] ?? one.kind)}</td>
          <td className="ga-variant-name">{one.name}<span className="ga-sched-muted"> {ownId(one.object_id)}</span></td>
          <td>{one.inside.join(' › ')}</td>
          <td><div className="ga-variant-filter">
            <select className="ga-input" aria-label={t('New room')} value={spot ? keyOf(spot) : ''} onChange={(e) => setChosen({ ...chosen, [one.id]: e.target.value })}>
              <option value="">{t('Choose a room…')}</option>
              {said.rooms.map((room) => <option key={keyOf(room)} value={keyOf(room)}>{nameOf(room)}</option>)}
            </select>
            <button type="button" className={`ga-btn ga-btn-sm${spot ? ' ga-btn-primary' : ''}`} disabled={blocked || !spot} onClick={() => { if (spot) onSetDown(one, spot, nameOf(spot)) }}>{t('Set down')}</button>
            <button type="button" className="ga-btn ga-btn-sm" disabled={blocked} onClick={() => setAsking(one)}>{t('Delete')}</button>
          </div></td>
        </tr>
      })}</tbody>
    </table>}
  </div>
}
