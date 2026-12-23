import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { MutableRefObject } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { MapCanvas, useMapView } from '../map/MapCanvas'
import { PolygonHandles } from '../map/PolygonHandles'
import { boundaryLocal, isPlaced } from '../map/PlacementLayer'
import { UNKNOWN_COLOR } from '../map/TerrainLayer'
import {
  FIT_FALLBACK_PX_PER_M, fitBounds, formatAreaM2, localToWorld, pointInPolygon, pointsBounds, polygonAreaM2,
  polygonCentroid, worldPolyToPath, worldToScreen, type View,
} from '../map/mapMath'
import { isOverlay, type EditorLocation, type TerrainPayload } from '../map/mapTypes'
import type { Catalog } from './atmosphereMath'
import { outlineCrosses, roundPt, type Pt } from './zoneOutline'

const COL_ZONE = '#c084fc'
const COL_SELECTED = '#58a6ff'
const COL_DRAFT = '#3fb950'
const COL_CROSSES = '#f85149'
/** A click this near to the first point closes the outline that is being drawn. */
const CLOSE_PX = 12

/** What the map needs of one zone. */
export interface MapZone {
  key: string
  label: string
  outline: Pt[]
  blend: number
  priority: number
}

interface Shape { id: string; name: string; color: string; outline: Pt[]; overlay: boolean }
interface Background { areas: Shape[]; places: Shape[] }

/** The painted ground and the places, for orientation only. */
function useBackground(): { data: Background | null; error: string } {
  const [data, setData] = useState<Background | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    Promise.all([apiGet<TerrainPayload>('/play/terrain'), apiGet<{ locations?: EditorLocation[] }>('/world/locations')])
      .then(([terrain, world]) => {
        if (!live) return
        const types = new Map(terrain.types.map(type => [type.kind, type]))
        setData({
          areas: terrain.areas.map(area => {
            const type = types.get(area.kind)
            return { id: area.id, name: type?.name || area.kind, color: type?.color || UNKNOWN_COLOR, outline: area.polygon, overlay: isOverlay(type) }
          }),
          places: (world.locations ?? []).filter(isPlaced).map(loc => ({
            id: loc.id, name: loc.name || loc.id, color: '', overlay: false,
            outline: (boundaryLocal(loc) ?? [[0, 0]]).map(([x, z]) => {
              const p = localToWorld(loc.pos_x!, loc.pos_z!, loc.yaw_deg ?? 0, x, z)
              return [p.x, p.z] as Pt
            }),
          })),
        })
      })
      .catch(e => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [])
  return { data, error }
}

/** Shows the whole picture once, when the canvas is measured and everything is loaded, and on every new `turn`. */
function Fit({ points, turn, done, onView }: {
  points: Pt[] | null
  turn: number
  /** The last turn shown; kept outside, because a hidden canvas drops its children. */
  done: MutableRefObject<number>
  onView: (view: View) => void
}) {
  const { w, h } = useMapView()
  useEffect(() => {
    if (!w || !h || !points || done.current === turn) return
    done.current = turn
    const bounds = pointsBounds(points)
    if (bounds) onView(fitBounds(bounds, w, h))
  }, [w, h, points, turn, done, onView])
  return null
}

function BackgroundLayer({ data, copying, hover }: { data: Background; copying: boolean; hover: string }) {
  const { view, w, h } = useMapView()
  return <g pointerEvents="none">
    {data.areas.map(area => <path key={area.id} data-area={area.id} d={worldPolyToPath(area.outline, view, w, h)}
      fill={area.overlay ? 'none' : area.color} fillOpacity={area.id === hover ? 0.6 : copying ? 0.35 : 0.2}
      stroke={area.id === hover ? COL_DRAFT : area.color} strokeWidth={area.id === hover ? 2.5 : 1}
      strokeOpacity={area.id === hover ? 1 : 0.35} strokeDasharray={area.overlay ? '3 4' : undefined} />)}
    {data.places.map(place => {
      const [x, z] = polygonCentroid(place.outline)
      const at = worldToScreen(x, z, view, w, h)
      return <g key={place.id} opacity={0.55}>
        {place.outline.length >= 3
          ? <path d={worldPolyToPath(place.outline, view, w, h)} fill="#8b949e" fillOpacity={0.25} stroke="#8b949e" />
          : <circle cx={at.x} cy={at.y} r={3} fill="#8b949e" />}
        <text x={at.x} y={at.y - 5} fontSize={10} textAnchor="middle" fill="#c9d1d9">{place.name}</text>
      </g>
    })}
  </g>
}

/** The transition of a zone: the band between its outline and the line `blend` metres outside of it. A stroke
 *  with round joins IS that shape — every point nearer than half its width — so no offset is computed. */
function Transition({ outline, blend, color }: { outline: readonly Pt[]; blend: number; color: string }) {
  const { view, w, h } = useMapView()
  const id = useId()
  const reach = 2 * blend * view.pxPerM
  if (!(reach > 0) || outline.length < 3) return null
  const d = worldPolyToPath(outline, view, w, h)
  const shape = { d, stroke: '#fff', fill: '#fff', strokeLinejoin: 'round' as const }
  return <g data-transition={blend}>
    <mask id={id + 'band'} maskUnits="userSpaceOnUse" x={0} y={0} width={w} height={h}>
      <path {...shape} strokeWidth={reach} />
      <path d={d} fill="#000" />
    </mask>
    <mask id={id + 'edge'} maskUnits="userSpaceOnUse" x={0} y={0} width={w} height={h}>
      <path {...shape} strokeWidth={reach + 1.5} />
      <path {...shape} stroke="#000" fill="#000" strokeWidth={Math.max(0, reach - 1.5)} />
    </mask>
    <rect width={w} height={h} fill={color} opacity={0.12} mask={`url(#${id}band)`} />
    <rect width={w} height={h} fill={color} opacity={0.7} mask={`url(#${id}edge)`} />
  </g>
}

function ZoneShape({ zone }: { zone: MapZone }) {
  const { view, w, h } = useMapView()
  if (zone.outline.length < 3) return null
  const color = outlineCrosses(zone.outline) ? COL_CROSSES : COL_ZONE
  return <g pointerEvents="none" data-map-zone={zone.key}>
    <Transition outline={zone.outline} blend={zone.blend} color={color} />
    <path d={worldPolyToPath(zone.outline, view, w, h)} fill={color} fillOpacity={0.12} stroke={color} strokeWidth={1.5} />
  </g>
}

function ZoneName({ zone, selected }: { zone: MapZone; selected: boolean }) {
  const { view, w, h } = useMapView()
  if (zone.outline.length < 3) return null
  const [x, z] = polygonCentroid(zone.outline)
  const at = worldToScreen(x, z, view, w, h)
  return <text x={at.x} y={at.y} fontSize={12} fontWeight={600} textAnchor="middle" pointerEvents="none"
    fill={selected ? COL_SELECTED : '#e9d5ff'} stroke="#0d1117" strokeWidth={3} paintOrder="stroke">{zone.label}</text>
}

function Draft({ points, cursor }: { points: Pt[]; cursor: Pt | null }) {
  const { view, w, h } = useMapView()
  const color = outlineCrosses(points, false) ? COL_CROSSES : COL_DRAFT
  const line = cursor ? [...points, cursor] : points
  return <g pointerEvents="none">
    <path d={worldPolyToPath(line, view, w, h, false)} fill="none" stroke={color} strokeWidth={2} strokeDasharray="7 4" />
    {points.map(([x, z], i) => {
      const at = worldToScreen(x, z, view, w, h)
      return <circle key={i} cx={at.x} cy={at.y} r={i ? 4 : 7} fill={i ? color : '#0d1117'} stroke={color} strokeWidth={2} />
    })}
  </g>
}

/**
 * The zones on the map: outline and transition of each, the selected one with draggable points; a new one is
 * drawn or copied from a painted area. Nothing is written here: every gesture ends in a callback.
 */
export function AtmosphereZoneMap({ limits, zones, selected, onSelect, onOutline, onCreate }: {
  limits: Catalog['zones']
  zones: MapZone[]
  selected: string
  onSelect: (key: string) => void
  onOutline: (key: string, outline: Pt[]) => void
  onCreate: (outline: Pt[]) => void
}) {
  const { t } = useI18n()
  const { data, error } = useBackground()
  const [view, setView] = useState<View>({ cx: 0, cz: 0, pxPerM: FIT_FALLBACK_PX_PER_M })
  const [turn, setTurn] = useState(0)
  const fitted = useRef(-1)
  const [tool, setTool] = useState<'draw' | 'copy' | null>(null)
  const [draft, setDraft] = useState<Pt[]>([])
  const [cursor, setCursor] = useState<Pt | null>(null)
  const [hover, setHover] = useState('')
  const [note, setNote] = useState('')
  /** The answer to a copy is awaited: no second one meanwhile. */
  const [waiting, setWaiting] = useState(false)
  /** Counts the copies; whoever ends one raises it, and an answer with an older number is dropped. */
  const request = useRef(0)
  useEffect(() => () => { request.current++ }, [])
  const [least, most] = limits.points
  const full = zones.length >= limits.max
  const current = zones.find(zone => zone.key === selected)
  // What a zone picture spans: the outline and as much around it as its transition reaches.
  const points = useMemo<Pt[] | null>(() => (data || error ? [
    ...zones.flatMap(zone => zone.outline.flatMap(([x, z]) =>
      [[x - zone.blend, z - zone.blend], [x + zone.blend, z + zone.blend]] as Pt[])),
    ...(data ? [...data.areas, ...data.places].flatMap(shape => shape.outline) : []),
  ] : null), [data, error, zones])

  const stop = () => { request.current++; setWaiting(false); setTool(null); setDraft([]); setCursor(null); setHover(''); setNote('') }
  const start = (next: 'draw' | 'copy') => { stop(); setTool(next) }
  const finish = (outline: Pt[]) => { stop(); onCreate(outline) }
  // What a request or a key press meets later is the state of that moment, not of this render.
  const live = useRef({ stop, finish })
  live.current = { stop, finish }

  useEffect(() => {
    if (!tool) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') live.current.stop()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tool])

  const areaAt = (x: number, z: number) => data?.areas.filter(area => pointInPolygon(x, z, area.outline)).pop()
  const copy = async (id: string) => {
    if (waiting) return
    const mine = ++request.current
    setNote('')
    setWaiting(true)
    try {
      const got = await apiGet<{ outline: Pt[] }>('/admin/world-settings/atmosphere/area-outline?area_id=' + encodeURIComponent(id))
      if (mine === request.current) live.current.finish(got.outline)
    } catch (e) {
      if (mine !== request.current) return
      setWaiting(false)
      setNote((e as Error).message)
    }
  }
  const click = (x: number, z: number) => {
    if (tool === 'copy') {
      const area = areaAt(x, z)
      if (area) void copy(area.id)
      return
    }
    if (tool === 'draw') {
      const near = (p: Pt) => Math.hypot(p[0] - x, p[1] - z) * view.pxPerM
      if (draft.length >= least && near(draft[0]) <= CLOSE_PX) finish(draft)
      else if (draft.length >= most) setNote(t('An outline holds at most {n} points.').replace('{n}', String(most)))
      else if (!draft.length || near(draft[draft.length - 1]) > 2) setDraft([...draft, roundPt(x, z)])
      return
    }
    // Where zones overlap, the one that lies on top.
    const hit = zones.filter(zone => pointInPolygon(x, z, zone.outline))
      .reduce<MapZone | null>((top, zone) => (top && top.priority > zone.priority ? top : zone), null)
    if (hit) onSelect(hit.key)
  }
  const edit = (outline: Pt[]) => { setNote(''); onOutline(selected, outline) }
  const crossing = zones.filter(zone => zone.outline.length >= 3 && outlineCrosses(zone.outline))

  return <div className="ga-atm-map">
    <div className="ga-atm-zone-actions">
      {tool ? <>
        {tool === 'draw'
          ? <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={draft.length < least} onClick={() => finish(draft)}>
              {t('Done ({n} points)').replace('{n}', String(draft.length))}</button>
          : <select className="ga-input" value="" disabled={waiting} aria-label={t('Terrain area')} onChange={e => { void copy(e.target.value) }}>
              <option value="" disabled>{t('Terrain area')} …</option>
              {data?.areas.map((area, i) => <option key={area.id} value={area.id}>
                {i + 1}. {area.name} · {formatAreaM2(polygonAreaM2(area.outline))}</option>)}
            </select>}
        <button type="button" className="ga-btn ga-btn-sm" onClick={stop}>{t('Cancel')}</button>
      </> : <>
        <button type="button" className="ga-btn ga-btn-sm" disabled={full} onClick={() => start('draw')}>+ {t('Draw a zone')}</button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={full || !data?.areas.length} onClick={() => start('copy')}>+ {t('Copy a terrain area')}</button>
      </>}
      <span className="ga-atm-map-gap" />
      <button type="button" className="ga-btn ga-btn-sm" onClick={() => setTurn(turn + 1)}>{t('Fit view')}</button>
    </div>
    <p className="ga-hint">{tool === 'draw' ? t('Click the corners one after the other; a click on the first one or Done closes the outline. Esc cancels.')
      : tool === 'copy' ? t('Click the terrain area whose outline the zone shall get. It is a copy: later changes to the ground do not move the zone. Esc cancels.')
        : full ? t('A world holds at most {n} zones.').replace('{n}', String(limits.max))
          : current ? t('Drag a point to move it, double-click it to remove it, click the line to insert one.')
            : t('Click a zone to select it.')}</p>
    {(note || error) && <p role="alert" className="ga-atm-refused">{note || t('Failed to load') + ': ' + error}</p>}
    {crossing.length > 0 && <p role="alert" className="ga-atm-refused">{t('The outline crosses itself and cannot be saved like this: {names}')
      .replace('{names}', () => crossing.map(zone => zone.label).join(', '))}</p>}
    <MapCanvas view={view} onViewChange={setView} className="ga-atm-map-canvas" cursor={tool ? 'crosshair' : undefined}
      onBackgroundClick={click} onPointerWorldMove={(x, z) => {
        if (tool === 'draw') setCursor([x, z])
        else if (tool === 'copy') setHover(areaAt(x, z)?.id ?? '')
      }}>
      <Fit points={points} turn={turn} done={fitted} onView={setView} />
      {data && <BackgroundLayer data={data} copying={tool === 'copy'} hover={hover} />}
      {zones.filter(zone => zone !== current || tool).map(zone => <ZoneShape key={zone.key} zone={zone} />)}
      {current && !tool && <PolygonHandles points={current.outline} closed minPoints={least}
        color={pts => (outlineCrosses(pts) ? COL_CROSSES : COL_SELECTED)}
        underlay={pts => <Transition outline={pts} blend={current.blend} color={outlineCrosses(pts) ? COL_CROSSES : COL_SELECTED} />}
        onMove={(i, x, z) => edit(current.outline.map((p, k) => (k === i ? roundPt(x, z) : p)))}
        onDelete={i => {
          if (current.outline.length > least) edit(current.outline.filter((_, k) => k !== i))
          else setNote(t('An outline needs at least {n} points.').replace('{n}', String(least)))
        }}
        onInsert={(i, x, z) => {
          if (current.outline.length < most) edit([...current.outline.slice(0, i), roundPt(x, z), ...current.outline.slice(i)])
          else setNote(t('An outline holds at most {n} points.').replace('{n}', String(most)))
        }} />}
      {zones.map(zone => <ZoneName key={zone.key} zone={zone} selected={zone === current} />)}
      {tool === 'draw' && <Draft points={draft} cursor={cursor} />}
    </MapCanvas>
  </div>
}
