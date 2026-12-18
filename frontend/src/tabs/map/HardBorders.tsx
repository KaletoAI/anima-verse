/**
 * Hard borders in the map editor (package "Harte Grenzen", B7b): the WORLD
 * EDGE (`walk_bounds`) and the ENCLOSURE CHECK.
 *
 * The world edge has its own route (`GET`/`PUT /world/walk-bounds`) and its
 * own Save, apart from the map's bulk draft: it is one ring per world, the
 * server rounds and validates it (3…256 points, simple, positive area), and its
 * answer replaces the draft. An unsaved edge draft still counts as an unsaved
 * change of the tab (`edgeDirty`).
 *
 * The enclosure check asks `GET /world/enclosure` from a clicked start point.
 * It reads the SAVED world, so it is refused while anything is unsaved; the
 * server does the flood fill, the editor only reports and marks the leaks.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiGet, apiPut } from '../../lib/api'
import { useI18n } from '../../i18n/I18nProvider'
import { useMapView } from './MapCanvas'
import { pointsBounds, worldPolyToPath, worldToScreen, type MapBounds } from './mapMath'
import type { EnclosureResult } from './mapTypes'
import { PolygonHandles } from './PolygonHandles'

type Pt = [number, number]

/** Server mirror — `app/core/walk_blockers` (3…256 points). */
export const EDGE_MIN_POINTS = 3
export const EDGE_MAX_POINTS = 256

/** Closing a ring is a click within this many PIXELS of its first point. */
const EDGE_CLOSE_TOL_PX = 10

const COL_EDGE_DRAFT = '#e3b341'

const r2 = (v: number): number => Math.round(v * 100) / 100

function samePoly(a: Pt[] | null, b: Pt[] | null): boolean {
  if (!a || !b) return a === b
  if (a.length !== b.length) return false
  return a.every((p, i) => p[0] === b[i][0] && p[1] === b[i][1])
}

export interface HardBordersState {
  savedEdge: Pt[] | null
  edgeDraft: Pt[] | null
  edgeClosed: boolean
  edgeDirty: boolean
  edgeError: string
  edgeSaving: boolean
  removeArmed: boolean
  picking: boolean
  checking: boolean
  check: EnclosureResult | null
  checkError: string
  useBounds: boolean
  limitView: boolean
}

export interface HardBordersApi extends HardBordersState {
  startDraw: () => void
  startEdit: () => void
  closeDraft: () => void
  discardDraft: () => void
  saveEdge: () => Promise<void>
  armRemove: (on: boolean) => void
  removeEdge: () => Promise<void>
  moveVertex: (i: number, x: number, z: number) => void
  deleteVertex: (i: number) => void
  insertVertex: (i: number, x: number, z: number) => void
  reloadEdge: () => Promise<void>
  /** A click on the map while the borders tool is in hand. */
  mapClick: (x: number, z: number, pxPerM: number) => void
  startPick: () => void
  cancelPick: () => void
  clearCheck: () => void
  setUseBounds: (on: boolean) => void
  setLimitView: (on: boolean) => void
}

export function useHardBorders({ onSaved, viewBox }: {
  /** After a saved or removed edge — the caller reloads `/play/terrain`, whose
   *  `blockers` then carry the new ring. */
  onSaved: () => void
  /** The world rectangle the map shows right now ("Limit to view"). */
  viewBox: () => MapBounds | null
}): HardBordersApi {
  const { t } = useI18n()
  const [savedEdge, setSavedEdge] = useState<Pt[] | null>(null)
  const [edgeDraft, setEdgeDraft] = useState<Pt[] | null>(null)
  const [edgeClosed, setEdgeClosed] = useState(false)
  const [edgeError, setEdgeError] = useState('')
  const [edgeSaving, setEdgeSaving] = useState(false)
  const [removeArmed, setRemoveArmed] = useState(false)
  const [picking, setPicking] = useState(false)
  const [checking, setChecking] = useState(false)
  const [check, setCheck] = useState<EnclosureResult | null>(null)
  const [checkError, setCheckError] = useState('')
  const [useBounds, setUseBounds] = useState(true)
  const [limitView, setLimitView] = useState(false)
  const seqRef = useRef(0)

  useEffect(() => {
    let live = true
    apiGet<{ walk_bounds: Pt[] | null }>('/world/walk-bounds')
      .then((r) => { if (live) setSavedEdge(r?.walk_bounds || null) })
      .catch((e) => { if (live) setEdgeError((e as Error).message) })
    return () => { live = false }
  }, [])

  // An empty "Draw edge" is no change yet — nothing to warn about or to save.
  const edgeDirty = edgeDraft !== null && edgeDraft.length > 0
    && !(edgeClosed && samePoly(edgeDraft, savedEdge))

  /** Re-read the saved edge (the map's Reload): "Edit edge" must start from
   *  what the server holds now, not from the copy of the first load. */
  const reloadEdge = useCallback(async () => {
    try {
      const r = await apiGet<{ walk_bounds: Pt[] | null }>('/world/walk-bounds')
      setSavedEdge(r?.walk_bounds || null)
    } catch (e) {
      setEdgeError((e as Error).message)
    }
  }, [])

  const startDraw = useCallback(() => {
    setEdgeDraft([])
    setEdgeClosed(false)
    setEdgeError('')
    setRemoveArmed(false)
    setPicking(false)
  }, [])
  const startEdit = useCallback(() => {
    if (!savedEdge) return
    setEdgeDraft(savedEdge.map((p) => [p[0], p[1]] as Pt))
    setEdgeClosed(true)
    setEdgeError('')
    setRemoveArmed(false)
    setPicking(false)
  }, [savedEdge])
  const closeDraft = useCallback(() => {
    if (!edgeDraft || edgeDraft.length < EDGE_MIN_POINTS) {
      setEdgeError(t('The world edge needs at least {n} points')
        .replace('{n}', String(EDGE_MIN_POINTS)))
      return
    }
    setEdgeClosed(true)
    setEdgeError('')
  }, [edgeDraft, t])
  const discardDraft = useCallback(() => {
    setEdgeDraft(null)
    setEdgeClosed(false)
    setEdgeError('')
  }, [])

  const put = useCallback(async (poly: Pt[] | null) => {
    setEdgeSaving(true)
    setEdgeError('')
    try {
      const r = await apiPut<{ walk_bounds: Pt[] | null }>('/world/walk-bounds',
        { walk_bounds: poly })
      setSavedEdge(r?.walk_bounds || null)
      setEdgeDraft(null)
      setEdgeClosed(false)
      setRemoveArmed(false)
      // A check of the old edge says nothing about the new one.
      setCheck(null)
      setCheckError('')
      onSaved()
    } catch (e) {
      // The draft stays: the refusal names what to fix in it.
      setEdgeError((e as Error).message)
    } finally {
      setEdgeSaving(false)
    }
  }, [onSaved])
  const saveEdge = useCallback(async () => {
    if (!edgeDraft || !edgeClosed) return
    await put(edgeDraft)
  }, [edgeClosed, edgeDraft, put])
  const removeEdge = useCallback(async () => {
    setRemoveArmed(false)
    await put(null)
  }, [put])

  const moveVertex = useCallback((i: number, x: number, z: number) => {
    setEdgeDraft((d) => (d ? d.map((p, k) => (k === i ? [r2(x), r2(z)] as Pt : p)) : d))
  }, [])
  const deleteVertex = useCallback((i: number) => {
    if (!edgeDraft) return
    if (edgeDraft.length <= EDGE_MIN_POINTS) {
      setEdgeError(t('The world edge needs at least {n} points')
        .replace('{n}', String(EDGE_MIN_POINTS)))
      return
    }
    setEdgeDraft(edgeDraft.filter((_, k) => k !== i))
  }, [edgeDraft, t])
  const insertVertex = useCallback((i: number, x: number, z: number) => {
    if (!edgeDraft) return
    if (edgeDraft.length >= EDGE_MAX_POINTS) {
      setEdgeError(t('The world edge holds at most {n} points')
        .replace('{n}', String(EDGE_MAX_POINTS)))
      return
    }
    const next = [...edgeDraft]
    next.splice(i, 0, [r2(x), r2(z)])
    setEdgeDraft(next)
  }, [edgeDraft, t])

  const runCheck = useCallback(async (x: number, z: number) => {
    const seq = ++seqRef.current
    setPicking(false)
    setChecking(true)
    setCheck(null)
    setCheckError('')
    const q: string[] = [`x=${r2(x)}`, `z=${r2(z)}`, `walk_bounds=${useBounds}`]
    const box = limitView ? viewBox() : null
    if (box) {
      q.push(`min_x=${r2(box.min_x)}`, `min_z=${r2(box.min_z)}`,
        `max_x=${r2(box.max_x)}`, `max_z=${r2(box.max_z)}`)
    }
    try {
      const r = await apiGet<EnclosureResult>('/world/enclosure?' + q.join('&'))
      if (seq === seqRef.current) setCheck(r)
    } catch (e) {
      if (seq === seqRef.current) setCheckError((e as Error).message)
    } finally {
      if (seq === seqRef.current) setChecking(false)
    }
  }, [limitView, useBounds, viewBox])

  const mapClick = useCallback((x: number, z: number, pxPerM: number) => {
    if (picking) { void runCheck(x, z); return }
    if (!edgeDraft || edgeClosed) return
    const px = r2(x)
    const pz = r2(z)
    if (edgeDraft.length >= EDGE_MIN_POINTS) {
      const tol = EDGE_CLOSE_TOL_PX / pxPerM
      if (Math.hypot(px - edgeDraft[0][0], pz - edgeDraft[0][1]) <= tol) {
        setEdgeClosed(true)
        setEdgeError('')
        return
      }
    }
    if (edgeDraft.length >= EDGE_MAX_POINTS) {
      setEdgeError(t('The world edge holds at most {n} points')
        .replace('{n}', String(EDGE_MAX_POINTS)))
      return
    }
    setEdgeDraft([...edgeDraft, [px, pz]])
  }, [edgeClosed, edgeDraft, picking, runCheck, t])

  const startPick = useCallback(() => {
    setPicking(true)
    setCheckError('')
  }, [])
  const cancelPick = useCallback(() => setPicking(false), [])
  const clearCheck = useCallback(() => {
    seqRef.current += 1
    setCheck(null)
    setCheckError('')
    setChecking(false)
  }, [])

  return {
    savedEdge, edgeDraft, edgeClosed, edgeDirty, edgeError, edgeSaving,
    removeArmed, picking, checking, check, checkError, useBounds, limitView,
    startDraw, startEdit, closeDraft, discardDraft, saveEdge,
    armRemove: setRemoveArmed, removeEdge, moveVertex, deleteVertex,
    insertVertex, reloadEdge, mapClick, startPick, cancelPick, clearCheck,
    setUseBounds, setLimitView,
  }
}

/** The world edge DRAFT on the map: a dashed open line while it is being
 *  clicked, handles once it is closed. Only interactive with the tool in hand. */
export function EdgeDraftLayer({ hb, editable }: { hb: HardBordersApi; editable: boolean }) {
  const { view, w, h } = useMapView()
  const d = hb.edgeDraft
  if (!d || !d.length) return null
  if (hb.edgeClosed && editable) {
    return (
      <PolygonHandles points={d} closed color={COL_EDGE_DRAFT}
        minPoints={EDGE_MIN_POINTS}
        onMove={hb.moveVertex} onDelete={hb.deleteVertex} onInsert={hb.insertVertex} />
    )
  }
  const first = worldToScreen(d[0][0], d[0][1], view, w, h)
  return (
    <g pointerEvents="none">
      <path d={worldPolyToPath(d, view, w, h, hb.edgeClosed)} fill="none"
        stroke={COL_EDGE_DRAFT} strokeWidth={2.5} strokeDasharray="8 4" />
      {!hb.edgeClosed ? (
        <circle cx={first.x} cy={first.y} r={EDGE_CLOSE_TOL_PX / 2}
          fill="none" stroke={COL_EDGE_DRAFT} strokeWidth={2} />
      ) : null}
    </g>
  )
}

const fmt1 = (v: number): string => v.toFixed(1)

/** "World edge: n points, w × d m bounding box, x a…b, z c…d" — the ring as
 *  numbers, with the units and the axes it is measured on. */
function edgeReadout(points: Pt[], t: (s: string) => string): string {
  const b = pointsBounds(points)
  if (!b) return ''
  return t('World edge: {n} points, {w} × {d} m bounding box, x {x0}…{x1}, z {z0}…{z1}')
    .replace('{n}', String(points.length))
    .replace('{w}', fmt1(b.max_x - b.min_x)).replace('{d}', fmt1(b.max_z - b.min_z))
    .replace('{x0}', fmt1(b.min_x)).replace('{x1}', fmt1(b.max_x))
    .replace('{z0}', fmt1(b.min_z)).replace('{z1}', fmt1(b.max_z))
}

interface HardBordersPanelProps {
  hb: HardBordersApi
  /** The map's bulk draft holds unsaved changes. */
  mapDirty: boolean
  /** Centre the map on a world point (a leak). */
  onFocus: (x: number, z: number) => void
}

/** The tray of the Borders tool: world edge, then the enclosure check. */
export function HardBordersPanel({ hb, mapDirty, onFocus }: HardBordersPanelProps) {
  const { t } = useI18n()
  const drawing = hb.edgeDraft !== null && !hb.edgeClosed
  const shown = hb.edgeDraft ?? hb.savedEdge
  const unsaved = mapDirty || hb.edgeDirty
  const c = hb.check
  const closedBy = c ? ([
    ['prop', t('props')], ['barrier', t('barriers')], ['bounds', t('world edge')],
    ['place', t('places')], ['terrain', t('terrain')],
  ] as Array<[keyof EnclosureResult['closed_by'], string]>)
    .filter(([k]) => (c.closed_by[k] || 0) > 0)
    .map(([k, label]) => label + ' ' + String(c.closed_by[k])) : []
  return (
    <>
      <div className="ga-map-tray-section">
        <div className="ga-map-tray-title">{t('World edge')}</div>
        <div className="ga-map-tray-hint">
          {shown && shown.length >= EDGE_MIN_POINTS
            ? edgeReadout(shown, t)
            : drawing
              ? t('Click the edge point by point; click the first point again (or Close) to close it. Discard drops the draft.')
              : t('No world edge — the world is open on every side.')}
        </div>
        {hb.edgeDirty ? (
          <div className="ga-map-tray-hint">{t('Unsaved world edge')}</div>
        ) : null}
        <div className="ga-map-chip-actions">
          {hb.edgeDraft === null && !hb.savedEdge ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={hb.startDraw}
              title={t('Draw the outer ring walkers cannot leave')}>
              {t('Draw edge')}
            </button>
          ) : null}
          {hb.edgeDraft === null && hb.savedEdge ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={hb.startEdit}
              title={t('Drag, insert or delete points of the world edge')}>
              {t('Edit edge')}
            </button>
          ) : null}
          {drawing ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={hb.closeDraft}
              disabled={(hb.edgeDraft?.length || 0) < EDGE_MIN_POINTS}>
              {t('Close')}
            </button>
          ) : null}
          {hb.edgeDraft !== null && hb.edgeClosed ? (
            <button type="button" className="ga-btn ga-btn-sm ga-btn-primary"
              disabled={hb.edgeSaving || !hb.edgeDirty} onClick={() => { void hb.saveEdge() }}>
              {hb.edgeSaving ? t('Saving…') : t('Save edge')}
            </button>
          ) : null}
          {hb.edgeDraft !== null ? (
            <button type="button" className="ga-btn ga-btn-sm" disabled={hb.edgeSaving}
              onClick={hb.discardDraft}>
              {t('Discard')}
            </button>
          ) : null}
          {hb.savedEdge && !drawing ? (
            hb.removeArmed ? (
              <>
                <button type="button" className="ga-btn ga-btn-sm ga-btn-danger"
                  disabled={hb.edgeSaving} onClick={() => { void hb.removeEdge() }}>
                  {t('Really remove the edge')}
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => hb.armRemove(false)}>
                  {t('Cancel')}
                </button>
              </>
            ) : (
              <button type="button" className="ga-btn ga-btn-sm"
                disabled={hb.edgeSaving} onClick={() => hb.armRemove(true)}
                title={t('Open the world on every side again')}>
                {t('Remove edge')}
              </button>
            )
          ) : null}
        </div>
        {hb.edgeError ? (
          <div className="ga-map-tray-hint ga-map-chip-warn">{hb.edgeError}</div>
        ) : null}
      </div>

      <div className="ga-map-tray-section">
        <div className="ga-map-tray-title">{t('Enclosure check')}</div>
        <label className="ga-map-toolbar-check"
          title={t('Count the world edge as a wall. Off: only props, barriers, places and terrain close the area.')}>
          <input type="checkbox" checked={hb.useBounds}
            onChange={(e) => hb.setUseBounds(e.target.checked)} />
          {t('Use world edge')}
        </label>
        <label className="ga-map-toolbar-check"
          title={t('Search only the part of the world the map shows. Off: the server picks the search box around the start point.')}>
          <input type="checkbox" checked={hb.limitView}
            onChange={(e) => hb.setLimitView(e.target.checked)} />
          {t('Limit to view')}
        </label>
        <div className="ga-map-chip-actions">
          {hb.picking ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={hb.cancelPick}>
              {t('Cancel')}
            </button>
          ) : (
            <button type="button" className="ga-btn ga-btn-sm ga-btn-primary"
              disabled={unsaved || hb.checking}
              title={unsaved ? t('Save first — the check reads the saved world') : t('Click a start point on the map; the check fills the walkable ground from there')}
              onClick={hb.startPick}>
              {hb.checking ? t('Checking…') : t('Check enclosure')}
            </button>
          )}
          {c || hb.checkError ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={hb.clearCheck}>
              {t('Clear result')}
            </button>
          ) : null}
        </div>
        {unsaved && !hb.picking ? (
          <div className="ga-map-tray-hint">{t('Save first — the check reads the saved world')}</div>
        ) : null}
        {hb.picking ? (
          <div className="ga-map-tray-hint">{t('Click the start point on the map. Escape cancels.')}</div>
        ) : null}
        {hb.checkError ? (
          <div className="ga-map-tray-hint ga-map-chip-warn">{hb.checkError}</div>
        ) : null}
        {c ? (
          c.sealed ? (
            <div className="ga-map-tray-hint">
              {t('Sealed — {a} m² reachable from ({x}, {z})')
                .replace('{a}', String(Math.round(c.area_m2)))
                .replace('{x}', fmt1(c.start[0])).replace('{z}', fmt1(c.start[1]))}
              {closedBy.length
                ? '; ' + t('closed by (wall cells of {c} m): {list}')
                  .replace('{c}', String(c.cell_m)).replace('{list}', closedBy.join(', '))
                : ''}
            </div>
          ) : (
            <div className="ga-map-tray-hint ga-map-chip-warn">
              <div>
                {c.leaks.length
                  ? t('Not sealed — {k} leak(s)').replace('{k}', String(c.leaks.length))
                  : t('Not sealed — the walkable ground reaches the edge of the search box without a narrow gap')}
              </div>
              {c.leaks.map((l, i) => (
                <div key={i}>
                  <button type="button" className="ga-btn ga-btn-sm"
                    title={t('Centre the map on this leak')}
                    onClick={() => onFocus(l.x, l.z)}>
                    {t('{w} m wide at x {x}, z {z}')
                      .replace('{w}', l.width_m.toFixed(2))
                      .replace('{x}', fmt1(l.x)).replace('{z}', fmt1(l.z))}
                  </button>
                </div>
              ))}
              {/* `more_leaks` with leaks listed: the ground is still open after
                  closing these — the server stopped listing, it did not find
                  the end. Without leaks the line above already says it all. */}
              {c.more_leaks && c.leaks.length > 0
                ? <div>{t('still open after these {n} leaks — more remain').replace('{n}', String(c.leaks.length))}</div>
                : null}
              {c.truncated ? <div>{t('stopped at the time limit — limit to view')}</div> : null}
              <div>
                {t('Search box x {x0}…{x1}, z {z0}…{z1}; {a} m² reachable from ({x}, {z})')
                  .replace('{x0}', fmt1(c.box.min_x)).replace('{x1}', fmt1(c.box.max_x))
                  .replace('{z0}', fmt1(c.box.min_z)).replace('{z1}', fmt1(c.box.max_z))
                  .replace('{a}', String(Math.round(c.area_m2)))
                  .replace('{x}', fmt1(c.start[0])).replace('{z}', fmt1(c.start[1]))}
              </div>
            </div>
          )
        ) : null}
      </div>
    </>
  )
}
