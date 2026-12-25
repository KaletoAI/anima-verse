/**
 * Elevated railways in the map editor (Paket 6, stage 4): viaducts and the
 * trains on them.
 *
 * They are rows of their own (`GET/POST/PUT/DELETE /world/scenery`), apart from
 * the map's bulk draft, with their own Save. The server rounds the corners,
 * places the pillars and refuses what does not fit; the map draws its finished
 * geometry (`viaducts`) and, while one is being edited, the path as it was
 * clicked. An unsaved draft counts as an unsaved change of the tab.
 */
import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { useI18n } from '../../i18n/I18nProvider'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { markOf, useVariantMarks } from '../../lib/variantMarks'
import { useMapView } from './MapCanvas'
import { blockerBoxCorners, worldPolyToPath, worldToScreen } from './mapMath'
import { PolygonHandles } from './PolygonHandles'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useConfirm } from '../../lib/useConfirm'
import { useDraft } from '../../lib/useDraft'

type Pt = [number, number]

interface ViaductSpec {
  path: Pt[]
  deck_height_m: number
  width_m: number
  pillar_spacing_m: number
  pillar_size_m: number
  pillar_offset_m: number
  run_out_m: number
  track_count: number
  style: string
}

interface TrainSpec {
  viaduct_id: string
  track: number
  interval_s: number
  offset_s: number
  length_cars: number
  speed_mps: number
  direction: string
  lights: boolean
  sound: boolean
  shake_lights: boolean
  color: string
}

interface SceneryRow {
  id: string
  kind: 'viaduct' | 'train_line'
  label: string
  text: string
  spec: ViaductSpec | TrainSpec
}

interface ViaductGeometry {
  id: string
  line: Pt[]
  width_m: number
  pillar_size_m: number
  pillars: Array<[number, number, number]>
}

interface SceneryAnswer {
  scenery: SceneryRow[]
  viaducts: ViaductGeometry[]
}

interface Draft<S> { id: string; label: string; spec: S }

const COL_DECK = '#a5b4c8'
const COL_DRAFT = '#e3b341'
const MAX_POINTS = 32

const r2 = (v: number): number => Math.round(v * 100) / 100

const NEW_VIADUCT: ViaductSpec = {
  path: [], deck_height_m: 14, width_m: 6, pillar_spacing_m: 24, pillar_size_m: 1.6,
  pillar_offset_m: 12, run_out_m: 0, track_count: 1, style: 'concrete',
}
const NEW_TRAIN: Omit<TrainSpec, 'viaduct_id'> = {
  track: 1, interval_s: 180, offset_s: 0, length_cars: 4, speed_mps: 16, direction: 'forward',
  lights: true, sound: true, shake_lights: false, color: '#8a929c',
}

export interface RailwaysApi {
  rows: SceneryRow[]
  viaducts: ViaductGeometry[]
  draft: Draft<ViaductSpec> | null
  drawing: boolean
  train: Draft<TrainSpec> | null
  /** The open form differs from what is stored (a new one: from what it opened with). */
  dirty: boolean
  busy: boolean
  error: string
  reload: () => Promise<void>
  startNew: () => void
  edit: (row: SceneryRow) => void
  startTrain: (viaduct: SceneryRow) => void
  patchDraft: (part: Partial<ViaductSpec>) => void
  patchTrain: (part: Partial<TrainSpec>) => void
  setLabel: (label: string) => void
  finishPath: () => void
  /** Back to what is stored; the form stays open. */
  discard: () => void
  /** Closes the form. */
  cancel: () => void
  save: () => Promise<void>
  remove: (id: string) => Promise<void>
  /** A click on the map while the railway tool is in hand. */
  mapClick: (x: number, z: number) => void
}

export function useRailways({ onSaved }: {
  /** After every write — the pillars are walk blockers of `/play/terrain`. */
  onSaved: () => void
}): RailwaysApi {
  const { t } = useI18n()
  const [data, setData] = useState<SceneryAnswer>({ scenery: [], viaducts: [] })
  const { draft, setDraft, load: loadDraft, dirty: draftDirty } = useDraft<Draft<ViaductSpec>>()
  const [drawing, setDrawing] = useState(false)
  const { draft: train, setDraft: setTrain, load: loadTrain, dirty: trainDirty } = useDraft<Draft<TrainSpec>>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const reload = useCallback(async () => {
    try {
      setData(await apiGet<SceneryAnswer>('/world/scenery'))
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])
  useEffect(() => { void reload() }, [reload])

  const cancel = useCallback(() => {
    loadDraft(null)
    loadTrain(null)
    setDrawing(false)
    setError('')
  }, [loadDraft, loadTrain])
  const startNew = useCallback(() => {
    cancel()
    loadDraft({ id: '', label: '', spec: NEW_VIADUCT })
    setDrawing(true)
  }, [cancel, loadDraft])
  const edit = useCallback((row: SceneryRow) => {
    cancel()
    if (row.kind === 'viaduct') loadDraft({ id: row.id, label: row.label, spec: row.spec as ViaductSpec })
    else loadTrain({ id: row.id, label: row.label, spec: row.spec as TrainSpec })
  }, [cancel, loadDraft, loadTrain])
  const discard = useCallback(() => {
    const row = data.scenery.find((r) => r.id === (draft ?? train)?.id)
    if (row) edit(row)
    else cancel()
  }, [cancel, data, draft, edit, train])
  const startTrain = useCallback((viaduct: SceneryRow) => {
    cancel()
    const used = data.scenery.filter((r) => r.kind === 'train_line'
      && (r.spec as TrainSpec).viaduct_id === viaduct.id).map((r) => (r.spec as TrainSpec).track)
    loadTrain({ id: '', label: '', spec: { ...NEW_TRAIN, viaduct_id: viaduct.id, track: used.includes(1) ? 2 : 1 } })
  }, [cancel, data, loadTrain])
  const patchDraft = useCallback((part: Partial<ViaductSpec>) => {
    setDraft((d) => (d ? { ...d, spec: { ...d.spec, ...part } } : d))
  }, [setDraft])
  const patchTrain = useCallback((part: Partial<TrainSpec>) => {
    setTrain((d) => (d ? { ...d, spec: { ...d.spec, ...part } } : d))
  }, [setTrain])
  const setLabel = useCallback((label: string) => {
    setDraft((d) => (d ? { ...d, label } : d))
    setTrain((d) => (d ? { ...d, label } : d))
  }, [setDraft, setTrain])
  const finishPath = useCallback(() => setDrawing(false), [])
  const mapClick = useCallback((x: number, z: number) => {
    if (!drawing || !draft) return
    if (draft.spec.path.length >= MAX_POINTS) {
      setError(t('A viaduct holds at most {n} points').replace('{n}', String(MAX_POINTS)))
      return
    }
    patchDraft({ path: [...draft.spec.path, [r2(x), r2(z)]] })
  }, [draft, drawing, patchDraft, t])

  const write = useCallback(async (job: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await job()
      cancel()
      await reload()
      onSaved()
    } catch (e) {
      // The draft stays: the refusal names what to fix in it.
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }, [cancel, onSaved, reload])
  const save = useCallback(async () => {
    const d = draft ?? train
    if (!d) return
    const body = { kind: draft ? 'viaduct' : 'train_line', label: d.label, spec: d.spec }
    await write(() => (d.id
      ? apiPut('/world/scenery/' + encodeURIComponent(d.id), body)
      : apiPost('/world/scenery', body)))
  }, [draft, train, write])
  const remove = useCallback(async (id: string) => {
    await write(() => apiDelete('/world/scenery/' + encodeURIComponent(id) + '?with_lines=true'))
  }, [write])

  return {
    rows: data.scenery, viaducts: data.viaducts, draft, drawing, train, dirty: draftDirty || trainDirty, busy, error,
    reload, startNew, edit, startTrain, patchDraft, patchTrain, setLabel, finishPath, discard, cancel, save,
    remove, mapClick,
  }
}

/** The decks and pillars as the server computed them, and the path being edited. */
export function RailwayLayer({ rail, editable }: { rail: RailwaysApi; editable: boolean }) {
  const { view, w, h } = useMapView()
  const d = rail.draft
  return (
    <g>
      <g pointerEvents="none">
        {rail.viaducts.map((v) => {
          const edited = d?.id === v.id
          return (
            <g key={v.id} opacity={edited ? 0.45 : 1}>
              <path d={worldPolyToPath(v.line, view, w, h, false)} fill="none" stroke={COL_DECK}
                strokeOpacity={0.4} strokeWidth={Math.max(2, v.width_m * view.pxPerM)} strokeLinejoin="round" />
              <path d={worldPolyToPath(v.line, view, w, h, false)} fill="none" stroke={COL_DECK}
                strokeWidth={1.5} strokeDasharray="2 4" />
              {v.pillars.map(([x, z, yaw], i) => (
                <path key={i} fill={COL_DECK} d={worldPolyToPath(blockerBoxCorners({
                  x, z, yaw_deg: yaw, half_w: v.pillar_size_m / 2,
                  half_d: v.pillar_size_m / 2,
                }), view, w, h)} />
              ))}
            </g>
          )
        })}
      </g>
      {d && d.spec.path.length && (rail.drawing || !editable) ? (() => {
        const last = d.spec.path[d.spec.path.length - 1]
        const s = worldToScreen(last[0], last[1], view, w, h)
        return (
          <g pointerEvents="none">
            <path d={worldPolyToPath(d.spec.path, view, w, h, false)} fill="none"
              stroke={COL_DRAFT} strokeWidth={2.5} strokeDasharray="8 4" />
            <circle cx={s.x} cy={s.y} r={4} fill={COL_DRAFT} />
          </g>
        )
      })() : null}
      {d && editable && !rail.drawing ? (
        <PolygonHandles points={d.spec.path} closed={false} color={COL_DRAFT} minPoints={2}
          // There and back again: the handles close every outline, this one has no area.
          outlineOf={(pts) => [...pts, ...pts.slice(1, -1).reverse()]}
          onMove={(i, x, z) => rail.patchDraft({ path: d.spec.path.map((p, k) => (k === i ? [r2(x), r2(z)] as Pt : p)) })}
          onDelete={(i) => { if (d.spec.path.length > 2) rail.patchDraft({ path: d.spec.path.filter((_, k) => k !== i) }) }}
          onInsert={(i, x, z) => {
            if (d.spec.path.length >= MAX_POINTS) return
            const next = [...d.spec.path]
            next.splice(i, 0, [r2(x), r2(z)])
            rail.patchDraft({ path: next })
          }} />
      ) : null}
    </g>
  )
}

export function Row({ label, title, children }: { label: string; title?: string; children: ReactNode }) {
  return (
    <label title={title} style={{ display: 'grid', gridTemplateColumns: '1fr 86px', gap: 6, alignItems: 'center', fontSize: 12 }}>
      <span>{label}</span>
      {children}
    </label>
  )
}

/** A number the server judges: an empty or half-typed field sends nothing. */
export function Num({ label, title, value, step, onChange }: {
  label: string; title?: string; value: number; step?: number; onChange: (v: number) => void
}) {
  const [text, setText] = useState(String(value))
  useEffect(() => { setText((old) => (Number(old) === value && old !== '' ? old : String(value))) }, [value])
  return (
    <Row label={label} title={title}>
      <input className="ga-input" type="number" step={step ?? 1} value={text}
        onChange={(e) => {
          setText(e.target.value)
          const v = Number(e.target.value)
          if (e.target.value !== '' && Number.isFinite(v)) onChange(v)
        }}
        onBlur={() => setText(String(value))} />
    </Row>
  )
}

/** The tray of the Railway tool. */
export function RailwayPanel({ rail, onFocus }: {
  rail: RailwaysApi
  /** Centre the map on a world point. */
  onFocus: (x: number, z: number) => void
}) {
  const { t } = useI18n()
  const { ask, dialog: confirmDialog } = useConfirm()
  const { draft, train } = rail
  const marks = useVariantMarks()
  const viaducts = rail.rows.filter((r) => r.kind === 'viaduct')
  const linesOf = (id: string) => rail.rows.filter((r) => r.kind === 'train_line' && (r.spec as TrainSpec).viaduct_id === id)

  const actions = (row: SceneryRow) => (
    <>
      <button type="button" className="ga-btn ga-btn-sm" onClick={() => {
        rail.edit(row)
        if (row.kind === 'viaduct') {
          const p = (row.spec as ViaductSpec).path
          const mid = p[Math.floor(p.length / 2)]
          onFocus((p[0][0] + mid[0]) / 2, (p[0][1] + mid[1]) / 2)
        }
      }}>{t('Edit')}</button>
      <button type="button" className="ga-btn ga-btn-sm" disabled={rail.busy} onClick={() => ask({
        title: row.kind === 'viaduct' ? t('Delete viaduct') : t('Delete train line'),
        message: (row.kind === 'viaduct' && linesOf(row.id).length
          ? t('“{name}” is deleted for good, with its train lines.') : t('“{name}” is deleted for good.'))
          .replace('{name}', row.label || row.id),
        run: () => rail.remove(row.id) })}>{t('Delete')}</button>
    </>
  )

  const saveBar = (stored: boolean, ready: boolean) => (
    <>
      {rail.error ? <div className="ga-map-tray-hint ga-map-chip-warn" role="alert">{rail.error}</div> : null}
      {/* A new one may be created as it opens, so only a stored one rests while it is unchanged. */}
      <DetailToolbar inline saveKind={stored ? undefined : 'create'} dirty={stored ? rail.dirty : rail.dirty || undefined}
        saving={rail.busy} saveDisabled={!ready} onSave={() => { void rail.save() }}
        onDiscard={stored ? rail.discard : undefined} onCancel={rail.cancel} />
    </>
  )

  if (draft) {
    const s = draft.spec
    return (
      <div className="ga-map-tray-section">
        <div className="ga-map-tray-title">{draft.id ? t('Viaduct') : t('New viaduct')}</div>
        <div className="ga-map-tray-hint">
          {rail.drawing
            ? t('Click the line point by point, at least 5 m apart. Done ends the drawing.')
            : t('Drag a point to move it, double-click it to remove it, click the line to insert one. The server rounds the corners.')}
        </div>
        {rail.drawing ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={s.path.length < 2} onClick={rail.finishPath}>
            {t('Done ({n} points)').replace('{n}', String(s.path.length))}
          </button>
        ) : null}
        <Row label={t('Name')}>
          <input className="ga-input" value={draft.label} onChange={(e) => rail.setLabel(e.target.value)} />
        </Row>
        <Row label={t('Style')}>
          <select className="ga-input" value={s.style} onChange={(e) => rail.patchDraft({ style: e.target.value })}>
            <option value="concrete">{t('Concrete')}</option>
            <option value="steel">{t('Steel')}</option>
            <option value="brick">{t('Brick')}</option>
          </select>
        </Row>
        <Num label={t('Deck height (m)')} title={t('The rails above the highest ground under the line; the deck is level')}
          value={s.deck_height_m} step={0.5} onChange={(v) => rail.patchDraft({ deck_height_m: v })} />
        <Num label={t('Deck width (m)')} value={s.width_m} step={0.5} onChange={(v) => rail.patchDraft({ width_m: v })} />
        <Row label={t('Tracks')} title={t('Two tracks need a deck of 8 m')}>
          <select className="ga-input" value={s.track_count} onChange={(e) => rail.patchDraft({ track_count: Number(e.target.value) })}>
            <option value={1}>1</option>
            <option value={2}>2</option>
          </select>
        </Row>
        <Num label={t('Pillar every (m)')} value={s.pillar_spacing_m} onChange={(v) => rail.patchDraft({ pillar_spacing_m: v })} />
        <Num label={t('Pillar size (m)')} title={t('Pillars block walkers')} value={s.pillar_size_m} step={0.1}
          onChange={(v) => rail.patchDraft({ pillar_size_m: v })} />
        <Num label={t('First pillar after (m)')} title={t('Shifts all pillars along the line')} value={s.pillar_offset_m}
          onChange={(v) => rail.patchDraft({ pillar_offset_m: v })} />
        <Num label={t('Run on at both ends (m)')} title={t('Carries the viaduct on beyond both ends, out of the world into the haze')}
          value={s.run_out_m} step={10} onChange={(v) => rail.patchDraft({ run_out_m: v })} />
        {saveBar(!!draft.id, s.path.length >= 2)}
      </div>
    )
  }

  if (train) {
    const s = train.spec
    return (
      <div className="ga-map-tray-section">
        <div className="ga-map-tray-title">{train.id ? t('Train line') : t('New train line')}</div>
        <Row label={t('Name')}>
          <input className="ga-input" value={train.label} onChange={(e) => rail.setLabel(e.target.value)} />
        </Row>
        <Num label={t('A train every (s)')} value={s.interval_s} step={10} onChange={(v) => rail.patchTrain({ interval_s: v })} />
        <Num label={t('Shifted by (s)')} title={t('Moves the beat, so two lines do not pass at the same moment')} value={s.offset_s}
          onChange={(v) => rail.patchTrain({ offset_s: v })} />
        <Num label={t('Cars')} value={s.length_cars} onChange={(v) => rail.patchTrain({ length_cars: v })} />
        <Num label={t('Speed (m/s)')} value={s.speed_mps} onChange={(v) => rail.patchTrain({ speed_mps: v })} />
        <Row label={t('Track')}>
          <select className="ga-input" value={s.track} onChange={(e) => rail.patchTrain({ track: Number(e.target.value) })}>
            <option value={1}>1</option>
            <option value={2}>2</option>
          </select>
        </Row>
        <Row label={t('Direction')} title={t('Forward = from the first point of the line to its last')}>
          <select className="ga-input" value={s.direction} onChange={(e) => rail.patchTrain({ direction: e.target.value })}>
            <option value="forward">{t('Forward')}</option>
            <option value="back">{t('Back')}</option>
          </select>
        </Row>
        <Row label={t('Colour')}>
          <input type="color" value={s.color} onChange={(e) => rail.patchTrain({ color: e.target.value })} />
        </Row>
        <label className="ga-map-toolbar-check" title={t('Takes one light of the light budget while it passes')}>
          <input type="checkbox" checked={s.lights} onChange={(e) => rail.patchTrain({ lights: e.target.checked })} />
          {t('Lit windows')}
        </label>
        <label className="ga-map-toolbar-check">
          <input type="checkbox" checked={s.sound} onChange={(e) => rail.patchTrain({ sound: e.target.checked })} />
          {t('Sound')}
        </label>
        <label className="ga-map-toolbar-check">
          <input type="checkbox" checked={s.shake_lights} onChange={(e) => rail.patchTrain({ shake_lights: e.target.checked })} />
          {t('Lamps under it tremble')}
        </label>
        {saveBar(!!train.id, true)}
      </div>
    )
  }

  return (
    <div className="ga-map-tray-section">
      <div className="ga-map-tray-title">{t('Railways')}</div>
      <HiddenHere kinds={['viaduct', 'train_line']} />
      {viaducts.length === 0 ? (
        <div className="ga-map-tray-hint">{t('No viaduct yet. Draw one: pillars that block walkers, a deck nobody can step on, and trains on the beat.')}</div>
      ) : null}
      {viaducts.map((v) => {
        const lines = linesOf(v.id)
        return (
          <div key={v.id} style={{ display: 'flex', flexDirection: 'column', gap: 4, paddingBottom: 8, borderBottom: '1px solid var(--border, #30363d)' }}>
            <strong style={{ fontSize: 12 }}>{v.label || v.id} <VariantMark mark={markOf(marks, 'scenery', v.id)} /></strong>
            <div className="ga-map-tray-hint">{v.text}</div>
            <div className="ga-map-chip-actions">{actions(v)}</div>
            {lines.map((l) => (
              <div key={l.id} style={{ paddingLeft: 10, display: 'flex', flexDirection: 'column', gap: 4 }}>
                <div className="ga-map-tray-hint">{(l.label ? l.label + ': ' : '') + l.text} <VariantMark mark={markOf(marks, 'scenery', l.id)} /></div>
                <div className="ga-map-chip-actions">{actions(l)}</div>
              </div>
            ))}
            {lines.length < (v.spec as ViaductSpec).track_count ? (
              <button type="button" className="ga-btn ga-btn-sm" onClick={() => rail.startTrain(v)}>{t('Add a train line')}</button>
            ) : null}
          </div>
        )
      })}
      {rail.error ? <div className="ga-map-tray-hint ga-map-chip-warn" role="alert">{rail.error}</div> : null}
      <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" onClick={rail.startNew}>{t('Draw a viaduct')}</button>
      {confirmDialog}
    </div>
  )
}
