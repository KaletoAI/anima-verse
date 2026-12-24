/**
 * Air traffic in the map editor (Paket 6, stage 5): drones, police drones,
 * flying cars and blimps on their ways.
 *
 * Rows of `/world/scenery` like the railways (Railways.tsx), kind
 * `flight_path`: a way of points with a height each, or an orbit. The server
 * rounds the way and refuses what does not fit; the map draws its finished
 * line (`flights`) and, while one is being edited, what was clicked.
 */
import { useCallback, useEffect, useState } from 'react'
import { apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { useI18n } from '../../i18n/I18nProvider'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { markOf, useVariantMarks } from '../../lib/variantMarks'
import { useMapView } from './MapCanvas'
import { worldPolyToPath, worldToScreen } from './mapMath'
import { PolygonHandles } from './PolygonHandles'
import { Num, Row } from './Railways'

type Pt3 = [number, number, number]

interface Orbit { center: [number, number]; radius: number; height: number }
interface Searchlight { sweep_m: number; period_s: number; cone_deg: number; brightness: number; color: string }

interface FlightSpec {
  kind: string
  points: Pt3[] | null
  orbit: Orbit | null
  route: string
  count: number
  speed_mps: number
  lights: boolean
  searchlight: Searchlight | null
  sound: boolean
  screen: string | null
  color: string
}

interface FlightRow { id: string; kind: string; label: string; text: string; spec: FlightSpec }
interface FlightLine { id: string; line: Pt3[] }
interface FlightDraft { id: string; label: string; spec: FlightSpec }

const COL_WAY = '#7cc7ff'
const COL_DRAFT = '#e3b341'
const MAX_POINTS = 32

const r2 = (v: number): number => Math.round(v * 100) / 100
const hovers = (kind: string): boolean => kind === 'drone' || kind === 'police_drone'

const SEARCHLIGHT: Searchlight = { sweep_m: 8, period_s: 12, cone_deg: 18, brightness: 1, color: '#e8f2ff' }
/** What a new way of each kind starts with. */
const START: Record<string, { height: number; radius: number; speed_mps: number; color: string }> = {
  drone: { height: 6, radius: 12, speed_mps: 4, color: '#3a3f46' },
  police_drone: { height: 16, radius: 20, speed_mps: 5, color: '#1c2431' },
  air_car: { height: 45, radius: 120, speed_mps: 20, color: '#5a6472' },
  blimp: { height: 100, radius: 200, speed_mps: 3, color: '#8b93a1' },
}

function fresh(kind: string): FlightSpec {
  return {
    kind, points: [], orbit: null, route: hovers(kind) ? 'back_and_forth' : 'through', count: 1,
    speed_mps: START[kind].speed_mps, lights: true, searchlight: kind === 'police_drone' ? SEARCHLIGHT : null,
    sound: hovers(kind), screen: null, color: START[kind].color,
  }
}

export interface FlightsApi {
  rows: FlightRow[]
  lines: FlightLine[]
  draft: FlightDraft | null
  drawing: boolean
  height: number
  dirty: boolean
  busy: boolean
  error: string
  confirmDelete: string
  reload: () => Promise<void>
  startNew: () => void
  edit: (row: FlightRow) => void
  patch: (part: Partial<FlightSpec>) => void
  setKind: (kind: string) => void
  setShape: (orbit: boolean) => void
  setHeight: (height: number) => void
  setLabel: (label: string) => void
  finish: () => void
  discard: () => void
  save: () => Promise<void>
  askDelete: (id: string) => void
  remove: (id: string) => Promise<void>
  /** A click on the map while the air-traffic tool is in hand. */
  mapClick: (x: number, z: number) => void
}

export function useFlights(): FlightsApi {
  const { t } = useI18n()
  const [data, setData] = useState<{ rows: FlightRow[]; lines: FlightLine[] }>({ rows: [], lines: [] })
  const [draft, setDraft] = useState<FlightDraft | null>(null)
  const [drawing, setDrawing] = useState(false)
  const [height, setHeightValue] = useState(START.drone.height)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirmDelete, setConfirmDelete] = useState('')

  const reload = useCallback(async () => {
    try {
      const got = await apiGet<{ scenery: FlightRow[]; flights: FlightLine[] }>('/world/scenery')
      setData({ rows: got.scenery.filter((r) => r.kind === 'flight_path'), lines: got.flights })
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])
  useEffect(() => { void reload() }, [reload])

  const discard = useCallback(() => {
    setDraft(null)
    setDrawing(false)
    setDirty(false)
    setError('')
    setConfirmDelete('')
  }, [])
  const startNew = useCallback(() => {
    discard()
    setDraft({ id: '', label: '', spec: fresh('drone') })
    setHeightValue(START.drone.height)
    setDrawing(true)
  }, [discard])
  const edit = useCallback((row: FlightRow) => {
    discard()
    setDraft({ id: row.id, label: row.label, spec: row.spec })
    setHeightValue(row.spec.orbit?.height ?? row.spec.points?.[0]?.[1] ?? START[row.spec.kind].height)
  }, [discard])
  const patch = useCallback((part: Partial<FlightSpec>) => {
    setDraft((d) => (d ? { ...d, spec: { ...d.spec, ...part } } : d))
    setDirty(true)
  }, [])
  /** Another kind: its own speed, colour and height; the way stays where it is. */
  const setKind = useCallback((kind: string) => {
    const start = START[kind]
    setHeightValue(start.height)
    setDraft((d) => {
      if (!d) return d
      const base = fresh(kind)
      return {
        ...d,
        spec: {
          ...base, count: d.spec.count,
          points: d.spec.points?.map(([x, , z]) => [x, start.height, z] as Pt3) ?? null,
          orbit: d.spec.orbit ? { ...d.spec.orbit, height: start.height, radius: Math.max(d.spec.orbit.radius, start.radius) } : null,
          route: d.spec.orbit ? 'loop' : base.route,
        },
      }
    })
    setDirty(true)
  }, [])
  const setShape = useCallback((orbit: boolean) => {
    setDraft((d) => {
      if (!d) return d
      const { kind, points, orbit: old } = d.spec
      const at = points?.[0]
      return {
        ...d,
        spec: orbit
          ? { ...d.spec, points: null, route: 'loop', orbit: at ? { center: [at[0], at[2]], radius: START[kind].radius, height } : old }
          : { ...d.spec, orbit: null, route: fresh(kind).route, points: old ? [[old.center[0], old.height, old.center[1]]] : [] },
      }
    })
    setDrawing(true)
    setDirty(true)
  }, [height])
  const setHeight = useCallback((h: number) => {
    setHeightValue(h)
    setDraft((d) => (d ? {
      ...d,
      spec: {
        ...d.spec,
        points: d.spec.points?.map(([x, , z]) => [x, h, z] as Pt3) ?? null,
        orbit: d.spec.orbit ? { ...d.spec.orbit, height: h } : null,
      },
    } : d))
    setDirty(true)
  }, [])
  const setLabel = useCallback((label: string) => {
    setDraft((d) => (d ? { ...d, label } : d))
    setDirty(true)
  }, [])
  const finish = useCallback(() => setDrawing(false), [])
  const mapClick = useCallback((x: number, z: number) => {
    if (!drawing || !draft) return
    const { points, orbit, kind } = draft.spec
    if (!points) {
      patch({ orbit: { center: [r2(x), r2(z)], radius: orbit?.radius ?? START[kind].radius, height } })
      setDrawing(false)
      return
    }
    if (points.length >= MAX_POINTS) {
      setError(t('A flight path holds at most {n} points').replace('{n}', String(MAX_POINTS)))
      return
    }
    patch({ points: [...points, [r2(x), height, r2(z)]] })
  }, [draft, drawing, height, patch, t])

  const write = useCallback(async (job: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await job()
      discard()
      await reload()
    } catch (e) {
      // The draft stays: the refusal names what to fix in it.
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }, [discard, reload])
  const save = useCallback(async () => {
    if (!draft) return
    // An orbit is a loop by itself.
    const { route, ...rest } = draft.spec
    const body = { kind: 'flight_path', label: draft.label, spec: draft.spec.orbit ? rest : { ...rest, route } }
    await write(() => (draft.id
      ? apiPut('/world/scenery/' + encodeURIComponent(draft.id), body)
      : apiPost('/world/scenery', body)))
  }, [draft, write])
  const remove = useCallback(async (id: string) => {
    await write(() => apiDelete('/world/scenery/' + encodeURIComponent(id)))
  }, [write])

  return {
    rows: data.rows, lines: data.lines, draft, drawing, height, dirty, busy, error, confirmDelete,
    reload, startNew, edit, patch, setKind, setShape, setHeight, setLabel, finish, discard, save,
    askDelete: setConfirmDelete, remove, mapClick,
  }
}

/** The ways as the server rounded them, and the one being edited. */
export function FlightLayer({ air, editable }: { air: FlightsApi; editable: boolean }) {
  const { view, w, h } = useMapView()
  const spec = air.draft?.spec
  const flat = (spec?.points ?? []).map(([x, , z]) => [x, z] as [number, number])
  const loop = spec?.route === 'loop'
  const last = flat[flat.length - 1]
  const at = last ? worldToScreen(last[0], last[1], view, w, h) : null
  const centre = spec?.orbit ? worldToScreen(spec.orbit.center[0], spec.orbit.center[1], view, w, h) : null
  return (
    <g>
      <g pointerEvents="none">
        {air.lines.map((f) => (
          <path key={f.id} opacity={air.draft?.id === f.id ? 0.35 : 0.9} fill="none" stroke={COL_WAY} strokeWidth={1.5}
            strokeDasharray="7 5" d={worldPolyToPath(f.line.map(([x, , z]) => [x, z] as [number, number]), view, w, h, false)} />
        ))}
        {centre && spec?.orbit ? (
          <>
            <circle cx={centre.x} cy={centre.y} r={spec.orbit.radius * view.pxPerM} fill="none" stroke={COL_DRAFT}
              strokeWidth={2.5} strokeDasharray="8 4" />
            <circle cx={centre.x} cy={centre.y} r={4} fill={COL_DRAFT} />
          </>
        ) : null}
        {at && (air.drawing || !editable) ? (
          <>
            <path d={worldPolyToPath(flat, view, w, h, false)} fill="none" stroke={COL_DRAFT} strokeWidth={2.5} strokeDasharray="8 4" />
            <circle cx={at.x} cy={at.y} r={4} fill={COL_DRAFT} />
          </>
        ) : null}
      </g>
      {spec?.points && editable && !air.drawing && flat.length >= 2 ? (() => {
        const points = spec.points
        const least = loop ? 3 : 2
        return (
          <PolygonHandles points={flat} closed={loop} color={COL_DRAFT} minPoints={least}
            outlineOf={loop ? undefined : (pts) => [...pts, ...pts.slice(1, -1).reverse()]}
            onMove={(i, x, z) => air.patch({ points: points.map((p, k) => (k === i ? [r2(x), p[1], r2(z)] as Pt3 : p)) })}
            onDelete={(i) => { if (points.length > least) air.patch({ points: points.filter((_, k) => k !== i) }) }}
            onInsert={(i, x, z) => {
              if (points.length >= MAX_POINTS) return
              const next = [...points]
              next.splice(i, 0, [r2(x), points[Math.max(0, i - 1)][1], r2(z)])
              air.patch({ points: next })
            }} />
        )
      })() : null}
    </g>
  )
}

/** The tray of the Air traffic tool. */
export function FlightPanel({ air, onFocus }: {
  air: FlightsApi
  /** Centre the map on a world point. */
  onFocus: (x: number, z: number) => void
}) {
  const { t } = useI18n()
  const marks = useVariantMarks()
  const [screens, setScreens] = useState<Array<{ id: string; name?: string }>>([])
  const blimp = air.draft?.spec.kind === 'blimp'
  useEffect(() => {
    if (!blimp) return
    let gone = false
    void apiGet<{ props?: Array<{ id: string; name?: string; tags?: string[] }> }>('/world/props').then((got) => {
      if (!gone) setScreens((got.props || []).filter((p) => p.tags?.includes('screen')))
    }).catch(() => { /* the field keeps the stored one */ })
    return () => { gone = true }
  }, [blimp])
  const kinds: Array<[string, string]> = [['drone', t('Drone')], ['police_drone', t('Police drone')],
    ['air_car', t('Flying car')], ['blimp', t('Blimp')]]

  if (air.draft) {
    const { id, label, spec: s } = air.draft
    const ready = s.orbit != null || (s.points?.length ?? 0) >= (s.route === 'loop' ? 3 : 2)
    const orbit = s.points === null
    const light = (part: Partial<Searchlight>) => air.patch({ searchlight: { ...(s.searchlight ?? SEARCHLIGHT), ...part } })
    return (
      <div className="ga-map-tray-section">
        <div className="ga-map-tray-title">{id ? t('Flight path') : t('New flight path')}</div>
        <div className="ga-map-tray-hint">
          {!air.drawing
            ? (orbit ? t('The circle is set. “Set again” takes the next click as its middle.')
              : t('Drag a point to move it, double-click it to remove it, click the line to insert one. The server rounds the corners.'))
            : (orbit ? t('Click the middle of the circle.') : t('Click the way point by point. Done ends the drawing.'))}
        </div>
        {air.drawing && !orbit ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={(s.points?.length ?? 0) < 2} onClick={air.finish}>
            {t('Done ({n} points)').replace('{n}', String(s.points?.length ?? 0))}
          </button>
        ) : null}
        <Row label={t('Name')}>
          <input className="ga-input" value={label} onChange={(e) => air.setLabel(e.target.value)} />
        </Row>
        <Row label={t('Vehicle')}>
          <select className="ga-input" value={s.kind} onChange={(e) => air.setKind(e.target.value)}>
            {kinds.map(([k, name]) => <option key={k} value={k}>{name}</option>)}
          </select>
        </Row>
        <Row label={t('Way')}>
          <select className="ga-input" value={orbit ? 'orbit' : 'points'} onChange={(e) => air.setShape(e.target.value === 'orbit')}>
            <option value="points">{t('Points')}</option>
            <option value="orbit">{t('Circle')}</option>
          </select>
        </Row>
        {s.orbit ? (
          <>
            <Num label={t('Radius (m)')} value={s.orbit.radius}
              onChange={(v) => { if (s.orbit) air.patch({ orbit: { ...s.orbit, radius: v } }) }} />
            <button type="button" className="ga-btn ga-btn-sm" onClick={() => air.setShape(true)}>{t('Set again')}</button>
          </>
        ) : null}
        {!orbit ? (
          <Row label={t('At the end')}>
            <select className="ga-input" value={s.route} onChange={(e) => air.patch({ route: e.target.value })}>
              <option value="loop">{t('Round and round')}</option>
              {hovers(s.kind) ? <option value="back_and_forth">{t('There and back')}</option> : null}
              <option value="through">{t('Vanish, start again')}</option>
            </select>
          </Row>
        ) : null}
        <Num label={t('Height (m)')} title={t('Above the ground under each point; sets every point')} value={air.height}
          step={0.5} onChange={air.setHeight} />
        {s.points && s.points.length > 1 ? (
          <details>
            <summary style={{ fontSize: 12, cursor: 'pointer' }}>{t('Height per point')}</summary>
            {s.points.map((p, i) => (
              <Num key={i} label={t('Point {n}').replace('{n}', String(i + 1))} value={p[1]} step={0.5}
                onChange={(v) => { if (s.points) air.patch({ points: s.points.map((q, k) => (k === i ? [q[0], v, q[2]] as Pt3 : q)) }) }} />
            ))}
          </details>
        ) : null}
        <Num label={t('How many')} title={t('Spread evenly over the way')} value={s.count} onChange={(v) => air.patch({ count: v })} />
        <Num label={t('Speed (m/s)')} value={s.speed_mps} step={0.5} onChange={(v) => air.patch({ speed_mps: v })} />
        <Row label={t('Colour')}>
          <input type="color" value={s.color} onChange={(e) => air.patch({ color: e.target.value })} />
        </Row>
        {blimp ? (
          <Row label={t('Screen')} title={t('A screen prop, shown on both flanks')}>
            <select className="ga-input" value={s.screen ?? ''} onChange={(e) => air.patch({ screen: e.target.value || null })}>
              <option value="">{t('None')}</option>
              {s.screen && !screens.some((p) => p.id === s.screen) ? <option value={s.screen}>{s.screen}</option> : null}
              {screens.map((p) => <option key={p.id} value={p.id}>{p.name || p.id}</option>)}
            </select>
          </Row>
        ) : null}
        <label className="ga-map-toolbar-check" title={t('They glow only and take nothing from the light budget')}>
          <input type="checkbox" checked={s.lights} onChange={(e) => air.patch({ lights: e.target.checked })} />
          {t('Position lights')}
        </label>
        <label className="ga-map-toolbar-check">
          <input type="checkbox" checked={s.sound} onChange={(e) => air.patch({ sound: e.target.checked })} />
          {t('Sound')}
        </label>
        <label className="ga-map-toolbar-check" title={t('Takes one light of the light budget per vehicle, at night')}>
          <input type="checkbox" checked={s.searchlight != null}
            onChange={(e) => air.patch({ searchlight: e.target.checked ? SEARCHLIGHT : null })} />
          {t('Searchlight')}
        </label>
        {s.searchlight ? (
          <>
            <Num label={t('Sweeps over (m)')} title={t('How far to each side of the point below it')} value={s.searchlight.sweep_m}
              onChange={(v) => light({ sweep_m: v })} />
            <Num label={t('One sweep (s)')} value={s.searchlight.period_s} onChange={(v) => light({ period_s: v })} />
            <Num label={t('Cone (°)')} value={s.searchlight.cone_deg} onChange={(v) => light({ cone_deg: v })} />
            <Num label={t('Brightness')} value={s.searchlight.brightness} step={0.1} onChange={(v) => light({ brightness: v })} />
            <Row label={t('Light colour')}>
              <input type="color" value={s.searchlight.color} onChange={(e) => light({ color: e.target.value })} />
            </Row>
          </>
        ) : null}
        {air.error ? <div className="ga-map-tray-hint ga-map-chip-warn" role="alert">{air.error}</div> : null}
        <div className="ga-map-chip-actions">
          <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={air.busy || !air.dirty || !ready}
            onClick={() => { void air.save() }}>{air.busy ? t('Saving…') : t('Save')}</button>
          <button type="button" className="ga-btn ga-btn-sm" disabled={air.busy} onClick={air.discard}>{t('Discard')}</button>
        </div>
      </div>
    )
  }

  return (
    <div className="ga-map-tray-section">
      <div className="ga-map-tray-title">{t('Air traffic')}</div>
      <HiddenHere kinds={['flight_path']} />
      <div className="ga-map-tray-hint">
        {air.rows.length ? null : t('Nothing flies here yet. Draw a way for drones, flying cars or a blimp.') + ' '}
        {t('Far traffic over the skyline: Setup → Gameplay → Game.')}
      </div>
      {air.rows.map((row) => (
        <div key={row.id} style={{ display: 'flex', flexDirection: 'column', gap: 4, paddingBottom: 8, borderBottom: '1px solid var(--border, #30363d)' }}>
          <strong style={{ fontSize: 12 }}>{row.label || row.id} <VariantMark mark={markOf(marks, 'scenery', row.id)} /></strong>
          <div className="ga-map-tray-hint">{row.text}</div>
          <div className="ga-map-chip-actions">
            {air.confirmDelete === row.id ? (
              <>
                <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" disabled={air.busy}
                  onClick={() => { void air.remove(row.id) }}>{t('Really delete')}</button>
                <button type="button" className="ga-btn ga-btn-sm" onClick={() => air.askDelete('')}>{t('Cancel')}</button>
              </>
            ) : (
              <>
                <button type="button" className="ga-btn ga-btn-sm" onClick={() => {
                  air.edit(row)
                  const p = row.spec.points?.[0]
                  if (row.spec.orbit) onFocus(row.spec.orbit.center[0], row.spec.orbit.center[1])
                  else if (p) onFocus(p[0], p[2])
                }}>{t('Edit')}</button>
                <button type="button" className="ga-btn ga-btn-sm" onClick={() => air.askDelete(row.id)}>{t('Delete')}</button>
              </>
            )}
          </div>
        </div>
      ))}
      {air.error ? <div className="ga-map-tray-hint ga-map-chip-warn" role="alert">{air.error}</div> : null}
      <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" onClick={air.startNew}>{t('Draw a flight path')}</button>
    </div>
  )
}
