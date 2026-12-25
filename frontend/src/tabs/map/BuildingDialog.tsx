/**
 * BuildingDialog — puts up or changes a backdrop building or a stack of living boxes
 * (Paket 5, `app/core/building_props.py`). It has its own Save beside the map's draft, because the
 * server builds the model from it. Moving and turning stay the map's gestures.
 */
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost, apiPut } from '../../lib/api'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useDiscardGuard } from '../../lib/useDraft'
import { FacadeSignsEditor, type FacadeSign } from '../world/FacadeSigns'
import { WindowGlowEditor, type WindowGlow } from '../world/LightEditors'

type Range = [number, number]
export interface BuildingOptions {
  styles: { id: string; name: string; roof_forms: string[] }[]
  modules: Record<string, number[]>
  limits: { storeys: Range; side_m: Range; gap_m: Range; columns: Range; rows: Range; levels: Range }
  count: number
  rough: number
  pending: number
}

interface HullSpec {
  kind: 'hull'
  style: string
  storeys: number
  outline: [number, number][]
  seed?: number
  overrides: { roof_form?: string; party_edges?: number[]; shopfront?: boolean; [key: string]: unknown }
}
interface StackSpec {
  kind: 'stack'
  module: string
  columns: number
  rows: number
  levels: number
  gap_m: number
  stairs: boolean
  walkways: boolean
  colors?: string[]
  seed?: number
}
interface Loaded {
  spec: HullSpec | StackSpec
  text: string
  row: { x: number; z: number; yaw_deg: number; blocks: boolean | null }
  signs?: FacadeSign[]
  window_glow?: WindowGlow
}

const box = (w: number, d: number): [number, number][] => [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]]
const extent = (ring: [number, number][], axis: 0 | 1) =>
  Math.max(...ring.map((p) => p[axis])) - Math.min(...ring.map((p) => p[axis]))

function Num({ label, value, range, step = 1, onChange }: {
  label: string; value: number; range: Range; step?: number; onChange: (v: number) => void
}) {
  return <Field label={label}><input className="ga-input" type="number" aria-label={label} min={range[0]} max={range[1]} step={step} value={value}
    onChange={(e) => { if (Number.isFinite(e.target.valueAsNumber)) onChange(e.target.valueAsNumber) }} /></Field>
}

export function BuildingDialog({ id, at, options, onClose, onSaved }: {
  /** The placement to change; '' puts up a new one at `at`. */
  id: string
  at: { x: number; z: number }
  options: BuildingOptions
  onClose: () => void
  onSaved: (id: string) => void
}) {
  const { t } = useI18n()
  const [spec, setSpec] = useState<HullSpec | StackSpec>({ kind: 'hull', style: options.styles.some((s) => s.id === 'beton_neon')
    ? 'beton_neon' : options.styles[0]?.id || '', storeys: 10, outline: box(12, 10), overrides: {} })
  const [place, setPlace] = useState<Loaded['row']>({ x: at.x, z: at.z, yaw_deg: 0, blocks: null })
  const [signs, setSigns] = useState<FacadeSign[]>([])
  const [glow, setGlow] = useState<WindowGlow | undefined>()
  const [ready, setReady] = useState(!id)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const shown = JSON.stringify([spec, place, signs, glow])
  /** What is stored (or what a new building opens with): the fields differ from it = unsaved. */
  const [base, setBase] = useState(shown)
  const dirty = shown !== base
  const { guard, dialog: discardDialog } = useDiscardGuard(dirty)
  const leave = () => { if (!busy) guard(onClose) }

  useEffect(() => {
    if (!id) return
    let cancelled = false
    void apiGet<Loaded>(`/world/buildings/${encodeURIComponent(id)}`).then((data) => {
      if (cancelled) return
      setSpec(data.spec); setPlace(data.row); setSigns(data.signs || []); setGlow(data.window_glow); setReady(true)
      setBase(JSON.stringify([data.spec, data.row, data.signs || [], data.window_glow]))
    }).catch((e: Error) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [id, revision])

  const discard = () => {
    const [oldSpec, oldPlace, oldSigns, oldGlow] = JSON.parse(base) as [HullSpec | StackSpec, Loaded['row'], FacadeSign[], WindowGlow | null]
    setSpec(oldSpec); setPlace(oldPlace); setSigns(oldSigns); setGlow(oldGlow ?? undefined); setError('')
  }
  /** A hull's shape and the wall its signs keep free are Blender's; a stack is put together by the server itself. */
  const [baseSpec, , baseSigns] = JSON.parse(base) as unknown[]
  const needsBlender = spec.kind === 'hull' && JSON.stringify([spec, signs]) !== JSON.stringify([baseSpec, baseSigns])

  const save = async () => {
    setBusy(true); setError('')
    const body = { spec, x: place.x, z: place.z, yaw_deg: place.yaw_deg, blocks: place.blocks, signs, window_glow: glow ?? null }
    try {
      const done = id ? await apiPut<{ world_prop: { id: string } }>(`/world/buildings/${encodeURIComponent(id)}`, body)
        : await apiPost<{ world_prop: { id: string } }>('/world/buildings', body)
      setBase(shown)
      onSaved(done.world_prop.id)
      if (id) setRevision((n) => n + 1)
      else onClose()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }

  const limits = options.limits
  const hull = spec.kind === 'hull' ? spec : null
  const stack = spec.kind === 'stack' ? spec : null
  const setHull = (patch: Partial<HullSpec>) => { if (hull) setSpec({ ...hull, ...patch }) }
  const setOver = (patch: HullSpec['overrides']) => { if (hull) setSpec({ ...hull, overrides: { ...hull.overrides, ...patch } }) }
  const setStack = (patch: Partial<StackSpec>) => { if (stack) setSpec({ ...stack, ...patch }) }
  const [w, d] = hull ? [extent(hull.outline, 0), extent(hull.outline, 1)] : [0, 0]
  const custom = !!hull && hull.outline.length !== 4
  const party = hull?.overrides.party_edges || []
  const edgeNames = [t('Back'), t('Right'), t('Front'), t('Left')]

  return createPortal(<><div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) leave() }}>
    <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('Backdrop building')} style={{ maxWidth: 760, width: '92vw' }}>
      <div className="ga-modal-header"><strong>{id ? t('Backdrop building') : t('New backdrop building')}</strong>
        <button type="button" className="ga-modal-close" onClick={leave}>×</button></div>
      <div className="ga-modal-body ga-form" style={{ maxHeight: '70vh', overflowY: 'auto', gap: 8 }}>
        <p className="ga-hint">{t('A building nobody can enter: only its outside. It stands at once as a plain box; Blender builds the full hull in the background.')}</p>
        {!id ? <div className="ga-form-row">
          <Field label={t('Kind')}><select className="ga-input" value={spec.kind} onChange={(e) => setSpec(e.target.value === 'stack'
            ? { kind: 'stack', module: 'container20', columns: 3, rows: 2, levels: 3, gap_m: 0.1, stairs: true, walkways: true }
            : { kind: 'hull', style: options.styles[0]?.id || '', storeys: 10, outline: box(12, 10), overrides: {} })}>
            <option value="hull">{t('Building')}</option><option value="stack">{t('Stack of living boxes')}</option>
          </select></Field></div> : null}
        {ready && hull ? <>
          <div className="ga-form-row">
            <Field label={t('Style')}><select className="ga-input" value={hull.style}
              onChange={(e) => setSpec({ ...hull, style: e.target.value, overrides: { ...hull.overrides, roof_form: undefined } })}>
              {options.styles.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            <Field label={t('Roof')}><select className="ga-input" value={hull.overrides.roof_form || ''} onChange={(e) => setOver({ roof_form: e.target.value || undefined })}>
              <option value="">{t('style default')}</option>
              {(options.styles.find((s) => s.id === hull.style)?.roof_forms || []).map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>
            <Num label={t('Storeys')} value={hull.storeys} range={limits.storeys} onChange={(v) => setHull({ storeys: v })} />
            {custom ? <Field label={t('Outline')}><span>{t('{n} corners').replace('{n}', String(hull.outline.length))}</span></Field> : <>
              <Num label={t('Width (m)')} value={w} range={limits.side_m} step={0.5} onChange={(v) => setHull({ outline: box(v, d) })} />
              <Num label={t('Depth (m)')} value={d} range={limits.side_m} step={0.5} onChange={(v) => setHull({ outline: box(w, v) })} /></>}
          </div>
          <div className="ga-form-row">
            <Field label={t('Walls shared with a neighbour (no windows)')}><span>{hull.outline.map((_, i) =>
              <label key={i} className="ga-form-check" style={{ display: 'inline-flex', marginRight: 10 }}><input type="checkbox" checked={party.includes(i)}
                onChange={(e) => setOver({ party_edges: e.target.checked ? [...party, i].sort((a, b) => a - b) : party.filter((n) => n !== i) })} />
                <span>{custom ? i : edgeNames[i]}</span></label>)}</span></Field>
            <label className="ga-form-check"><input type="checkbox" checked={!!hull.overrides.shopfront}
              onChange={(e) => setOver({ shopfront: e.target.checked || undefined })} /><span>{t('Shop front')}</span></label>
          </div></> : null}
        {ready && stack ? <>
          <div className="ga-form-row">
            <Field label={t('Module')}><select className="ga-input" value={stack.module} onChange={(e) => setStack({ module: e.target.value, colors: undefined })}>
              {Object.entries(options.modules).map(([key, m]) => <option key={key} value={key}>{`${key} · ${m[0]} × ${m[2]} m`}</option>)}</select></Field>
            <Num label={t('Columns')} value={stack.columns} range={limits.columns} onChange={(v) => setStack({ columns: v })} />
            <Num label={t('Rows')} value={stack.rows} range={limits.rows} onChange={(v) => setStack({ rows: v })} />
            <Num label={t('Levels')} value={stack.levels} range={limits.levels} onChange={(v) => setStack({ levels: v })} />
            <Num label={t('Gap (m)')} value={stack.gap_m} range={limits.gap_m} step={0.1} onChange={(v) => setStack({ gap_m: v })} />
          </div>
          <div className="ga-form-row">
            <label className="ga-form-check"><input type="checkbox" checked={stack.walkways} onChange={(e) => setStack({ walkways: e.target.checked })} /><span>{t('Walkways')}</span></label>
            <label className="ga-form-check"><input type="checkbox" checked={stack.stairs} onChange={(e) => setStack({ stairs: e.target.checked })} /><span>{t('Stairs')}</span></label>
          </div></> : null}
        {ready ? <>
          <div className="ga-form-row">
            <Num label="x" value={place.x} range={[-1e6, 1e6]} step={0.5} onChange={(v) => setPlace({ ...place, x: v })} />
            <Num label="z" value={place.z} range={[-1e6, 1e6]} step={0.5} onChange={(v) => setPlace({ ...place, z: v })} />
            <Num label={t('Rotation')} value={place.yaw_deg} range={[-360, 360]} step={5} onChange={(v) => setPlace({ ...place, yaw_deg: v })} />
            <Field label={t('Look')}><button type="button" className="ga-btn ga-btn-sm"
              onClick={() => setSpec({ ...spec, seed: Math.floor(Math.random() * 1000) })}>{t('Another look')}</button></Field>
          </div>
          <WindowGlowEditor value={glow} onChange={setGlow} />
          {id ? <FacadeSignsEditor signs={signs} onChange={setSigns} revision={String(revision)}
            wallsPath={`/world/buildings/${encodeURIComponent(id)}/walls`} />
            : <p className="ga-hint">{t('Neon signs can be hung once the building stands.')}</p>}
        </> : null}
        {error ? <p className="ga-field-warn" role="alert">{error}</p> : null}
      </div>
      <div className="ga-modal-footer">
        {/* A new building may be put up as the dialog opens, so only a stored one rests while it is unchanged. */}
        <DetailToolbar inline saveKind={!id ? 'create' : needsBlender ? 'blender' : undefined} dirty={id ? dirty : dirty || undefined}
          saving={busy} saveDisabled={!ready} onSave={() => { void save() }} onDiscard={id ? discard : undefined} onCancel={onClose} />
      </div>
    </div>
  </div>{discardDialog}</>, document.body)
}
