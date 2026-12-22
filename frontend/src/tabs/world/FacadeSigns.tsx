import { useCallback, useEffect, useState } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'

/** `map3d.facade_signs[]` (Paket 5, `app/core/facade_signs.py`): a neon sign on a wall of the building. */
export interface FacadeSign {
  id?: string
  prop_id: string
  edge: number
  at: number
  storey: number | 'roof'
  offset_m?: number
  variant?: number
}

export interface Walls {
  storeys: number
  flat_roof: boolean
  edges: { index: number; side: string; length_m: number }[]
  signs: { id: string; problem: string }[]
}

interface SignProp { id: string; name?: string; tags?: string[]; variants?: unknown[] }

const MAX_SIGNS = 24

/** Rows of hung signs, for a place (saved with Save) or a backdrop building. `wallsPath` answers with the walls. */
export function FacadeSignsEditor({ signs, onChange, wallsPath, revision }: {
  signs: FacadeSign[]
  onChange: (next: FacadeSign[]) => void
  wallsPath: string
  /** Changes when the building was saved: the walls are read again. */
  revision: string
}) {
  const { t } = useI18n()
  const [walls, setWalls] = useState<Walls | null>(null)
  const [props, setProps] = useState<SignProp[]>([])
  const [error, setError] = useState('')

  const load = useCallback(() => {
    let cancelled = false
    void apiGet<Walls>(wallsPath).then((data) => { if (!cancelled) { setWalls(data); setError('') } })
      .catch((e: Error) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [wallsPath])
  useEffect(() => load(), [load, revision])
  useEffect(() => {
    let cancelled = false
    void apiGet<{ props?: SignProp[] }>('/world/props').then((data) => {
      if (!cancelled) setProps((data.props || []).filter((p) => p.tags?.some((tag) => tag === 'sign' || tag === 'screen')))
    }).catch(() => { if (!cancelled) setProps([]) })
    return () => { cancelled = true }
  }, [])

  const edit = (i: number, patch: Partial<FacadeSign>) => onChange(signs.map((s, j) => (j === i ? { ...s, ...patch } : s)))
  const edges = walls?.edges ?? []

  return <section>
    <div className="ga-form-section-label">{t('Neon signs on the facade')} ({signs.length})</div>
    <p className="ga-hint">{t('A sign hangs on a wall of the building and follows every rebuild. Build signs under Assets → Props (Neon sign).')}</p>
    {error ? <p className="ga-field-warn" role="alert">{error}</p> : null}
    {walls && !edges.length ? <p className="ga-hint">{t('The building has no outline yet.')}</p> : null}
    {signs.map((sign, i) => {
      const problem = walls?.signs.find((s) => s.id === sign.id)?.problem
      const edge = edges.find((e) => e.index === sign.edge)
      return <fieldset key={sign.id || `new-${i}`} className="ga-atm-section">
        <legend>{props.find((p) => p.id === sign.prop_id)?.name || sign.prop_id || t('New sign')}{' '}
          <button type="button" className="ga-btn ga-btn-xs" onClick={() => onChange(signs.filter((_, j) => j !== i))}>{t('Remove')}</button></legend>
        <div className="ga-form-row">
          <Field label={t('Sign')}><select className="ga-input" value={sign.prop_id} onChange={(e) => edit(i, { prop_id: e.target.value, variant: undefined })}>
            {!props.some((p) => p.id === sign.prop_id) && <option value={sign.prop_id}>{sign.prop_id || '—'}</option>}
            {props.map((p) => <option key={p.id} value={p.id}>{p.name || p.id}</option>)}
          </select></Field>
          <Field label={t('Colour variant')}><input className="ga-input" type="number" min={0} step={1} aria-label={t('Colour variant')}
            value={sign.variant ?? 0} onChange={(e) => edit(i, { variant: Math.max(0, Math.trunc(e.target.valueAsNumber || 0)) || undefined })} /></Field>
          <Field label={t('Wall')}><select className="ga-input" value={sign.edge} onChange={(e) => edit(i, { edge: Number(e.target.value) })}>
            {!edge && <option value={sign.edge}>{sign.edge}</option>}
            {edges.map((e) => <option key={e.index} value={e.index}>{`${e.index} · ${e.side} · ${e.length_m} m`}</option>)}
          </select></Field>
          <Field label={t('Storey')}><select className="ga-input" value={String(sign.storey)}
            onChange={(e) => edit(i, { storey: e.target.value === 'roof' ? 'roof' : Number(e.target.value) })}>
            {Array.from({ length: Math.max(walls?.storeys ?? 1, typeof sign.storey === 'number' ? sign.storey + 1 : 1) }, (_, n) =>
              <option key={n} value={n}>{n === 0 ? t('Ground floor') : n}</option>)}
            {(walls?.flat_roof || sign.storey === 'roof') && <option value="roof">{t('Roof')}</option>}
          </select></Field>
        </div>
        <div className="ga-form-row">
          <Field label={t('Along the wall')}><input type="range" min={0} max={1} step={0.01} aria-label={t('Along the wall')} value={sign.at}
            onChange={(e) => edit(i, { at: Number(e.target.value) })} />
            <span>{edge ? `${(sign.at * edge.length_m).toFixed(1)} m` : sign.at}</span></Field>
          <Field label={t('Up or down (m)')}><input className="ga-input" type="number" min={-10} max={10} step={0.1} aria-label={t('Up or down (m)')}
            value={sign.offset_m ?? 0} onChange={(e) => { if (Number.isFinite(e.target.valueAsNumber))
              edit(i, { offset_m: Math.max(-10, Math.min(10, e.target.valueAsNumber)) || undefined }) }} /></Field>
        </div>
        {problem ? <p className="ga-field-warn">⚠ {problem}</p> : null}
      </fieldset>
    })}
    <button type="button" className="ga-btn ga-btn-sm" disabled={signs.length >= MAX_SIGNS || !props.length || !edges.length}
      onClick={() => onChange([...signs, { prop_id: props[0].id, edge: edges[edges.length > 2 ? 2 : 0].index, at: 0.5, storey: 0 }])}>
      {t('Hang a sign')}</button>
    {!props.length ? <span className="ga-hint"> {t('No neon sign in the library yet.')}</span> : null}
  </section>
}
