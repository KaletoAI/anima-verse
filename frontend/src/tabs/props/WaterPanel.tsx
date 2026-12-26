import { useEffect, useRef, useState } from 'react'
import { LiveNumber } from '../../components/LiveNumber'
import { apiGet, apiPatch, apiPost } from '../../lib/api'
import { useI18n } from '../../i18n/I18nProvider'
import type { ModelWater, WaterRegion } from './propTypes'
import type { WaterValues } from './waterDraft'
import { guardedInterval } from '../../lib/guardedPoll'
import { Loading } from '@anima/player-ui'

interface WaterResponse {
  status: 'none' | 'valid' | 'stale'
  water: ModelWater | null
  /** Tint and clarity of each preset. */
  looks?: Record<string, { tint: string; clarity: number }>
}
const looks = ['Pool', 'Bath', 'Pond', 'Hot spring', 'Lake', 'Custom']
const presets = ['pool', 'bath', 'pond', 'hot_spring', 'lake', 'custom']

/** Not answered yet. */
const UNKNOWN: WaterResponse = { status: 'none', water: null }

export function useModelWater(endpoint: string, revision: string | number,
  prepareEndpoint?: () => Promise<string | null>,
  onChanged?: () => Promise<unknown>, identity = endpoint,
  /** A stored model by its name; '' = the active one. */
  file = '') {
  const query = file ? `?file=${encodeURIComponent(file)}` : ''
  const [data, setData] = useState<WaterResponse>(UNKNOWN)
  const [busy, setBusy] = useState(false)
  const [detecting, setDetecting] = useState(false)
  const [error, setError] = useState('')
  const [shape, setShape] = useState<'rect' | 'ellipse' | null>(null)
  const [size, setSize] = useState<[number, number]>([1, 1])
  const generation = useRef(0)
  const latestIdentity = useRef(identity)
  latestIdentity.current = identity
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => {
    const gen = ++generation.current
    setData(UNKNOWN)
    setShape(null)
    setBusy(false)
    setDetecting(false)
    setError('')
    if (endpoint) apiGet<WaterResponse>(endpoint + query).then(d => {
      if (generation.current === gen) setData(d)
    }).catch(e => { if (generation.current === gen) setError(String(e.message)) })
    return () => { generation.current = gen + 1; clearTimeout(timer.current) }
  }, [endpoint, query, revision])
  // A turned or rewritten model has its water found again in the background, and nothing else tells this panel when.
  useEffect(() => {
    if (data.status !== 'stale' || detecting) return
    const gen = generation.current
    const deadline = Date.now() + 600000
    const stop = guardedInterval(async () => {
      try {
        const d = await apiGet<WaterResponse>(endpoint + query)
        if (generation.current === gen && d.status !== 'stale') setData(d)
      } finally {
        // Asked first: the ten minutes may have run out while the browser tab was hidden.
        if (Date.now() >= deadline) stop()
      }
    }, 5000)
    return stop
  }, [data.status, detecting, endpoint, query])
  const patch = async (body: unknown) => {
    if (busy || detecting) return
    const target = prepareEndpoint ? await prepareEndpoint() : endpoint
    if (!target) return
    const gen = latestIdentity.current === identity ? generation.current : -1
    if (gen >= 0) { setBusy(true); setError('') }
    try {
      const d = await apiPatch<WaterResponse>(target + query, body)
      if (generation.current === gen) setData((before) => ({ looks: before.looks, ...d }))
      await onChanged?.()
    } catch (e) { if (generation.current === gen) setError((e as Error).message) }
    finally { if (generation.current === gen) setBusy(false) }
  }
  const detect = async () => {
    const target = prepareEndpoint ? await prepareEndpoint() : endpoint
    if (!target) return
    const gen = latestIdentity.current === identity ? generation.current : -1
    const stamp = data.water?.detected_at
    const deadline = Date.now() + 300000
    if (gen >= 0) { setDetecting(true); setShape(null); setError('') }
    try {
      await apiPost(target + '/detect', {})
      const poll = async () => {
        if (generation.current !== gen) return
        try {
          const d = await apiGet<WaterResponse>(target + query)
          if (generation.current !== gen) return
          setData(d)
          if (d.water && d.water.detected_at !== stamp) {
            setDetecting(false)
            await onChanged?.()
            return
          }
          if (Date.now() >= deadline) { setError('Water detection timed out.'); setDetecting(false); return }
          timer.current = setTimeout(() => { void poll() }, 3000)
        } catch (e) {
          if (generation.current === gen) { setError((e as Error).message); setDetecting(false) }
        }
      }
      if (generation.current === gen) timer.current = setTimeout(() => { void poll() }, 3000)
    } catch (e) { if (generation.current === gen) { setError((e as Error).message); setDetecting(false) } }
  }
  const water = data.water
  const extent = water ? (water.measure === 'xyz' ? Math.max(...water.extent_snapped) : Math.max(water.extent_snapped[0], water.extent_snapped[2])) : 1
  const scale = water ? water.target_m / (extent || 1) : 1
  /** Reads the water again and answers what shows it, so that the caller can show it together with something else. */
  const read = async () => {
    const gen = generation.current
    const d = await apiGet<WaterResponse>(endpoint + query)
    return () => { if (generation.current === gen) setData(d) }
  }
  /** The list of areas is what the model has. Before the first answer, and while its file is stale and a detection is
   *  still to come, an empty list says nothing about an area that is being edited. */
  const settled = data !== UNKNOWN && data.status !== 'stale' && !detecting
  return { ...data, settled, busy, detecting, error, shape, setShape, size, setSize, scale, patch, detect, read,
    pick: (point: [number, number, number]) => {
      if (!water || !shape) return
      void patch({ add: { shape, center: [point[0], point[2]], size: size.map(v => v / scale), level: point[1] - water.box_min[1] } })
      setShape(null)
    } }
}

/** A slider and a number field for one value of the draft. The value shown is rounded to the step, the draft is not. */
function WaterRange({ value, min, max, step, onChange, label }: {
  value: number; min: number; max: number; step: number; onChange: (value: number) => void; label: string
}) {
  return <><input type="range" aria-label={label} min={min} max={max} step={step} value={value}
    onChange={e => onChange(Math.min(max, Math.max(min, e.target.valueAsNumber)))} />
    <LiveNumber label={label} min={min} max={max} step={step} width={88} onChange={onChange}
      value={Number((Math.round(value / step) * step).toFixed(6))} />
  </>
}

/** The unsaved edits of the areas, held by the editor whose Save stores them. */
export interface WaterEdit {
  regions: WaterRegion[]
  change: (id: string, values: WaterValues) => void
  /** Why the areas rest; '' = they do not. */
  rests: string
  /** Something of this model is unsaved: what acts at once rests until it is stored. */
  unsaved: boolean
}

export function WaterPanel({ controller: c, onPlace, edit }: {
  controller: ReturnType<typeof useModelWater>; onPlace?: () => void; edit: WaterEdit
}) {
  const { t } = useI18n()
  const { setShape } = c
  const change = (r: WaterRegion, fields: WaterValues) => edit.change(r.id, fields)
  const lookOf = (r: WaterRegion, preset: string) => ({ ...r.look, preset, ...c.looks?.[preset] })
  const blocked = edit.unsaved
  const blockedWhy = blocked ? t('Save or discard your edits first') : undefined
  useEffect(() => {
    const cancel = (e: KeyboardEvent) => { if (e.key === 'Escape') setShape(null) }
    window.addEventListener('keydown', cancel)
    return () => window.removeEventListener('keydown', cancel)
  }, [setShape])
  return <section className="ga-form" style={{ width: '100%', gap: 8 }}>
    <div className="ga-form-section-label">{t('Water')}</div>
    {edit.rests && <p className="ga-hint">{edit.rests}</p>}
    <div aria-live="polite">{t(c.status === 'valid' ? 'Water detected' : c.status === 'stale' ? 'Water is stale — detect again' : 'No water detected')}
      {c.water && <> · {t('Regions')}: {c.water.regions.length}</>}
    </div>
    <button type="button" className="ga-btn ga-btn-sm" disabled={c.busy || c.detecting || blocked} title={blockedWhy} onClick={() => { void c.detect() }}>
      {c.detecting ? <Loading inline text={t('Detecting water…')} /> : t('Detect water')}
    </button>
    {c.error && <div role="alert" className="ga-hint">{t(c.error)}</div>}
    <fieldset disabled={c.busy || c.detecting || !!edit.rests} style={{ border: 0, padding: 0, margin: 0 }}>
      {c.water && edit.regions.map(r => <div key={r.id} className="ga-form" style={{ marginBottom: 12, gap: 6 }}>
        <label><input type="checkbox" checked={r.enabled} onChange={e => change(r, { enabled: e.target.checked })} /> {r.id} · {t(r.kind === 'basin' ? 'Basin' : r.kind === 'painted' ? 'Painted water' : 'Manual water')} · {t(r.confidence === 'sure' ? 'Sure' : 'Candidate')}</label>
        <span>{r.area_m2.toFixed(2)} m² · {t('Depth')}: {(r.depth_m * 100).toFixed(0)} cm</span>
        <label>{t('Look')} <select className="ga-input" value={r.look.preset} onChange={e => change(r, { look: lookOf(r, e.target.value) })}>
          {presets.map((p, i) => <option key={p} value={p}>{t(looks[i])}</option>)}
        </select></label>
        {r.look.preset === 'custom' && <>
          <label>{t('Tint')} <input type="color" value={r.look.tint} onChange={e => change(r, { look: { ...r.look, tint: e.target.value } })} /></label>
          <div>{t('Clarity')} <WaterRange label={`${r.id}: ${t('Clarity')}`} min={0} max={1} step={0.01} value={r.look.clarity} onChange={v => change(r, { look: { ...r.look, clarity: v } })} /></div>
        </>}
        <div>{t('Water level (cm)')} <WaterRange label={`${r.id}: ${t('Water level (cm)')}`} min={r.bed * c.scale * 100} max={(c.water!.box_max[1] - c.water!.box_min[1]) * c.scale * 100} step={1} value={r.level * c.scale * 100} onChange={v => change(r, { level: v / (100 * c.scale) })} /> cm · {t('Depth')}: {(r.depth_m * 100).toFixed(0)} cm</div>
        {r.kind === 'manual' && <button type="button" className="ga-btn ga-btn-sm" disabled={blocked} title={blockedWhy} onClick={() => { void c.patch({ remove: [r.id] }) }}>{t('Remove')}</button>}
      </div>)}
      {c.water && <>
        {(['rect', 'ellipse'] as const).map(s => <button type="button" className="ga-btn ga-btn-sm" key={s} disabled={blocked} title={blockedWhy} onClick={() => { onPlace?.(); c.setShape(s) }}>{t(s === 'rect' ? 'Add rectangle' : 'Add ellipse')}</button>)}
        {c.shape && <div>
          {([0, 1] as const).map(i => <label key={i}>{t(i === 0 ? 'Width (m)' : 'Depth (m)')} <input className="ga-input" type="number" min={0.05} max={Math.max(10, c.water!.target_m)} step={0.05} value={c.size[i]} onChange={e => {
            const value = e.currentTarget.valueAsNumber
            if (Number.isFinite(value) && value >= 0.05) c.setSize(i === 0 ? [value, c.size[1]] : [c.size[0], value])
          }} /> m </label>)}
          <button type="button" className="ga-btn ga-btn-sm" onClick={onPlace}>{t('Place in viewer')}</button> {t('Click the model…')}
          <button type="button" className="ga-btn ga-btn-sm" onClick={() => c.setShape(null)}>{t('Cancel')}</button>
        </div>}
      </>}
    </fieldset>
  </section>
}
