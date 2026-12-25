import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPatch, apiPost, apiPut } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { CLOSE_TOL_PX, fmtM } from '../world/planGeometry'
import {
  BOUNDARY_SEED_M, boundaryComplaint, putLocationBoundary, seedSquare,
} from '../world/boundaryApi'
import { renderTopDownSnapshot } from '../world/topDownSnapshot'
import type { Map3D, ScenePayload, SceneProblem } from '../world/worldTypes'
import { SmallMotionForm } from '../props/SmallMotionForm'
import { MapCanvas } from './MapCanvas'
import {
  FIT_FALLBACK_PX_PER_M, PROP_YAW_STEP_DEG, areaInRect, decorateStroke,
  fitBounds, isStrokeStyle, localToWorld, pointInPolygon, snapToGrid,
  strokeToPolygon, visibleWorldRect,
  type MapBounds, type StrokeDeco, type StrokeStyle, type View,
} from './mapMath'
import {
  NO_ANCHOR_WIDTH_M, PlacementLayer, anchorWidthM, boundaryLocal, isPlaced,
  pictureFrameLocal, type GhostSpec, type LocationView,
} from './PlacementLayer'
import { LocationViewSwitch } from './LocationViewSwitch'
import { MapLayoutBackup } from './MapLayoutBackup'
import { surfaceColorMap } from './roomShapes'
import { TerrainLayer, scatterColor, typeColor } from './TerrainLayer'
import { HeightLayer } from './HeightLayer'
import {
  FALLOFF_DEFAULT_M, HEIGHT_DEFAULT_M, HeightAreaChip, HeightAreaList,
  MAX_COORD, MAX_DRAFT_POINTS, MAX_POINTS, MAX_STROKE_POINTS, MAX_Z_ORDER,
  MIN_POINTS, MIN_STROKE_POINTS, MapDisplayPanel, STROKE_AMPLITUDE_DEFAULT_M,
  STROKE_SPACING_DEFAULT_M, STROKE_WIDTH_DEFAULT_M, STROKE_WIDTH_MIN_M, TerrainAreaChip,
  TerrainAreaList, TerrainLayerHint, TerrainToolbar, primaryOf,
  type HeightTool, type MapPrimary, type MapSub, type PaintShape,
  type TerrainMode,
} from './TerrainTools'
import { propBoxFootprints } from '@anima/scene-render'
import { loadPropAssets, type PropRef } from '../../lib/refs'
import { WorldPropLayer } from './WorldPropLayer'
import { BuildingDialog, type BuildingOptions } from './BuildingDialog'
import { usePropSprites } from './usePropSprites'
import { propSpriteTargetH, worldPropModelUrl } from './propSpriteMath'
import type { PropSpriteBudget } from './TerrainLayer'
import { PropsPalette } from '../world/PropsPalette'
import type { PropFull } from '../props/propTypes'
import { ZoomButton } from '../../components/ZoomButton'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { markOf, markWord, useVariantMarks, type VariantMarks } from '../../lib/variantMarks'
import {
  isBarrierKind, isOverlay, readAlong, readAreaLabel, readNpcSlots, readRelief, readScatter,
  readWater, readWaterProfile, stripScatterEnrichment, withHeightShape,
} from './mapTypes'
import {
  applyPending, dropConflicts, emptyBuffer, hasConflicts, keepRejected,
  pendingCount, queueDelete, queueUpsert, toBulkBody, type PendingMap,
} from './pendingBuffer'
import { setUnsavedGuard } from '../../lib/unsavedGuard'
import { BlockerLayer } from './BlockerLayer'
import { EdgeDraftLayer, HardBordersPanel, useHardBorders } from './HardBorders'
import { RailwayLayer, RailwayPanel, useRailways } from './Railways'
import { FlightLayer, FlightPanel, useFlights } from './Flights'
import {
  DEFAULT_MAX_SLOPE_DEG, DEFAULT_MAX_STEP_M, reliefWarnAmpM,
} from './heightMath'
import type { NpcSlot } from '../world/worldTypes'
import type {
  BulkSaveResp,
  EditorLocation, HeightArea, HeightAreasResp,
  HeightShapeMeta, TerrainAlongEntry, TerrainArea, TerrainMeta, TerrainRelief, TerrainWater,
  TerrainPayload, TerrainScatterEntry, TerrainStroke, TerrainType,
  TerrainTypesResp, WorldProp, WorldPropBox, WorldPropsResp, WorldmapPayload,
} from './mapTypes'

/**
 * Map tab — the editor of the free metre world.
 *
 * The grid is gone (Seamless World, E1/E2): a location is a drawn POLYGON
 * standing on a continuous plane at (`pos_x`, `pos_z`), turned by `yaw_deg`.
 * Placing means naming a point in METRES, not choosing a cell, so nothing here
 * counts columns and nothing drops onto a tile.
 *
 * Two reads, both one-shot (an editor that polls fights the hand that edits):
 *   - `GET /world/locations` — the full dicts. The tray lives off them: an
 *     unplaced location still carries its scale anchor in `map3d`, which the
 *     worldmap payload would report as `null`.
 *   - `GET /play/worldmap?all=1` — for `world_bounds` alone, to frame the
 *     first view. The reload button refetches both.
 *
 * Writing a placement goes through one route only: `PATCH .../position`
 * (place, move, turn, and — with null coordinates — unplace). Re-placing
 * shifts the occupants server-side, so the editor moves a location without
 * thinking about who stands inside it.
 *
 * Placing is click-arm-click, never HTML5 drag&drop: a tray entry arms a
 * ghost footprint that follows the cursor, the next click on the map commits
 * it, Escape cancels. The gesture works at any zoom and needs no drop target.
 *
 * SINCE CONTRACT v6 ("Gebiete") A LOCATION IS A DRAWN POLYGON. `map3d.boundary`
 * holds its outline in LOCAL metres around the pin; the editor draws it through
 * the § A1.1 transform and edits it with the SAME `PolygonHandles` gesture the
 * painted ground and the world relief use — the conversion world ↔ local sits
 * in `PlacementLayer` and nowhere else. Every newly placed location is seeded
 * with a centred square, and an old one gets the same square from "Draw
 * boundary"; from there the vertices are dragged. The write is a second route,
 * `PUT /world/locations/{id}` with the whole `map3d` (the field is replaced,
 * not merged) — WITHOUT `plan_width_m`, which is not an input at all any more:
 * the server derives it from the outline's bounding box (v6 Nr. 2) and ignores
 * whatever a client submits.
 *
 * SINCE 2026-08-19 A LOCATION WITHOUT A BOUNDARY HAS NO AREA — the server
 * synthesizes no square for it any longer, so it is a bare pin here, in the
 * payloads and in both renderers. An old world is repaired in one explicit
 * gesture: "Seed missing boundaries (N)" in the toolbar
 * (`POST /world/locations/seed-boundaries`) writes each of them the centred
 * square of its legacy width as a REAL outline. The button only exists while
 * N > 0, and nothing seeds itself behind the author's back.
 *
 * The ground is edited on the same canvas, in three exclusive MODES: `select`
 * is everything above, `paint` collects vertices into a new terrain area and
 * `edit-area` works on the polygon of one existing area. A click on the map
 * means something different in each — which is precisely why the mode is a
 * visible switch and not something guessed from what happens to sit under the
 * cursor. Switching modes drops whatever the previous one had armed (ghost,
 * draft, selection), so no mode can act on the other's leftovers.
 *
 * Terrain reads from two endpoints and writes to one:
 *   - `GET /world/terrain-types` — the effective catalog, fetched ONCE. It is
 *     the single source of every colour and every palette entry here; the
 *     `types` block of `/play/terrain` carries the same catalog and stays
 *     unused, because two copies of one truth drift.
 *   - `GET /play/terrain` — `areas` (bottom-to-top) plus `default_kind`. Its
 *     `sig` is carried along and logged into the state, never polled: it is
 *     the signal a WATCHING client uses, and the hand that paints already
 *     knows when it changed something.
 *   - `PUT /world/terrain-areas/bulk` — ONE write for the whole edit, when the
 *     author presses Save (see THE DRAFT below). An area also declares what
 *     GROWS on it (`meta.scatter`, finding B17); the "Scatter preview" switch
 *     draws those points as dots through the ONE shared sampler the 3D client
 *     plants them with.
 *
 * THE DRAFT AND THE ONE SAVE (plan-map-save-batch.md). Painting, dragging a
 * vertex, moving a prop and deleting a shape all change LOCAL state only and
 * are remembered in three change buffers (`pendingBuffer`: terrain areas,
 * height areas, world props). "Save (n)" writes them through the three bulk
 * routes, one request each; "Discard" throws the draft away and reloads. Every
 * single one of those edits used to be its own PUT, and every PUT settled
 * water, re-rastered the world relief, moved a signature and made every client
 * refetch — a map drawn in twenty strokes paid for twenty bakes to reach one
 * result. Nothing about the PREVIEW changed for it: this canvas has always
 * rendered from local state.
 *
 * A newly drawn object gets a client-side temp id (`tmp_…`) so selection, hit
 * test and the layers can treat it like any other; the SERVER mints the real
 * id when the batch is saved and the answer names both. Each buffered change
 * carries the `updated_at` its object was loaded with, so a batch refuses
 * exactly the objects somebody else saved in the meantime ("changed on the
 * server") and lands the rest — those stay in the buffer, marked, and an
 * explicit Reload is what takes the server's version.
 *
 * WHAT IS NOT BUFFERED, deliberately: the terrain-TYPE catalog (a catalog, not
 * the map), the map-LLM apply (it brings its own snapshot/restore) and
 * everything about LOCATIONS — those are their own routes with their own
 * server consequences.
 *
 * BUILDING ROOFS is a session switch, not a setting: with it on, every placed
 * location in the visible rectangle gets its building model rendered from
 * straight above into its footprint square, so a placement can be aligned
 * against the real building instead of against a bare outline. The pictures are
 * expensive (one scene request plus one WebGL context each), which decides
 * everything about how they are fetched:
 *   - only the VISIBLE placed locations, and only from `ROOF_MIN_PX_PER_M` on
 *     — below that the whole building would be drawn into a few pixels;
 *   - STRICTLY one at a time, chained through `roofChainRef`: `topDownSnapshot`
 *     creates and releases a GL context per run, and browsers cap live ones;
 *   - cached per session under `id|layout_sig`, so panning back and forth
 *     costs nothing.
 * REFRESH IS MANUAL, deliberately (v1 decision), with ONE exception: writing a
 * location's BOUNDARY drops that location's picture right away (`dropRoof`).
 * The outline is the picture's own frame, so a kept picture would be stretched
 * over a square it was never rendered for — and the key alone does not catch
 * it, because `layout_sig` is only refetched by a full `reload()`. Otherwise
 * the cache is dropped when the toggle is switched off and on again (or the
 * tab is left). A model that is re-generated in the World tab does NOT
 * invalidate anything here —
 * `layout_sig` covers the room layouts and the location's `map3d` (E5 B11),
 * not the model files behind them, and the `anima-model3d-changed` event is
 * fired in a tab that is not mounted next to this one. Toggle off/on is the
 * cheap, explicit refresh.
 *
 * THE ROOMS are the other half of the same switch (`LocationViewSwitch`) and
 * cost nothing at all: they are the floor plan's own ground-floor hulls, drawn
 * as flat semi-transparent colour over the painted ground through the very
 * geometry the plan uses (`roomShapes` = `planGeometry.absOutline` plus the
 * § A1.1 pin transform). They exist for the alignment case no picture serves:
 * A LAKE HAS NO ROOF. Its water and shore rooms are what has to line up with
 * the painted water, so the rooms are drawn see-through and a room floor takes
 * the colour the TERRAIN CATALOG gives its material — same material, same
 * colour, so a misplaced shore reads as two colours and not as two shades.
 * Nothing is fetched for it: the room layouts are already in
 * `GET /world/locations`, which returns the full records.
 *
 * THE WORLD RELIEF is the fourth mode (`heights`, § A16) and reads its own
 * endpoint: `GET /world/height-areas`, written back through
 * `PUT /world/height-areas/bulk` with the rest of the draft.
 * A height area is a polygon with a height and a ramp width — no kind, no
 * layer — so it is a second data set next to the painted ground, not a flag on
 * it, and it is drawn in its own layer, only in its own mode. Inside the mode
 * the two gestures are again a visible switch (`heightTool`): picking an
 * existing shape and drawing a new one must not be guessed from what happens
 * to sit under the cursor. Drawing itself reuses the very draft machinery the
 * paint mode uses — one ring gesture on this canvas, not two.
 *
 * `max_slope_deg` AND `max_step_height_m` from the worldmap payload are what
 * make the steepness warning possible: the server refuses a report that climbs
 * more than either allows (§ A15 Nr. 8), so a ramp too narrow for its height
 * would seal the plateau it was drawn to make reachable. Both limits, not the
 * slope alone — at the defaults the step is the harsher of the two, and
 * warning on the slope alone called ramps walkable that a walker gets snapped
 * back on (review 2026-08-13). The editor says so, with the width that would
 * fix it, and refuses nothing — a cliff is a legitimate thing to build.
 *
 * The relief and the LOCATIONS meet in the BAKE, not in this editor: a
 * location that draws a built floor stamps its own plateau into the height
 * field automatically (plan "Ein Boden" § 2 G5), and a natural one leaves the
 * relief alone. There is no flag to tick any more — the classification is the
 * server's, so the chip states the rule and never recomputes it.
 *
 * Paint has TWO gestures and one result. `area` clicks an outline; `line`
 * clicks a centre line that `strokeToPolygon` widens into the very same kind
 * of polygon. The line survives the write only as a RECIPE in `meta.stroke`
 * (points + width) — the polygon stays the truth for the server, for point
 * queries and for every renderer. That is why every stroke edit regenerates
 * the polygon and PUTs both together: a recipe that no longer produces the
 * stored shape is worse than no recipe at all. `Convert to area` is the exit —
 * it drops the recipe, keeps the polygon, and does not come back.
 */

/** What the id of a locally drawn object starts with — see the module
 *  docstring. The server's ids begin `ta_`/`ha_`/`wp_`, so nothing can be
 *  mistaken for the other, and a temp id never reaches a route: the bulk body
 *  sends it as `temp_id` and the answer hands back the real one. */
const TEMP_PREFIX = 'tmp_'

/** Painted areas bottom-to-top, the order the server lists them in: `z_order`
 *  first, paint order within one layer. `sort` is stable, so a list that came
 *  from the server keeps its second criterion for free — and re-sorting after
 *  every local edit is what makes "bring forward" work in the draft, where no
 *  refetch re-orders anything. */
function byZ(areas: TerrainArea[]): TerrainArea[] {
  return [...areas].sort((a, b) => (a.z_order || 0) - (b.z_order || 0))
}

/** `{temp id: the id the server minted}` out of one bulk answer — everything
 *  that was drawn locally and now exists. The selection is the one thing that
 *  has to follow it by hand: the lists themselves are replaced by the reload
 *  a moment later, but a selection still naming `tmp_3` would silently point
 *  at nothing. */
function mintedIds<T extends { id: string }>(
  resp?: BulkSaveResp<T> | null): Map<string, string> {
  const out = new Map<string, string>()
  for (const entry of resp?.saved || []) {
    const obj = entry.area || entry.world_prop
    if (entry.temp_id && obj?.id) out.set(entry.temp_id, obj.id)
  }
  return out
}

/** Yaw controls: the fine step and the quarter turn. */
const YAW_FINE = 15
const YAW_QUARTER = 90

/** Snap step of the placement grid when the toggle is on (§ E2 brief). */
const SNAP_M = 10

/* ── The world-prop placement grid (§ A9a) ─────────────────────────────────
 *
 * The location grid above is ONE fixed step, because a location is a plot and
 * plots sit on a coarse raster. A prop is furniture: a row of fence posts
 * wants 1 m, a paved square 0.5 m, a line of trees 5 m. So this one is a
 * SETTING — presets plus a free number — and it is remembered per browser,
 * because the step belongs to the way somebody builds, not to the world.
 *
 * Anchored at the world origin, never at the view: two props snapped to the
 * same step are on the same lines wherever they stand.
 */
const PROP_GRID_KEY = 'ga.map.propGrid'
/** The quick picks of the dropdown, in metres. */
const PROP_GRID_PRESETS_M = [0.5, 1, 2, 5]
/** …and the range the free number field accepts. Under 10 cm the raster is
 *  finer than the stored precision; over 50 m it is coarser than most of what
 *  gets placed by hand. */
const PROP_GRID_MIN_M = 0.1
const PROP_GRID_MAX_M = 50
const PROP_GRID_DEFAULT_M = 1

/** Grid setting: whether it bites, and how wide it is. The step SURVIVES
 *  switching the grid off — turning it back on must return the raster the
 *  user set, not the default. */
interface PropGridPref { on: boolean; stepM: number }

const PROP_GRID_DEFAULT: PropGridPref = { on: true, stepM: PROP_GRID_DEFAULT_M }

/** Clamp + round one step to something the grid can actually use. */
const cleanGridStep = (v: number): number => (
  Number.isFinite(v)
    ? Math.round(Math.min(PROP_GRID_MAX_M, Math.max(PROP_GRID_MIN_M, v)) * 100) / 100
    : PROP_GRID_DEFAULT_M
)

/** Read the remembered setting. Storage can throw (private mode, a browser
 *  with site data switched off) and can hold anything at all, so every path
 *  ends at the default rather than at a broken editor. */
function loadPropGrid(): PropGridPref {
  try {
    const raw = window.localStorage.getItem(PROP_GRID_KEY)
    if (!raw) return PROP_GRID_DEFAULT
    const p = JSON.parse(raw) as Partial<PropGridPref>
    return {
      on: p.on !== false,
      stepM: cleanGridStep(Number(p.stepM)),
    }
  } catch { return PROP_GRID_DEFAULT }
}

/** The props on the map that a variant has changed or added: the map names a prop only under the pointer. Nothing in an ordinary world. */
function OwnWorldProps({ worldProps, marks, selectedId, onSelect }: {
  worldProps: readonly WorldProp[]; marks: VariantMarks | null; selectedId: string; onSelect: (wp: WorldProp) => void
}) {
  const { t } = useI18n()
  const own = worldProps.filter((wp) => markOf(marks, 'world_prop', wp.id))
  if (!own.length) return null
  return (
    <>
      <div className="ga-map-tray-title">{t('Own props on the map')}</div>
      <div className="ga-map-tray-items ga-map-tray-areas">
        {own.map((wp) => (
          <button key={wp.id} type="button" className={'ga-map-tray-item' + (wp.id === selectedId ? ' selected' : '')}
            onClick={() => onSelect(wp)} title={t('Select this prop and show it on the map')}>
            <span className="ga-map-tray-name">{wp.name || wp.prop_id}</span>
            <VariantMark mark={markOf(marks, 'world_prop', wp.id)} />
          </button>
        ))}
      </div>
    </>
  )
}

function savePropGrid(pref: PropGridPref): void {
  try {
    window.localStorage.setItem(PROP_GRID_KEY, JSON.stringify(pref))
  } catch { /* a browser that refuses storage still gets to place props */ }
}

/**
 * The grid picker of the props toolbar: a dropdown of the four common steps
 * plus Off, and a free metre field next to it for everything else.
 *
 * Both say the same number — picking 2 m fills the field, typing 0.75 puts the
 * dropdown on "Custom" — so there is one setting on screen, not two that can
 * disagree. Typing a step also switches the grid ON: a number nobody can see
 * the effect of would be a dead knob.
 */
function PropGridPicker({ grid, onGrid }: {
  grid: PropGridPref; onGrid: (g: PropGridPref) => void
}) {
  const { t } = useI18n()
  const [draft, setDraft] = useState(String(grid.stepM))
  useEffect(() => { setDraft(String(grid.stepM)) }, [grid.stepM])
  const typed = parseFloat(draft)
  const bad = Number.isFinite(typed)
    && (typed < PROP_GRID_MIN_M || typed > PROP_GRID_MAX_M)
  const commit = () => {
    const v = parseFloat(draft)
    if (!Number.isFinite(v)) { setDraft(String(grid.stepM)); return }
    const step = cleanGridStep(v)
    // A blur that changed NOTHING must not switch the grid back on: tabbing
    // through a field is not a decision about it.
    if (step === grid.stepM) { setDraft(String(step)); return }
    onGrid({ on: true, stepM: step })
  }
  const sel = !grid.on
    ? 'off'
    : PROP_GRID_PRESETS_M.includes(grid.stepM) ? String(grid.stepM) : 'custom'
  return (
    <label className="ga-terrain-width"
      title={t('Placing and dragging a prop snaps it onto this raster (anchored at the world origin) and its rotation onto {n}° steps. Hold Shift while dragging to place it free-hand.')
        .replace('{n}', String(PROP_YAW_STEP_DEG))}>
      {t('Grid')}
      <select className="ga-input" value={sel}
        onChange={(e) => {
          const v = e.target.value
          if (v === 'off') onGrid({ on: false, stepM: grid.stepM })
          else if (v !== 'custom') onGrid({ on: true, stepM: parseFloat(v) })
        }}>
        <option value="off">{t('Off')}</option>
        {PROP_GRID_PRESETS_M.map((m) => (
          <option key={m} value={String(m)}>{m} m</option>
        ))}
        {/* Only offered once it IS the state — "Custom" is what typing a
            number produces, never a thing to choose and then wonder about. */}
        {sel === 'custom' ? (
          <option value="custom">{t('Custom')}</option>
        ) : null}
      </select>
      <input
        className={'ga-input' + (bad ? ' ga-tt-invalid' : '')}
        type="number" step={0.1}
        min={PROP_GRID_MIN_M} max={PROP_GRID_MAX_M}
        value={draft}
        aria-invalid={bad}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return
          e.stopPropagation()
          e.currentTarget.blur()
        }}
      />
      m
      {bad ? (
        <span className="ga-height-clamp">
          {typed > PROP_GRID_MAX_M
            ? t('max {n} m').replace('{n}', String(PROP_GRID_MAX_M))
            : t('min {n} m').replace('{n}', String(PROP_GRID_MIN_M))}
        </span>
      ) : null}
    </label>
  )
}

/* ── The relief contours as a VIEW ─────────────────────────────────────────
 *
 * The authored relief used to be visible only inside its own tool. But where
 * the ground rises is a question every other gesture has too — a path painted
 * across a slope, a bench placed on a hillside — so the outlines stay on the
 * canvas in every mode, subdued and inert (see `HeightLayer`).
 *
 * A view, therefore remembered per browser like the prop grid: somebody who
 * switched the contours off did so about the way they work, not about one
 * session. Default ON — the layer was invisible until now, and a switch nobody
 * finds is only worth adding if it starts by showing what it controls.
 */
const CONTOURS_KEY = 'ga.map.contours'

/** Read the remembered switch. Storage can throw (private mode, a browser with
 *  site data switched off) and can hold anything at all, so every path ends at
 *  the default rather than at a broken map. */
/** The source picture of the variant a world prop REALLY shows — the image
 *  its mesh was made from, so the chip says which object (and which version
 *  of it) is being turned without opening the props tab. The variant is the
 *  server's: a pinned `variant` wraps like `wrapVariant`, an unpinned one is
 *  `variant_auto`, and the URL takes the STORE index behind that position
 *  (`variant_indices`), which is what `/assets/props/{id}/source?variant=`
 *  reads. No picture (uploaded without one, or a 404) = nothing is drawn. */
function WorldPropSourceImage({ wp }: { wp: WorldProp }) {
  const count = wp.variant_count || 0
  const pos = wp.variant == null ? (wp.variant_auto || 0)
    : wrapVariant(wp.variant, count || 1)
  const store = wp.variant_indices?.[pos]
  const src = `/assets/props/${encodeURIComponent(wp.prop_id)}/source`
    + (store != null ? `?variant=${store}` : '')
  // Keyed by URL, not a plain flag: a failed picture of one prop must not
  // hide the picture of the next prop selected.
  const [failed, setFailed] = useState('')
  if (failed === src) return null
  return (
    <div className="ga-map-chip-row ga-map-chip-image">
      <img src={src} alt="" onError={() => setFailed(src)} />
      <ZoomButton item={{ src, alt: wp.name || wp.prop_id }} />
    </div>
  )
}

function loadContours(): boolean {
  try {
    const raw = window.localStorage.getItem(CONTOURS_KEY)
    return raw === null ? true : raw !== '0'
  } catch { return true }
}

function saveContours(on: boolean): void {
  try { window.localStorage.setItem(CONTOURS_KEY, on ? '1' : '0') }
  catch { /* a browser that refuses storage still gets its contours */ }
}

/** The two findings the server reports about a DRAWN boundary (contract v6
 *  Nr. 1 + Nr. 9). Everything else in `problems[]` belongs to the floor plan
 *  and is shown where floor plans are edited, not here. */
const BOUNDARY_PROBLEM_KINDS = new Set([
  'boundary_self_intersection', 'room_outside_boundary',
])

/** Zoom floor for the roof views: under one pixel per metre even a big house
 *  is a smudge, and each picture costs a request plus a GL context. */
const ROOF_MIN_PX_PER_M = 1
/** Zoom floor for the ROOMS view. Not a budget gate like the roofs' — room
 *  hulls are vector and cost nothing — but at world zoom a whole location is
 *  a few pixels, so its rooms are dots that clutter exactly the painted
 *  ground somebody is aligning them against. Under it a footprint carries
 *  nothing but its outline. */
const ROOMS_MIN_PX_PER_M = 0.25
/** Panning must not start a render per animation frame. */
const ROOF_DEBOUNCE_MS = 300

const normYaw = (deg: number): number => ((deg % 360) + 360) % 360

/** The metre grid the server stores terrain vertices on (2 decimals). */
const r2 = (v: number): number => Math.round(v * 100) / 100

/** Mirror of the server's coordinate range — a point outside it is refused
 *  here so the user hears why instead of losing a click to a 400. */
const inRange = (x: number, z: number): boolean =>
  Math.abs(x) <= MAX_COORD && Math.abs(z) <= MAX_COORD

/**
 * How far apart the two clicks of a DOUBLE-click may land, in pixels.
 *
 * The canvas has no double-click of its own: both presses arrive as ordinary
 * background clicks and each drops a point, so by the time `dblclick` fires the
 * line already carries one point too many. The browser only fires `dblclick`
 * when the two presses are within its own (small) distance, so a trailing point
 * this close to its predecessor IS the second press and is dropped again —
 * anything further apart was a deliberate click and stays.
 */
const DBLCLICK_MERGE_PX = 8

/** Shoelace area in m² — the ground a generated ring encloses, counting an
 *  overlap as many times as it is walked. It is a size check, not a parity
 *  check: see `strokePolygon` for what that does and does not buy. */
const polygonArea = (poly: Array<[number, number]>): number => {
  let s = 0
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    s += (poly[j][0] + poly[i][0]) * (poly[j][1] - poly[i][1])
  }
  return Math.abs(s) / 2
}

/** A stored number of the recipe, or the default the editor draws with. A
 *  recipe written before the styles existed carries none of them. */
const recipeNum = (v: unknown, fallback: number): number => (
  typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : fallback)

/**
 * `meta.stroke` as the editor may act on it — or null.
 *
 * `meta` is free-form JSON the server passes through verbatim, so the
 * declaration in `mapTypes` is a description of what WE write, never a promise
 * about what is stored. Every field is therefore checked before a single
 * handle is hung on it: a foreign or half-written `stroke` makes the area an
 * ordinary one, which is always editable, instead of crashing the tab.
 *
 * The decoration is FILLED IN here — a recipe without a style is the straight
 * line it was drawn as, and its two numbers are the defaults the toolbar
 * offers. `storedStroke` strips them again on the way back, so absence keeps
 * meaning "straight" in the DB while the editor works with a whole recipe.
 */
function readStroke(area: TerrainArea | null): TerrainStroke | null {
  const raw: unknown = area?.meta?.stroke
  if (!raw || typeof raw !== 'object') return null
  const { points, width_m: width, style, spacing_m: spacing,
    amplitude_m: amplitude } = raw as Record<string, unknown>
  if (typeof width !== 'number' || !Number.isFinite(width) || width <= 0) return null
  if (!Array.isArray(points) || points.length < MIN_STROKE_POINTS) return null
  const pts: Array<[number, number]> = []
  for (const p of points as unknown[]) {
    if (!Array.isArray(p) || p.length < 2) return null
    const [x, z] = p as unknown[]
    if (typeof x !== 'number' || !Number.isFinite(x)) return null
    if (typeof z !== 'number' || !Number.isFinite(z)) return null
    pts.push([x, z])
  }
  const along = readAlong(raw)
  return {
    points: pts,
    width_m: width,
    style: isStrokeStyle(style) ? style : 'straight',
    spacing_m: recipeNum(spacing, STROKE_SPACING_DEFAULT_M),
    amplitude_m: recipeNum(amplitude, STROKE_AMPLITUDE_DEFAULT_M),
    // The rows along the line travel with the recipe (§ A9 addendum
    // 2026-09-09) — a width change or a dragged point must not lose them.
    ...(along.length ? { along } : {}),
  }
}

/** What an ordinary painted area is decorated with: nothing. The two numbers
 *  ride along because the layer's props take a whole setting, and a straight
 *  line ignores them. */
const STRAIGHT_DECO: StrokeDeco = {
  style: 'straight',
  spacingM: STROKE_SPACING_DEFAULT_M,
  amplitudeM: STROKE_AMPLITUDE_DEFAULT_M,
}

/** The decoration of a recipe, in the shape the math and the layer take it. */
const strokeDeco = (s: TerrainStroke): StrokeDeco => ({
  style: s.style || 'straight',
  spacingM: recipeNum(s.spacing_m, STROKE_SPACING_DEFAULT_M),
  amplitudeM: recipeNum(s.amplitude_m, STROKE_AMPLITUDE_DEFAULT_M),
})

/** The recipe as it is STORED: the decoration only when there IS one. A
 *  straight line says so by absence — which is also the state of every stroke
 *  drawn before the styles existed, so the two are the same thing and not two
 *  spellings of it. */
function storedStroke(s: TerrainStroke): TerrainStroke {
  const bare: TerrainStroke = { points: s.points, width_m: s.width_m }
  if (s.along?.length) bare.along = s.along
  if (!s.style || s.style === 'straight') return bare
  const deco = strokeDeco(s)
  return {
    ...bare, style: deco.style,
    spacing_m: deco.spacingM, amplitude_m: deco.amplitudeM,
  }
}

/** The centre line as the RIBBON reads it: the clicked points with the
 *  recipe's deflections woven in (`mapMath.decorateStroke`). Every generation
 *  of a stroke outline — save, drag, width change, preview — goes through
 *  here, so no two of them can disagree about the shape. */
const strokeLine = (s: TerrainStroke): Array<[number, number]> => {
  const d = strokeDeco(s)
  return decorateStroke(s.points, d.style, d.spacingM, d.amplitudeM).points
}

/** A world coordinate for the chip. `fmtM` decides its precision by
 *  magnitude, which a negative metre would defeat (−50 would print with two
 *  decimals, +50 with none) — the sign is therefore split off first. */
const fmtPos = (v: number): string => (v < 0 ? '-' : '') + fmtM(Math.abs(v))

/** A stored variant index as the position that is really rendered. The server
 *  wraps MODULO the published count and never clamps
 *  (`world_props.resolved_variant`), so a picker showing the raw number would
 *  claim a mesh the world does not draw once a variant is switched off. */
const wrapVariant = (variant: number, count: number): number => (
  count > 0 ? ((Math.trunc(variant) % count) + count) % count : 0)

/** How ONE variant of a placement is NAMED — by its STORE index + 1, exactly
 *  like the variant chips on the prop page, so the two screens never disagree
 *  about which mesh is meant. A placement stores a POSITION in the published
 *  list (§ B2 addendum) and the server ships the store index behind each
 *  position; a draft placement that has not seen the server yet falls back to
 *  the position, which is the same number until a variant is switched off. */
const variantLabel = (wp: WorldProp, pos: number,
                      t: (en: string) => string): string => {
  const store = wp.variant_indices?.[pos]
  return t('Variant {n}').replace(
    '{n}', String((typeof store === 'number' ? store : pos) + 1))
}

export function MapTab() {
  const { t } = useI18n()
  const { toast } = useToast()
  const marks = useVariantMarks()
  /** The marks of one kind as words by id, for the layers, which translate nothing. */
  const markWords = useMemo(() => {
    const words = (kind: string) => Object.fromEntries(Object.entries(marks?.marks?.[kind] ?? {}).map(([id, mark]) => [id, markWord(mark, t)]))
    return { place: words('place'), worldProp: words('world_prop') }
  }, [marks, t])

  const [locations, setLocations] = useState<EditorLocation[] | null>(null)
  const [bounds, setBounds] = useState<MapBounds | null>(null)
  /** The game clock of the last worldmap load — the epoch the reshuffling
   *  scatter rows are previewed in (`TerrainLayer.gameSeconds`). A snapshot
   *  by ruling: no timer, a reload fetches the next epoch. */
  const [gameSeconds, setGameSeconds] = useState(NaN)
  const [view, setView] = useState<View>({ cx: 0, cz: 0, pxPerM: FIT_FALLBACK_PX_PER_M })
  const [selId, setSelId] = useState('')
  const [snapOn, setSnapOn] = useState(true)
  const [ghost, setGhost] = useState<GhostSpec | null>(null)
  const [ghostPt, setGhostPt] = useState<{ x: number; z: number } | null>(null)
  const [yawDraft, setYawDraft] = useState('')

  // Terrain: the mode of the canvas, the catalog, the painted areas, the
  // running draft and the selected area.
  const [mode, setMode] = useState<TerrainMode>('select')
  const [terrainTypes, setTerrainTypes] = useState<TerrainType[]>([])
  // Did the catalog FAIL to load? Without this an empty `typeMap` is
  // indistinguishable from "you have not picked a type yet", and every write
  // gets refused with a hint the user cannot act on — the fix is Reload, not
  // a different click.
  const [typesError, setTypesError] = useState(false)
  // The long layer explanation, open or not. Here rather than in the hint
  // block itself, which only exists while painting — help that closed itself
  // whenever the user looked at a location would have to be reopened after
  // every trip to the other modes.
  const [helpOpen, setHelpOpen] = useState(false)
  const [terrain, setTerrain] = useState<TerrainPayload | null>(null)
  const [paintKind, setPaintKind] = useState('')
  // The paint gesture and the width the next LINE gets. Both live here, not in
  // the toolbar: the toolbar is unmounted whenever the mode is not `paint`, and
  // a width that resets itself every time the user looks at a location would be
  // a setting in name only.
  const [paintShape, setPaintShape] = useState<PaintShape>('area')
  const [strokeWidthM, setStrokeWidthM] = useState(STROKE_WIDTH_DEFAULT_M)
  // …and HOW it runs: straight as clicked, or bent into spikes or a wave.
  // Same reason these live here as the width does — a style that reset itself
  // whenever the user looked at a location would be a setting in name only.
  const [strokeStyle, setStrokeStyle] = useState<StrokeStyle>('straight')
  const [strokeSpacingM, setStrokeSpacingM] = useState(STROKE_SPACING_DEFAULT_M)
  const [strokeAmplitudeM, setStrokeAmplitudeM] = useState(STROKE_AMPLITUDE_DEFAULT_M)
  const [draft, setDraft] = useState<Array<[number, number]>>([])
  const [draftCursor, setDraftCursor] = useState<{ x: number; z: number } | null>(null)
  const [selArea, setSelArea] = useState('')
  // The world relief (§ A16): the authored areas, which one is selected, what
  // a click does inside the mode, and the two numbers the NEXT drawn area
  // gets. The numbers live here rather than in the toolbar for the reason the
  // stroke width does — the toolbar is unmounted whenever the mode changes.
  const [heightAreas, setHeightAreas] = useState<HeightArea[]>([])
  const [selHeight, setSelHeight] = useState('')
  // …and Heights opens on "Select" for the reason Terrain does
  // (`lastTerrainModeRef`): the first click on a relief area must show it, not
  // start a new one over it. This state IS the memory — no mode change touches
  // it — so only the first start changes.
  const [heightTool, setHeightTool] = useState<HeightTool>('select')
  const [newHeightM, setNewHeightM] = useState(HEIGHT_DEFAULT_M)
  const [newFalloffM, setNewFalloffM] = useState(FALLOFF_DEFAULT_M)
  // How coarse the world's relief grid IS, and the finest it can be — both
  // read from the server, never recomputed (finding 14). 0 = not answered yet,
  // which is the one state that says nothing at all.
  const [heightStepM, setHeightStepM] = useState(0)
  const [heightStepDefaultM, setHeightStepDefaultM] = useState(0)
  // The walk limit the steepness warning is measured against. It arrives with
  // the worldmap payload; the fallback is the server's own default
  // (`app/core/relief.DEFAULT_MAX_SLOPE_DEG`), so an older server warns with
  // the same number it judges with.
  const [maxSlopeDeg, setMaxSlopeDeg] = useState(DEFAULT_MAX_SLOPE_DEG)
  const [maxStepM, setMaxStepM] = useState(DEFAULT_MAX_STEP_M)
  /** The step of the fine height TILES, straight from the server (§ A16.2).
   *  0 = not answered yet, and then the area panel's steepness warning simply
   *  says nothing — a warning that names a step the world does not have is
   *  worse than none. */
  const [tileStepM, setTileStepM] = useState(0)
  /** The top-down scatter preview — a VIEW, so it survives every mode. */
  const [scatterOn, setScatterOn] = useState(false)
  /** "Props from above" — every placed prop and every previewed instance as
   *  its model seen from above (`PropSpriteLayer`). A VIEW like the scatter
   *  preview beside it, session state like it; gated on the roof zoom below
   *  (`propSpritesActive`), so zoomed out the dots and markers stay. */
  const [propSpritesOn, setPropSpritesOn] = useState(false)
  // The roofs' zoom gate, for the props too: one budget floor for every
  // picture the map renders from a model. Below it the switch stays on and
  // says "(zoom in)", and nothing is rendered.
  const propSpritesZoomedOut = propSpritesOn && view.pxPerM < ROOF_MIN_PX_PER_M
  const propSpritesActive = propSpritesOn && !propSpritesZoomedOut
  /** What the scatter layer reports when its sprite budget bit — shown
   *  beside the switch as "~x % of n". */
  const [propSpriteBudget, setPropSpriteBudget] = useState<PropSpriteBudget | null>(null)
  const reportPropSpriteBudget = useCallback((info: PropSpriteBudget | null) => {
    // Same numbers, same object — a report per render must not re-render.
    setPropSpriteBudget((prev) => (prev && info && prev.drawn === info.drawn
      && prev.wanted === info.wanted ? prev : info))
  }, [])
  /** The prop library for the scatter model picker of the area chip — fetched
   *  once, only the props that actually have a mesh. A failed fetch leaves the
   *  picker with the tuft alone; it must never block painting ground. */
  const [propList, setPropList] = useState<PropRef[]>([])

  // ── World props (§ A9a): single props placed on the world plane ─────────
  // The placements, the selected one, the prop the palette has ARMED for the
  // next click, and the two cap numbers as the SERVER states them (the editor
  // invents no ceiling of its own — it only shows how close the world is).
  const [worldProps, setWorldProps] = useState<WorldProp[]>([])
  /** The ground each placement occupies (§ A9b) — the SERVER's numbers, since
   *  only it knows the props' real sizes. The scatter preview keeps them
   *  clear exactly as the 3D client does (see `scatterFootprints`), and the
   *  props layer draws them as the footprint rectangle under each marker. */
  const [wpBoxes, setWpBoxes] = useState<WorldPropBox[]>([])
  const [selWp, setSelWp] = useState('')
  const [armedProp, setArmedProp] = useState<PropFull | null>(null)
  const [wpCap, setWpCap] = useState({ max: 0, warnAt: 0 })
  const [wpYawDraft, setWpYawDraft] = useState('')
  const [wpOffsetDraft, setWpOffsetDraft] = useState('')
  /** The placement raster of the props tool — remembered per browser, so the
   *  way somebody builds survives a reload. */
  const [propGrid, setPropGrid] = useState<PropGridPref>(loadPropGrid)
  useEffect(() => { savePropGrid(propGrid) }, [propGrid])
  /** The step that actually BITES: 0 whenever the grid is off, and 0 outside
   *  the props tool — nothing else on this canvas is placed by this raster. */
  const propGridM = propGrid.on && mode === 'props' ? propGrid.stepM : 0

  // WHAT A FOOTPRINT SHOWS INSIDE ITS OUTLINE — one of two, never both
  // (`LocationViewSwitch`): the rendered roof view, or the floor plan's
  // ground-floor ROOMS as flat colour over the painted terrain. Session state
  // like every other view switch here; the roof cache below hangs off it (see
  // the module docstring for why the refresh is the switch and nothing else).
  const [locView, setLocView] = useState<LocationView>('rooms')
  const roofOn = locView === 'roofs'
  /** Are the locations drawn at all? A pure VIEW switch, session-only like the
   *  roof one next to it — nothing about the world changes, only what this
   *  canvas shows. Switching them off is the way to reach ground and relief
   *  points that lie UNDER a footprint: an opaque map picture cannot be
   *  clicked through, and neither the terrain hit test nor a relief handle can
   *  do anything about that from below (finding 6). */
  const [locsOn, setLocsOn] = useState(true)
  /** Are the relief contours drawn OUTSIDE the heights mode? A pure VIEW
   *  switch — the heights mode itself always draws its own layer full-strength,
   *  so this never takes the relief away from the tool that edits it. */
  const [contoursOn, setContoursOn] = useState(loadContours)
  useEffect(() => { saveContours(contoursOn) }, [contoursOn])
  /** The tray's display panel, folded or not. Session state like the four
   *  switches inside it — and folded to start with, because they are set once
   *  and then read rarely. */
  const [displayOpen, setDisplayOpen] = useState(false)
  /** The "Hard borders" display switch; null = not touched, follow the world. */
  const [bordersChoice, setBordersChoice] = useState<boolean | null>(null)
  const [layoutSigs, setLayoutSigs] = useState<Record<string, string>>({})
  const [roofs, setRoofs] = useState<Record<string, string | null>>({})
  const roofsRef = useRef<Record<string, string | null>>({})
  roofsRef.current = roofs
  // ONE queue for every render: a pan starts a new pass while the previous one
  // may still be inside `renderTopDownSnapshot`, and two live GL contexts is
  // exactly what the module avoids. The chain also means a cancelled pass
  // hands over instead of leaving the next one to guess whether it may start.
  const roofChainRef = useRef<Promise<void>>(Promise.resolve())

  // The canvas pane is measured here as well: `fitBounds` needs the pixel size
  // BEFORE the first view exists, and the size the canvas measures for itself
  // lives inside its own context.
  //
  // A CALLBACK REF, not a mount effect — and that is the whole point of it:
  // this tab renders a "Loading…" placeholder while `locations` is null, which
  // it ALWAYS is on the first commit, so the pane div does not exist yet when a
  // `useEffect(…, [])` would run. That effect read `null`, never attached the
  // observer and never ran again — `pane` stayed {0,0} forever, which killed
  // BOTH the initial auto-fit and the "Fit view" button (an enabled no-op).
  // A callback ref fires when the element actually enters the DOM, whenever
  // that is, and again with `null` on unmount.
  const [pane, setPane] = useState({ w: 0, h: 0 })
  const fittedRef = useRef(false)
  const paneObsRef = useRef<ResizeObserver | null>(null)

  const setPaneEl = useCallback((el: HTMLDivElement | null) => {
    paneObsRef.current?.disconnect()
    paneObsRef.current = null
    if (!el) return
    const read = () => {
      const r = el.getBoundingClientRect()
      setPane({ w: Math.round(r.width), h: Math.round(r.height) })
    }
    read()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(read)
    ro.observe(el)
    paneObsRef.current = ro
  }, [])

  // ── The draft: three change buffers, one Save ────────────────────────────
  //
  // See the module docstring for WHY. What lives here is the mechanics: the
  // buffers themselves, the version tokens the server judges them by, and the
  // counter behind the Save button.
  //
  // Each buffer is mirrored into a ref, and every change goes through the
  // `updPend*` helpers below, so ref and state never disagree: the loaders and
  // the save routine run outside the render that produced them and would
  // otherwise read a buffer one edit old.
  const [pendTerrain, setPendTerrain] = useState<PendingMap<TerrainArea>>(emptyBuffer)
  const [pendHeight, setPendHeight] = useState<PendingMap<HeightArea>>(emptyBuffer)
  const [pendProps, setPendProps] = useState<PendingMap<WorldProp>>(emptyBuffer)
  const pendTerrainRef = useRef<PendingMap<TerrainArea>>(pendTerrain)
  pendTerrainRef.current = pendTerrain
  const pendHeightRef = useRef<PendingMap<HeightArea>>(pendHeight)
  pendHeightRef.current = pendHeight
  const pendPropsRef = useRef<PendingMap<WorldProp>>(pendProps)
  pendPropsRef.current = pendProps

  const updPendTerrain = useCallback((fn: (b: PendingMap<TerrainArea>) => PendingMap<TerrainArea>) => {
    pendTerrainRef.current = fn(pendTerrainRef.current)
    setPendTerrain(pendTerrainRef.current)
  }, [])
  const updPendHeight = useCallback((fn: (b: PendingMap<HeightArea>) => PendingMap<HeightArea>) => {
    pendHeightRef.current = fn(pendHeightRef.current)
    setPendHeight(pendHeightRef.current)
  }, [])
  const updPendProps = useCallback((fn: (b: PendingMap<WorldProp>) => PendingMap<WorldProp>) => {
    pendPropsRef.current = fn(pendPropsRef.current)
    setPendProps(pendPropsRef.current)
  }, [])

  /** `{id: updated_at}` of everything currently loaded, per object kind. A
   *  buffered change carries the stamp its object was LOADED with — that, and
   *  not the one it has now, is what the server checks it against. */
  const stampsTerrainRef = useRef<Record<string, string>>({})
  const stampsHeightRef = useRef<Record<string, string>>({})
  const stampsPropsRef = useRef<Record<string, string>>({})

  /** Ids of things that exist only in the draft. The prefix is what tells a
   *  locally drawn object from a stored one everywhere in this tab — the
   *  server's ids are `ta_`/`ha_`/`wp_` and never begin like this. */
  const tempSeqRef = useRef(0)
  const nextTempId = useCallback(() => {
    tempSeqRef.current += 1
    return `${TEMP_PREFIX}${tempSeqRef.current}`
  }, [])

  const dirtyCount = pendingCount(pendTerrain) + pendingCount(pendHeight)
    + pendingCount(pendProps)
  /** How many of them the last Save refused. They stay in the buffer, marked,
   *  and Reload is what takes the server's version instead. */
  const conflictCount = useMemo(() => {
    let n = 0
    for (const buf of [pendTerrain, pendHeight, pendProps]) {
      for (const entry of buf.values()) if (entry.reason) n += 1
    }
    return n
  }, [pendHeight, pendProps, pendTerrain])
  const dirtyRef = useRef(0)
  dirtyRef.current = dirtyCount
  const [saving, setSaving] = useState(false)
  const savingRef = useRef(false)
  savingRef.current = saving
  /** The Discard button's second click (no `window.confirm` in this UI). */
  const [discardArmed, setDiscardArmed] = useState(false)
  useEffect(() => { if (!dirtyCount) setDiscardArmed(false) }, [dirtyCount])

  // The hard borders tool (world edge + enclosure check). Its edge has its own
  // route and Save; an unsaved edge draft still counts as an unsaved change.
  // `reloadTerrain` is declared further down, hence the ref.
  const reloadTerrainRef = useRef<(() => Promise<boolean>) | null>(null)
  const onBordersSaved = useCallback(() => { void reloadTerrainRef.current?.() }, [])
  const bordersViewBox = useCallback(() => (
    pane.w > 0 && pane.h > 0 ? visibleWorldRect(view, pane.w, pane.h) : null
  ), [pane, view])
  const hb = useHardBorders({ onSaved: onBordersSaved, viewBox: bordersViewBox })
  const hbRef = useRef(hb)
  hbRef.current = hb
  // Viaducts and trains: their own rows, route and Save as well.
  const rail = useRailways({ onSaved: onBordersSaved })
  const railRef = useRef(rail)
  railRef.current = rail
  const air = useFlights()
  const airRef = useRef(air)
  airRef.current = air
  const pxPerMRef = useRef(view.pxPerM)
  pxPerMRef.current = view.pxPerM
  const edgeDirtyRef = useRef(false)
  edgeDirtyRef.current = hb.edgeDirty || rail.dirty || air.dirty
  const anyDirty = dirtyCount > 0 || hb.edgeDirty || rail.dirty || air.dirty

  // Leaving with a full buffer must not happen silently — the browser's own
  // question for a reload or a closed tab, the shell's for a tab switch.
  useEffect(() => {
    if (!anyDirty) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      // The browser shows its own generic wording; the value only needs to be
      // non-null for legacy engines.
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [anyDirty])
  useEffect(() => {
    setUnsavedGuard(() => dirtyRef.current > 0 || edgeDirtyRef.current)
    return () => setUnsavedGuard(null)
  }, [])

  /** The four loaders return whether they got what they came for. Only the
   *  Reload button reads it — a silent success reads as a dead button, and a
   *  "reloaded" toast on top of a "failed to load" one would be a lie. */
  /** What this tab's own boundary writes made of the loaded revisions. */
  const ownRevisions = useRef(new Map<string, string>())
  const reload = useCallback(async () => {
    try {
      const data = await apiGet<{ locations?: EditorLocation[] }>('/world/locations')
      ownRevisions.current.clear()
      setLocations(data.locations || [])
    } catch (e) {
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
      return false
    }
    // The frame is a nicety — a world without bounds still edits fine. The
    // room-layout signatures ride along: they are part of the roof cache key,
    // and a location without any laid-out room simply has none.
    try {
      const wm = await apiGet<WorldmapPayload>('/play/worldmap?all=1')
      setBounds(wm.world_bounds || null)
      const total = wm.game_time?.total_seconds
      setGameSeconds(typeof total === 'number' && Number.isFinite(total) ? total : NaN)
      // The two walk limits ride along with the map (§ A1.3) — the relief
      // editor warns with the very numbers the server judges steps with.
      if (Number.isFinite(wm.max_slope_deg) && (wm.max_slope_deg as number) > 0) {
        setMaxSlopeDeg(wm.max_slope_deg as number)
      }
      if (Number.isFinite(wm.max_step_height_m)
        && (wm.max_step_height_m as number) > 0) {
        setMaxStepM(wm.max_step_height_m as number)
      }
      const sigs: Record<string, string> = {}
      for (const row of wm.locations || []) {
        if (row.layout_sig) sigs[row.id] = row.layout_sig
      }
      setLayoutSigs(sigs)
    } catch { /* keep the current frame */ }
    return true
  }, [t, toast])

  /**
   * The painted ground. Called on mount, by the reload button and after a
   * Save — never on a timer.
   *
   * THE DRAFT SURVIVES IT. What was loaded is the server's truth, and the
   * change buffer is laid back on top of it, so pressing Reload with unsaved
   * work never eats that work.
   *
   * `resolveConflicts` is what the RELOAD BUTTON adds: it drops the changes
   * the last Save refused, because taking the server's version is exactly what
   * resolving such a conflict means — and there is no other gesture for it.
   * The reload that follows a Save must not do that: it would throw the
   * refusals away in the same breath they were reported.
   */
  const reloadTerrain = useCallback(async (resolveConflicts = false) => {
    let payload: TerrainPayload
    try {
      payload = await apiGet<TerrainPayload>('/play/terrain')
    } catch (e) {
      toast(t('Failed to load terrain') + ': ' + (e as Error).message, 'error')
      return false
    }
    stampsTerrainRef.current = payload.stamps || {}
    if (resolveConflicts && hasConflicts(pendTerrainRef.current)) {
      updPendTerrain(dropConflicts)
    }
    setTerrain({
      ...payload,
      areas: byZ(applyPending(payload.areas || [], pendTerrainRef.current)),
    })
    return true
  }, [t, toast, updPendTerrain])
  reloadTerrainRef.current = reloadTerrain

  /**
   * The GRID STEP the server just reported — shown, and said out loud when it
   * just got COARSER (finding 14).
   *
   * Every path that changes a height area ends here: the refetch below and the
   * two write answers, which carry the step the world has after the write. The
   * warning fires on the STEP GOING UP, and only when something to compare
   * with was already known — the first answer of a session states the world,
   * it does not report a change. Two reports of the same number say nothing
   * twice, which is what keeps the save and the refetch behind it from
   * toasting one event two times.
   *
   * The consequence sentence is the whole point: a coarser grid is invisible,
   * and what it eats — every relief detail narrower than two support points —
   * is what the user actually sees vanish. Since the relief is delivered twice
   * (§ A16.3) it eats it from the DISTANT view alone, and the sentence says
   * that too: the fine tiles behind every walk rule and the ground under the
   * player never coarsen, so a warning that read like "the world is walked on a
   * 32 m grid now" would send the author hunting for a problem that is not
   * there.
   */
  const heightStepRef = useRef(0)
  const noteHeightStep = useCallback((raw: unknown) => {
    const next = Number(raw)
    if (!Number.isFinite(next) || next <= 0) return
    const prev = heightStepRef.current
    heightStepRef.current = next
    setHeightStepM(next)
    if (prev > 0 && next > prev) {
      toast(t('World relief overview step is now {n} m (painted extent forces a coarser grid) — details under {d} m vanish from the DISTANT view; walk rules and the near ground always read the fine height tiles.')
        .replace('{n}', String(next)).replace('{d}', String(next * 2)), 'error')
    }
  }, [t, toast])

  /** The authored relief. Same discipline as the terrain: on mount, on the
   *  reload button, after a Save — never on a timer, and the draft is laid
   *  back on top of what arrives. */
  const reloadHeights = useCallback(async (resolveConflicts = false) => {
    try {
      const r = await apiGet<HeightAreasResp>('/world/height-areas')
      stampsHeightRef.current = r.stamps || {}
      if (resolveConflicts && hasConflicts(pendHeightRef.current)) {
        updPendHeight(dropConflicts)
      }
      setHeightAreas(applyPending(r.areas || [], pendHeightRef.current))
      noteHeightStep(r.step_m)
      const def = Number(r.default_step_m)
      if (Number.isFinite(def) && def > 0) setHeightStepDefaultM(def)
      // The TILE step rides along in the same answer (§ A16.2): the area
      // panel's relief warning is measured against it, and it is a different
      // number from the overview step above since the tiles halved.
      const tile = Number(r.tile_step_m)
      if (Number.isFinite(tile) && tile > 0) setTileStepM(tile)
    } catch (e) {
      toast(t('Failed to load heights') + ': ' + (e as Error).message, 'error')
      return false
    }
    return true
  }, [noteHeightStep, t, toast, updPendHeight])

  /** The authored world props (§ A9a). Same discipline as the terrain: on
   *  mount, on the reload button, after every write — never on a timer. The
   *  two cap numbers come with the answer, so the badge and the refusal are
   *  always the SERVER's limits. */
  const reloadWorldProps = useCallback(async (resolveConflicts = false) => {
    try {
      const r = await apiGet<WorldPropsResp>('/world/world-props')
      stampsPropsRef.current = r.stamps || {}
      if (resolveConflicts && hasConflicts(pendPropsRef.current)) {
        updPendProps(dropConflicts)
      }
      setWorldProps(applyPending(r.world_props || [], pendPropsRef.current))
      // …and with them the ground they occupy (§ A9b). Since the props are
      // written in one batch, this follows a moved bench at the SAVE and not
      // at the drag: the preview around a prop that is still only in the draft
      // is the one thing here the server cannot know about yet.
      setWpBoxes(r.prop_boxes || [])
      setWpCap({ max: Number(r.max) || 0, warnAt: Number(r.warn_at) || 0 })
    } catch (e) {
      toast(t('Failed to load world props') + ': ' + (e as Error).message, 'error')
      return false
    }
    return true
  }, [t, toast, updPendProps])

  useEffect(() => { void reload() }, [reload])
  useEffect(() => { void reloadTerrain() }, [reloadTerrain])
  useEffect(() => { void reloadHeights() }, [reloadHeights])
  useEffect(() => { void reloadWorldProps() }, [reloadWorldProps])

  /** The catalog. Read on mount and on Reload — never on a timer: it changes
   *  only when someone edits the types in the Terrain tab, and the palette
   *  plus every area colour follow from this one state. Switching tabs
   *  remounts this one, so coming back from an edit reads the fresh catalog by
   *  itself. */
  const reloadTypes = useCallback(async () => {
    try {
      const r = await apiGet<TerrainTypesResp>('/world/terrain-types')
      setTerrainTypes(r.types || [])
      setTypesError(false)
    } catch (e) {
      toast(t('Failed to load terrain types') + ': ' + (e as Error).message, 'error')
      setTypesError(true)
      return false
    }
    return true
  }, [t, toast])

  useEffect(() => { void reloadTypes() }, [reloadTypes])

  /** The Reload button: all three answers at once, and one word back when they
   *  all arrived. The three fetches are independent, so they run together; a
   *  failed one has already said so itself, which is why the success line only
   *  appears when nothing did. */
  const reloadAll = useCallback(async () => {
    const ok = await Promise.all([reload(), reloadTerrain(true), reloadTypes(),
      reloadHeights(true), reloadWorldProps(true)])
    // The saved world edge too: "Edit edge" starts from the server's copy.
    await hbRef.current.reloadEdge()
    await railRef.current.reload()
    await airRef.current.reload()
    if (ok.every(Boolean)) toast(t('Map reloaded'), 'success')
  }, [reload, reloadHeights, reloadTerrain, reloadTypes, reloadWorldProps,
    t, toast])

  /**
   * Save the whole draft — ONE bulk request per object kind, three at most.
   *
   * THE ORDER IS THE POINT OF DOING IT HERE and not in three buttons: the
   * relief goes first, then the painted ground, then the props. A water area
   * FREEZES its mirror against the world's heights while it is being stored
   * (`terrain.settle_water_level`), so a lake painted onto a hill drawn in the
   * same session must find that hill already stored — the other order would
   * settle the lake at the height of the old ground and keep that number.
   *
   * A refusal is not a failure: the routes answer 200 with a per-object
   * `rejected` list, and exactly those objects stay in the buffer, marked with
   * their reason. Everything else is on the server, which is why the three
   * loaders run afterwards — they bring back the settled water levels, the
   * server-minted ids and the enrichment no client computes.
   *
   * A request that really fails (network, 500) leaves its buffer untouched:
   * nothing was written, so nothing may be forgotten.
   */
  const saveDraft = useCallback(async () => {
    if (!dirtyRef.current || savingRef.current) return
    savingRef.current = true
    setSaving(true)
    let refused = 0
    try {
      const hBuf = pendHeightRef.current
      if (pendingCount(hBuf)) {
        const r = await apiPut<BulkSaveResp<HeightArea>>(
          '/world/height-areas/bulk', toBulkBody(hBuf))
        // The step the world has AFTER the whole batch — the coarsening
        // warning is now one sentence per save instead of one per stroke.
        noteHeightStep(r?.step_m)
        const minted = mintedIds(r)
        if (minted.size) setSelHeight((cur) => minted.get(cur) || cur)
        updPendHeight(() => keepRejected(hBuf, r?.rejected || []))
        refused += (r?.rejected || []).length
      }
      const tBuf = pendTerrainRef.current
      if (pendingCount(tBuf)) {
        // THE ONE strip of the prop facts the server added to every scatter
        // and along entry for the preview (`stripScatterEnrichment`): here,
        // on the request body, and nowhere earlier — the local copy keeps the
        // facts, so an unsaved edit previews at the prop's real height.
        const tBody = toBulkBody(tBuf)
        tBody.upserts = tBody.upserts.map((u) => ('meta' in u
          ? { ...u, meta: stripScatterEnrichment(u.meta) } : u))
        const r = await apiPut<BulkSaveResp<TerrainArea>>(
          '/world/terrain-areas/bulk', tBody)
        const minted = mintedIds(r)
        if (minted.size) setSelArea((cur) => minted.get(cur) || cur)
        updPendTerrain(() => keepRejected(tBuf, r?.rejected || []))
        refused += (r?.rejected || []).length
      }
      const pBuf = pendPropsRef.current
      if (pendingCount(pBuf)) {
        const r = await apiPut<BulkSaveResp<WorldProp>>(
          '/world/world-props/bulk', toBulkBody(pBuf))
        const minted = mintedIds(r)
        if (minted.size) setSelWp((cur) => minted.get(cur) || cur)
        updPendProps(() => keepRejected(pBuf, r?.rejected || []))
        refused += (r?.rejected || []).length
      }
    } catch (e) {
      toast(t('Could not save the map') + ': ' + (e as Error).message, 'error')
      savingRef.current = false
      setSaving(false)
      return
    }
    await Promise.all([reloadTerrain(), reloadHeights(), reloadWorldProps()])
    savingRef.current = false
    setSaving(false)
    // The leaks of an earlier check describe the world before this save.
    hbRef.current.clearCheck()
    if (refused) {
      toast(t('{n} changes were refused — they changed on the server meanwhile. They are still marked here; Reload takes the server’s version.')
        .replace('{n}', String(refused)), 'error')
    } else {
      toast(t('Map saved'), 'success')
    }
  }, [noteHeightStep, reloadHeights, reloadTerrain, reloadWorldProps, t, toast,
    updPendHeight, updPendProps, updPendTerrain])

  /** Throw the whole draft away and take what the server has — the second
   *  half of the toolbar's two-click Discard (no `window.confirm` in this UI).
   *
   *  It is also why deleting an area needs no dialog of its own any more:
   *  every delete is a draft change like every other, and this is the one way
   *  back from all of them at once. */
  const discardDraft = useCallback(() => {
    updPendTerrain(emptyBuffer)
    updPendHeight(emptyBuffer)
    updPendProps(emptyBuffer)
    setDiscardArmed(false)
    void Promise.all([reloadTerrain(), reloadHeights(), reloadWorldProps()])
  }, [reloadHeights, reloadTerrain, reloadWorldProps, updPendHeight,
    updPendProps, updPendTerrain])

  /** Why a write has no usable kind. A catalog that never arrived is not the
   *  user picking the wrong thing, and "pick a type first" is unactionable
   *  when there is no palette to pick from — say what actually helps. */
  const noKindMsg = useCallback(() => (typesError
    ? t('Terrain types could not be loaded — retry via Reload')
    : t('Pick a terrain type first')), [t, typesError])

  /** The catalog by kind — what every colour lookup goes through. */
  const typeMap = useMemo(() => {
    const m: Record<string, TerrainType> = {}
    for (const ty of terrainTypes) m[ty.kind] = ty
    return m
  }, [terrainTypes])

  // The next line's width follows the ARMED kind's floor: a barrier may be as
  // thin as BARRIER_MIN_WIDTH_M, every other line starts at the general
  // stroke minimum — switching from a barrier to ground raises a sub-minimum
  // width instead of drawing a ground line thinner than the editor allows.
  useEffect(() => {
    if (!isBarrierKind(typeMap[paintKind]) && strokeWidthM < STROKE_WIDTH_MIN_M) {
      setStrokeWidthM(STROKE_WIDTH_MIN_M)
    }
  }, [paintKind, strokeWidthM, typeMap])

  // A kind removed in the Terrain tab must not stay armed — the next painted
  // ring would be posted with a kind the server no longer knows.
  useEffect(() => {
    if (paintKind && !typeMap[paintKind]) setPaintKind('')
  }, [paintKind, typeMap])

  // First frame: as soon as bounds AND a measured pane exist. Later reloads
  // keep the user's view — refitting under an edit would move the world away.
  useEffect(() => {
    if (fittedRef.current || !bounds || !pane.w || !pane.h) return
    fittedRef.current = true
    setView(fitBounds(bounds, pane.w, pane.h))
  }, [bounds, pane])

  const fitView = useCallback(() => {
    if (!bounds || !pane.w || !pane.h) return
    setView(fitBounds(bounds, pane.w, pane.h))
  }, [bounds, pane])

  // Escape cancels the armed ghost, then the running draft, then the selection.
  const ghostRef = useRef<GhostSpec | null>(null)
  ghostRef.current = ghost
  const draftRef = useRef<Array<[number, number]>>([])
  draftRef.current = draft
  // The loaded list as the write handlers see it — they run long after the
  // render that armed them, so they must not read a captured copy.
  const locationsRef = useRef<EditorLocation[]>([])
  locationsRef.current = locations || []
  const modeRef = useRef<TerrainMode>(mode)
  modeRef.current = mode
  const areasRef = useRef<TerrainArea[]>([])
  areasRef.current = terrain?.areas || []
  const heightAreasRef = useRef<HeightArea[]>([])
  heightAreasRef.current = heightAreas
  const heightToolRef = useRef<HeightTool>(heightTool)
  heightToolRef.current = heightTool
  const armedPropRef = useRef<PropFull | null>(null)
  armedPropRef.current = armedProp
  const propGridRef = useRef(0)
  propGridRef.current = propGridM
  // The placements and the server's cap as the click handlers see them: they
  // run long after the render that armed them, so they must not read a
  // captured copy (the placements grow with every click of a row of posts).
  const worldPropsRef = useRef<WorldProp[]>([])
  worldPropsRef.current = worldProps
  const wpCapRef = useRef({ max: 0, warnAt: 0 })
  wpCapRef.current = wpCap
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (hbRef.current.picking) { hbRef.current.cancelPick(); return }
      if (railRef.current.drawing && !railRef.current.draft?.spec.path.length) { railRef.current.discard(); return }
      if (airRef.current.drawing && !airRef.current.draft?.spec.points?.length && !airRef.current.draft?.spec.orbit) { airRef.current.discard(); return }
      if (ghostRef.current) { setGhost(null); setGhostPt(null) } else if (armedPropRef.current) {
        // The prop palette arms the same way the location tray does, so
        // Escape disarms it the same way — before anything else is dropped.
        setArmedProp(null)
        setGhostPt(null)
      } else if (draftRef.current.length) {
        setDraft([])
        setDraftCursor(null)
      } else { setSelId(''); setSelArea(''); setSelHeight(''); setSelWp('') }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  /** Which half of the Terrain subject the user was last in. The primary
   *  switch has to send them back to it: a user who was reshaping an area and
   *  looks at a location expects Terrain to be the way BACK to reshaping, not
   *  a brush in the hand. Heights remembers the same way — through its own
   *  `heightTool` state, which no mode change touches.
   *
   *  IT STARTS ON "SELECT", not on the brush. Opening the map with a brush in
   *  hand makes the very first click on an existing area the first corner of a
   *  new one on top of it — the one gesture in this editor that cannot be read
   *  as "show me this". Picking is the safe opening move, drawing is the one
   *  the user asks for; the memory above then keeps whichever they used last. */
  const lastTerrainModeRef = useRef<TerrainMode>('edit-area')

  /** Switching modes drops everything the previous mode had armed — an
   *  abandoned draft or a selection whose chip is no longer reachable would
   *  keep acting on clicks that now mean something else. */
  const switchMode = useCallback((m: TerrainMode) => {
    if (m === 'paint' || m === 'edit-area') lastTerrainModeRef.current = m
    setMode(m)
    setGhost(null)
    setGhostPt(null)
    setDraft([])
    setDraftCursor(null)
    if (m !== 'select') setSelId('')
    if (m !== 'edit-area') setSelArea('')
    if (m !== 'heights') setSelHeight('')
    if (m !== 'props') { setSelWp(''); setArmedProp(null) }
    if (m !== 'borders') hbRef.current.cancelPick()
  }, [])

  /** Switching the height sub-tool drops both the running draft and the
   *  selection: the two gestures act on different things, and a chip whose
   *  handles are no longer reachable is a trap. */
  const switchHeightTool = useCallback((tool: HeightTool) => {
    setHeightTool(tool)
    setDraft([])
    setDraftCursor(null)
    if (tool !== 'select') setSelHeight('')
  }, [])

  /** The two-step toolbar, mapped onto the one canvas mode. The primary switch
   *  picks the SUBJECT; Terrain lands on whichever of its two halves was last
   *  used, Heights keeps its own sub-tool. Nothing here is a new state: both
   *  handlers end in `switchMode`/`switchHeightTool`, so a click on the map
   *  still means exactly what it meant before the buttons were regrouped. */
  const switchPrimary = useCallback((p: MapPrimary) => {
    if (p === 'location') switchMode('select')
    else if (p === 'heights') switchMode('heights')
    else if (p === 'props') switchMode('props')
    else if (p === 'borders') switchMode('borders')
    else if (p === 'railways') switchMode('railways')
    else if (p === 'flights') switchMode('flights')
    else switchMode(lastTerrainModeRef.current)
  }, [switchMode])

  /** The dependent switch: "New" draws, "Select" picks — in Terrain by mode,
   *  in Heights by sub-tool, with the same two words on both. */
  const switchSub = useCallback((s: MapSub) => {
    if (modeRef.current === 'heights') switchHeightTool(s === 'new' ? 'draw' : 'select')
    else switchMode(s === 'new' ? 'paint' : 'edit-area')
  }, [switchHeightTool, switchMode])

  /** Switching the paint gesture drops the running draft for the same reason
   *  switching the mode does: an outline is not a centre line. Reading the one
   *  as the other would paint ground nobody drew. */
  const switchShape = useCallback((s: PaintShape) => {
    setPaintShape(s)
    setDraft([])
    setDraftCursor(null)
  }, [])

  const snapV = useCallback((v: number) => (
    snapOn ? Math.round(v / SNAP_M) * SNAP_M : Math.round(v * 100) / 100
  ), [snapOn])

  // Only an armed ghost cares where the cursor is; without one this must not
  // re-render the tab on every mouse move. The point is SNAPPED here, not only
  // on the click: a preview that shows a spot the placement will not use is
  // worse than none (with the 10 m grid it can be off by up to 7.07 m).
  const onWorldMove = useCallback((x: number, z: number,
                                   e?: { shiftKey: boolean }) => {
    if (ghostRef.current) setGhostPt({ x: snapV(x), z: snapV(z) })
    // An armed PROP follows the cursor on the PROP grid — never on the 10 m
    // location raster, and never at all while Shift is held. Snapped here and
    // not only on the click, for the reason above: a preview that shows a spot
    // the placement will not use is worse than none.
    else if (armedPropRef.current) {
      const step = e?.shiftKey ? 0 : propGridRef.current
      setGhostPt({ x: snapToGrid(x, step), z: snapToGrid(z, step) })
    }
    // Only a running draft needs the rubber band; without one this must not
    // re-render the tab on every mouse move.
    else if (draftRef.current.length) setDraftCursor({ x, z })
  }, [snapV])

  const { placed, unplaced } = useMemo(() => {
    const pl: EditorLocation[] = []
    const un: EditorLocation[] = []
    for (const loc of locations || []) {
      if (isPlaced(loc)) pl.push(loc)
      else un.push(loc)
    }
    return { placed: pl, unplaced: un }
  }, [locations])

  const selected = useMemo(
    () => (locations || []).find((l) => l.id === selId) || null,
    [locations, selId],
  )
  useEffect(() => {
    setYawDraft(selected ? String(normYaw(selected.yaw_deg || 0)) : '')
  }, [selected])

  /** The drawn footprint of the selection, read through the ONE checker. */
  const selBoundary = useMemo(
    () => (selected ? boundaryLocal(selected) : null), [selected])

  /**
   * What the SERVER finds about this location's boundary (v6 Nr. 1 + Nr. 9).
   *
   * The findings live in the SCENE payload (`problems[]`), not in the worldmap
   * one — the composer states them, every surface only shows them. So the
   * selected location is asked for its scene, and only the two boundary kinds
   * are kept; the rest belongs to the floor-plan editor, which shows all of
   * them at the room they name.
   *
   * The key carries the boundary itself, so a finished vertex gesture asks
   * again while a pan or a rename does not. A 404 is the normal "nothing to
   * compose here" answer (no room layout, no outline, no building model) and
   * simply leaves the location without findings.
   */
  const [selProblems, setSelProblems] = useState<SceneProblem[]>([])
  const selProblemKey = useMemo(
    () => (selected ? JSON.stringify([selected.id, selBoundary]) : ''),
    [selBoundary, selected])

  useEffect(() => {
    setSelProblems([])
    if (!selProblemKey) return
    const [id] = JSON.parse(selProblemKey) as [string]
    let alive = true
    const tid = setTimeout(() => {
      apiGet<ScenePayload>(`/play/locations/${encodeURIComponent(id)}/scene`)
        .then((s) => {
          if (!alive) return
          setSelProblems((s.problems || [])
            .filter((p) => BOUNDARY_PROBLEM_KINDS.has(p.kind)))
        })
        .catch(() => { /* 404 = no scene composed, and so no findings */ })
    }, 300)
    return () => { alive = false; clearTimeout(tid) }
  }, [selProblemKey])

  /**
   * The findings actually shown: the scene's, UNION the ones the listing
   * already carries.
   *
   * A bare location — a pin with an outline, no room layout, no building
   * model — composes no scene at all, so the request above answers 404 and
   * the crossing outline somebody just drew would go unreported. The
   * locations payload states the same kinds in `boundary_problems`, and this
   * merges the two by kind, so neither source can produce a duplicate banner.
   */
  const shownProblems = useMemo<SceneProblem[]>(() => {
    const out = [...selProblems]
    const seen = new Set(out.map((p) => p.kind))
    for (const kind of selected?.boundary_problems || []) {
      if (!BOUNDARY_PROBLEM_KINDS.has(kind) || seen.has(kind)) continue
      seen.add(kind)
      out.push({ kind, message: kind })
    }
    return out
  }, [selProblems, selected])

  /** A finding in the user's words. The two boundary kinds get their own
   *  sentence; anything else falls back to the server's English wording, the
   *  way the floor-plan editor does it. */
  const problemText = useCallback((p: SceneProblem): string => {
    if (p.kind === 'boundary_self_intersection') {
      return t('The drawn boundary crosses itself — inside and outside are ambiguous here. Drag the crossing vertices apart.')
    }
    if (p.kind === 'room_outside_boundary') {
      return t('{n} room(s) reach out of the boundary and would stand on ground this location does not own. Move them inside or widen the boundary.')
        .replace('{n}', String(p.room_count ?? (p.room_ids || []).length))
    }
    return t(p.message)
  }, [t])

  // ── Building roofs ───────────────────────────────────────────────────────

  /** Cache key: the location plus what the server says about its room layouts.
   *  A changed layout is therefore a miss; a changed MODEL is not — see the
   *  module docstring, the refresh for that is the toggle. */
  const roofKey = useCallback(
    (id: string) => `${id}|${layoutSigs[id] || ''}`, [layoutSigs])

  /** Throw away every cached picture of ONE location.
   *
   *  A boundary write changes the frame the roof was rendered in (`extent_m`
   *  is the boundary's bbox width) and, for a building without a declared
   *  `width_m`, the model's own size with it — so the stored picture is wrong
   *  from that moment on. The cache key rides on `layout_sig`, and the map
   *  refetches that only on a full reload, so the write has to invalidate
   *  directly. User finding 2026-08-20: after 10 m → 14 m the map kept
   *  serving the 10 m snapshot, stretched 40 % across the new square. */
  const dropRoof = useCallback((id: string) => {
    setRoofs((prev) => {
      const next: Record<string, string | null> = {}
      let hit = false
      for (const [k, v] of Object.entries(prev)) {
        if (k === id || k.startsWith(`${id}|`)) { hit = true; continue }
        next[k] = v
      }
      return hit ? next : prev
    })
  }, [])

  /** The location-view switch. EVERY change empties the roof cache: leaving
   *  the roofs frees the pictures, coming back re-renders them, and that is
   *  the whole, deliberate refresh mechanism. */
  const setLocationView = useCallback((v: LocationView) => {
    setRoofs({})
    setLocView(v)
  }, [])

  /** The Display panel's "Building roofs" checkbox, which is the same state
   *  seen a second time — it lives in `TerrainTools.MapDisplayPanel` and the
   *  three-state switch below the panel is its successor. Wired to the same
   *  setter so the two can never disagree; the checkbox goes when the panel
   *  is next touched. */
  const toggleRoofs = useCallback(() => {
    setLocationView(roofOn ? 'rooms' : 'roofs')
  }, [roofOn, setLocationView])

  /** Hiding the locations also drops what only makes sense while they are
   *  drawn: a selection whose chip would edit a square nobody can see, and an
   *  armed ghost that would be placed blind. Showing them again brings back
   *  nothing — an emptied selection is emptied. */
  const toggleLocs = useCallback((on: boolean) => {
    setLocsOn(on)
    if (on) return
    setSelId('')
    setGhost(null)
    setGhostPt(null)
  }, [])

  useEffect(() => {
    // A hidden location layer draws no roofs, and each picture costs a scene
    // request plus a WebGL context — so nothing is rendered for it. Turning
    // the layer back on re-runs this and fills the cache then.
    if (!locsOn || !roofOn || view.pxPerM < ROOF_MIN_PX_PER_M
      || !pane.w || !pane.h) return
    let cancelled = false
    const tid = setTimeout(() => {
      const rect = visibleWorldRect(view, pane.w, pane.h)
      const want = placed.filter((loc) => {
        // Half the DIAGONAL, so a square standing at 45° is not dropped just
        // before its corner would leave the screen.
        const r = ((anchorWidthM(loc) ?? NO_ANCHOR_WIDTH_M) / 2) * Math.SQRT2
        const x = loc.pos_x as number
        const z = loc.pos_z as number
        return x + r >= rect.min_x && x - r <= rect.max_x
          && z + r >= rect.min_z && z - r <= rect.max_z
      })
      roofChainRef.current = roofChainRef.current.then(async () => {
        for (const loc of want) {
          if (cancelled) return
          const key = roofKey(loc.id)
          if (key in roofsRef.current) continue
          let url: string | null = null
          try {
            const scene = await apiGet<ScenePayload>(
              `/play/locations/${encodeURIComponent(loc.id)}/scene`)
            // The snapshot images the payload as it stands; the location's
            // own yaw is added by the footprint outline. Since v6 Nr. 10 the
            // building spec carries no yaw of its own any more, so the only
            // turn inside the picture is the model's sidecar fix.
            // FRAME: the same square `PlacementLayer` draws the image into —
            // edge `extent_m`, centred on the BOUNDARY BOUNDING BOX, not on
            // the pin (`pictureFrameLocal`). A boundary dragged out to one
            // side leaves the pin off-centre, and rendering pin-centred while
            // drawing bbox-centred shifts the roof against its own outline.
            // `solidBuilding`: the editor's default is a TRACING ghost
            // (opacity 0.55, no depth write) — pale, and on a building
            // exported as one mesh its own underside can paint over the roof.
            // The map wants the roof itself, opaque and depth-sorted.
            const frame = pictureFrameLocal(loc)
            url = await renderTopDownSnapshot({
              models: scene.models || [], extentM: scene.extent_m, locationId: loc.id, level: 0,
              centerM: frame ? [frame.cx, frame.cz] : [0, 0],
              includeRooms: false, buildingId: loc.id, solidBuilding: true,
            })
          } catch {
            url = null   // 404 = no scene, no plan, no model: square as before
          }
          if (cancelled) return
          // Stored even as null: "asked, there is nothing" must not be asked
          // again on the next pan.
          setRoofs((r) => ({ ...r, [key]: url }))
        }
        // A rejected link would break the chain for the rest of the session —
        // one failed picture must not stop every later one.
      }).catch(() => undefined)
    }, ROOF_DEBOUNCE_MS)
    return () => { cancelled = true; clearTimeout(tid) }
  }, [locsOn, pane, placed, roofKey, roofOn, view])

  /** What the layer draws: id -> picture, for the locations that have one. */
  const roofUrl = useMemo(() => {
    if (!roofOn) return undefined
    const out: Record<string, string> = {}
    for (const loc of placed) {
      const u = roofs[roofKey(loc.id)]
      if (u) out[loc.id] = u
    }
    return out
  }, [placed, roofKey, roofOn, roofs])

  /** ONE colour per ground material, out of the effective terrain catalog —
   *  what the ROOMS view paints a room floor with. It has to be the catalog's
   *  own colour and not a second table: the view exists to compare a room
   *  against the painted ground under it, and two blues for one material
   *  would be a difference the world does not have. */
  const surfaceColors = useMemo(
    () => surfaceColorMap(terrainTypes), [terrainTypes])

  // ── Writes ───────────────────────────────────────────────────────────────

  /** Optimistic patch of one location in the loaded list. */
  const patchLocal = useCallback((id: string, fields: Partial<EditorLocation>) => {
    setLocations((ls) => (ls || []).map((l) => (l.id === id ? { ...l, ...fields } : l)))
  }, [])

  const commitMove = useCallback(async (id: string, x: number, z: number) => {
    patchLocal(id, { pos_x: x, pos_z: z })
    try {
      await apiPatch(`/world/locations/${encodeURIComponent(id)}/position`,
        { pos_x: x, pos_z: z })
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      void reload()
    }
  }, [patchLocal, reload, t, toast])

  /** Turning re-sends the position: the route reads a missing coordinate as
   *  "unplace", so a yaw-only body would take the location off the map. */
  const commitYaw = useCallback(async (loc: EditorLocation, deg: number) => {
    const yaw = normYaw(deg)
    if (!isPlaced(loc)) return
    patchLocal(loc.id, { yaw_deg: yaw })
    setYawDraft(String(yaw))
    try {
      await apiPatch(`/world/locations/${encodeURIComponent(loc.id)}/position`,
        { pos_x: loc.pos_x, pos_z: loc.pos_z, yaw_deg: yaw })
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      void reload()
    }
  }, [patchLocal, reload, t, toast])

  /**
   * The DRAWN footprint (contract v6 Nr. 1): the boundary in LOCAL metres
   * around the pin, written through `boundaryApi` — the ONE write path this
   * canvas shares with the floor-plan editor, which reshapes the very same
   * polygon in the plan's own local metres. The caps, the distance bound and
   * the read-back live there; what stays here is how this canvas talks about
   * them and what it has to drop afterwards.
   *
   * The answer is taken back into the list, because the server has the last
   * word on the stored shape (centimetre rounding, one winding, derived
   * width). Reading that back is what keeps the handles sitting on the points
   * that are actually stored.
   */
  const putBoundary = useCallback(async (loc: EditorLocation,
    points: Array<[number, number]>) => {
    const bad = boundaryComplaint(points)
    if (bad) {
      toast(t(bad.message).replace('{n}', String(bad.n)), 'error')
      return
    }
    const map3d: Map3D = { ...(loc.map3d || {}), boundary: points }
    patchLocal(loc.id, { map3d })
    try {
      const stored = await putLocationBoundary(loc.id, {
        base: () => ownRevisions.current.get(loc.id)
          ?? locationsRef.current.find((l) => l.id === loc.id)?.revision ?? '',
        written: (answer) => { if (answer?.revision) ownRevisions.current.set(loc.id, answer.revision) },
      }, loc.map3d, points)
      if (stored) patchLocal(loc.id, { map3d: stored })
      // The outline IS the picture's frame — a cached roof from the old one
      // would be stretched over the new square.
      dropRoof(loc.id)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      void reload()
    }
  }, [dropRoof, patchLocal, reload, t, toast])

  /** The first shape: a centred square of the location's own width, which the
   *  user then drags into the outline they mean. Every placed location gets
   *  one, so nothing stands on the map without an area (v6 Nr. 1) — and a
   *  location that already carries a boundary is left alone. */
  const seedBoundary = useCallback(async (loc: EditorLocation) => {
    if (boundaryLocal(loc)) return
    await putBoundary(loc, seedSquare(anchorWidthM(loc) ?? BOUNDARY_SEED_M))
  }, [putBoundary])

  /**
   * Placed locations that stand on NOTHING: no drawn outline, but a legacy
   * `plan_width_m` the server can turn into one. Since the transition square
   * died (2026-08-19) such a location has no area anywhere — no nav grid, no
   * plateau, no polygon in any renderer — and is drawn here as a bare pin.
   *
   * The same three conditions the server seeds by
   * (`world_ops.seed_missing_boundaries`), so the count on the button is the
   * number of locations the click will actually repair.
   */
  const seedable = useMemo(
    () => placed.filter((l) => !boundaryLocal(l) && anchorWidthM(l) !== null),
    [placed])

  /**
   * The bulk repair for an old world: every one of those gets the centred
   * square of its own width written as a real, editable outline. ONE explicit
   * gesture — the server never invents an area behind the author's back, and
   * after this the vertices are dragged like any other boundary.
   */
  const seedAllBoundaries = useCallback(async () => {
    try {
      const r = await apiPost<{ seeded?: string[]; skipped?: string[] }>(
        '/world/locations/seed-boundaries', {})
      const n = (r?.seeded || []).length
      toast(t('{n} boundary(s) drawn').replace('{n}', String(n)))
      await reload()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [reload, t, toast])

  const unplace = useCallback(async (loc: EditorLocation) => {
    try {
      await apiPatch(`/world/locations/${encodeURIComponent(loc.id)}/position`,
        { pos_x: null, pos_z: null })
      setSelId('')
      await reload()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [reload, t, toast])

  /** The armed tray entry lands here: place the location at the clicked
   *  point. */
  const placeGhost = useCallback(async (wx: number, wz: number) => {
    const g = ghostRef.current
    if (!g) return
    setGhost(null)
    setGhostPt(null)
    const x = snapV(wx)
    const z = snapV(wz)
    try {
      await apiPatch(`/world/locations/${encodeURIComponent(g.id)}/position`,
        { pos_x: x, pos_z: z })
      // Newly on the map = it needs an area. The record is the one the tray
      // armed, and only its `map3d` matters here (the position is already
      // written), so the pre-reload copy is the right one to read.
      const src = locationsRef.current.find((l) => l.id === g.id)
      if (src) await seedBoundary(src)
      await reload()
      setSelId(g.id)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [reload, seedBoundary, snapV, t, toast])

  // ── World-prop writes (§ A9a) ────────────────────────────────────────────

  /** The armed palette card lands here: ONE prop at the clicked point.
   *
   *  The point is snapped to the PROPS grid, never to the 10 m location
   *  raster — and to nothing at all when the grid is off or Shift is held,
   *  which is what a landmark rock aimed by eye wants. The snap happens HERE,
   *  on the client: the route keeps taking free coordinates, so a payload
   *  written by anything else is not judged by this editor's raster.
   *
   *  The palette STAYS armed, so a row of fence posts is a row of clicks;
   *  Escape or the Cancel pill disarms.
   *
   *  Yaw and lift start at 0 and the variant starts unset (the placement id
   *  decides, § A9a) — everything the chip can change afterwards. */
  const placeWorldProp = useCallback((wx: number, wz: number,
                                      free = false) => {
    const p = armedPropRef.current
    if (!p) return
    // The cap is and stays the SERVER's — the batch checks it against the
    // world it leaves behind. This is only the draft refusing to grow past
    // what could ever be stored, said at the click instead of at the Save.
    const cap = wpCapRef.current.max
    if (cap > 0 && worldPropsRef.current.length >= cap) {
      toast(t('At most {n} world props per world').replace('{n}', String(cap)),
        'error')
      setArmedProp(null)
      setGhostPt(null)
      return
    }
    const step = free ? 0 : propGridRef.current
    const id = nextTempId()
    const prop: WorldProp = {
      id,
      prop_id: p.id,
      x: snapToGrid(wx, step),
      z: snapToGrid(wz, step),
      yaw_deg: 0,
      offset_y: 0,
      variant: null,
      // The library decides until somebody overrides it in the chip.
      blocks: null,
      shelter: null,
      motion: null,
      // What the SERVER would have answered about the prop behind it — the
      // chip reads these, and a placement that is still only in the draft
      // would otherwise read as "missing" until the next Save.
      name: p.name,
      prop_blocks: !!p.blocks,
      prop_shelter: !!p.shelter,
      variant_count: 0,
      missing: false,
    }
    setWorldProps((list) => [...list, prop])
    updPendProps((buf) => queueUpsert(buf, id, prop, '', id))
    setSelWp(id)
  }, [nextTempId, t, toast, updPendProps])

  /** Patch one placement — the ONE write path behind the drag, the yaw chip,
   *  the lift field and the variant picker.
   *
   *  Optimistic locally, then PUT: dragging a prop must not wait for a round
   *  trip, and the refetch on failure is what puts the truth back. The route
   *  is a full replace, so the current row is spread under the patch. */
  const commitWorldProp = useCallback((id: string,
                                       patch: Partial<WorldProp>) => {
    const cur = worldProps.find((p) => p.id === id)
    if (!cur) return
    const next = { ...cur, ...patch }
    setWorldProps((list) => list.map((p) => (p.id === id ? next : p)))
    updPendProps((buf) => queueUpsert(buf, id, next,
      stampsPropsRef.current[id] || '',
      id.startsWith(TEMP_PREFIX) ? id : ''))
  }, [updPendProps, worldProps])

  const removeWorldProp = useCallback((id: string) => {
    const cur = worldPropsRef.current.find((p) => p.id === id)
    if (!cur) return
    setSelWp('')
    setWorldProps((list) => list.filter((p) => p.id !== id))
    updPendProps((buf) => queueDelete(buf, id, cur,
      stampsPropsRef.current[id] || ''))
  }, [updPendProps])

  /** Arming a palette card is a PROP gesture — it takes the canvas into the
   *  props mode, so the next click cannot land as something else. */
  const armProp = useCallback((p: PropFull) => {
    switchMode('props')
    setArmedProp(p)
    setGhostPt(null)
  }, [switchMode])

  /** Backdrop buildings (Paket 5): their dialog writes beside the draft. */
  const [building, setBuilding] = useState<{ id: string; at: { x: number; z: number }; options: BuildingOptions } | null>(null)
  const roughBuildings = useMemo(
    () => worldProps.filter((p) => p.building_info?.state === 'rough').length, [worldProps])
  const openBuilding = async (id: string) => {
    try {
      const options = await apiGet<BuildingOptions>('/world/buildings')
      setBuilding({ id, options, at: { x: Math.round(view.cx), z: Math.round(view.cz) } })
    } catch (e) { toast((e as Error).message, 'error') }
  }
  const buildFullHulls = async () => {
    try {
      const r = await apiPost<{ queued: number }>('/world/buildings/full', {})
      toast(t('{n} hulls are being built — Reload shows the result').replace('{n}', String(r.queued)))
    } catch (e) { toast((e as Error).message, 'error') }
  }

  /** Places that still lack a picture or their hull (Paket 6): one button
   *  renders them all on the World Dev media lane. */
  const [missingMedia, setMissingMedia] = useState(0)
  useEffect(() => {
    let alive = true
    apiGet<{ places: number }>('/world/media/missing')
      .then((r) => { if (alive) setMissingMedia(r.places) })
      .catch(() => { /* the button only appears with a count */ })
    return () => { alive = false }
  }, [])
  const buildMissingMedia = async () => {
    try {
      const r = await apiPost<{ queued: number }>('/world/media/missing', {})
      setMissingMedia(0)
      toast(t('Media of {n} places are being rendered in the background').replace('{n}', String(r.queued)))
    } catch (e) { toast((e as Error).message, 'error') }
  }

  const selectedWp = useMemo(
    () => worldProps.find((p) => p.id === selWp) || null,
    [selWp, worldProps])

  /** The ANGLE half of the grid. A raster that lines the posts up but leaves
   *  each of them turned by 7° has aligned nothing anybody can see, so the
   *  grid owns the yaw too: while it is on, every rotation this chip writes
   *  lands on a `PROP_YAW_STEP_DEG` step — the turn buttons included, which
   *  otherwise only ADD their step to whatever crooked angle was there. */
  const gridYaw = useCallback((deg: number): number => normYaw(
    propGrid.on ? snapToGrid(deg, PROP_YAW_STEP_DEG) : deg,
  ), [propGrid.on])

  // The chip's two text drafts follow the selection, never the other way
  // round (the placement layer's pattern for `yawDraft`).
  useEffect(() => {
    setWpYawDraft(selectedWp ? String(normYaw(selectedWp.yaw_deg || 0)) : '')
    setWpOffsetDraft(selectedWp ? String(selectedWp.offset_y || 0) : '')
  }, [selectedWp])

  // ── Terrain writes ───────────────────────────────────────────────────────

  // The prop library, once per mount. It only feeds the area chip's model
  // picker, so a failure is not an error the user has to act on.
  useEffect(() => {
    let alive = true
    loadPropAssets()
      .then((list) => {
        if (!alive) return
        setPropList(list.filter((p) => p.has_model !== false)
          .sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id)))
      })
      .catch(() => { /* no props to pick from — the tuft still works */ })
    return () => { alive = false }
  }, [])

  const selectedArea = useMemo(
    () => (terrain?.areas || []).find((a) => a.id === selArea) || null,
    [terrain, selArea],
  )

  /** The selected area's stroke recipe, checked — null when it was painted as
   *  an ordinary outline (and then everything below edits the polygon). */
  const selStroke = useMemo(() => readStroke(selectedArea), [selectedArea])

  /** What the toolbar arms for the NEXT line. */
  const draftDeco = useMemo<StrokeDeco>(() => ({
    style: strokeStyle, spacingM: strokeSpacingM, amplitudeM: strokeAmplitudeM,
  }), [strokeAmplitudeM, strokeSpacingM, strokeStyle])

  /** The spacing the point budget FORCED on the line being drawn, 0 while the
   *  one asked for holds (`mapMath.decorateStroke`). Measured on the draft as
   *  it stands, so the sentence appears at the click that makes the line too
   *  long — not one save too late. */
  const cappedSpacingM = useMemo(() => {
    if (mode !== 'paint' || paintShape !== 'line') return 0
    if (draft.length < MIN_STROKE_POINTS) return 0
    const d = decorateStroke(draft, draftDeco.style, draftDeco.spacingM,
      draftDeco.amplitudeM)
    return d.capped ? d.spacingM : 0
  }, [draft, draftDeco, mode, paintShape])

  /**
   * The footprints the scatter preview keeps clear (finding B18).
   *
   * An ADAPTER, not the rows: `/world/locations` carries the scale anchor
   * nested in `map3d.plan_width_m` and nothing at the top level, while the
   * worldmap payload the 3D client reads has it hoisted. Handing the editor
   * rows in raw made every square "no anchor, no area" — the preview excluded
   * nothing while the client excluded correctly, which is exactly the silent
   * disagreement the shared sampler exists to prevent. `anchorWidthM` is the
   * ONE reader of that anchor in this editor, the same one the drawn
   * footprints use.
   *
   * The placeholder edge of an anchor-less location (`NO_ANCHOR_WIDTH_M`) is
   * deliberately NOT substituted: it is a drawing aid, not ground the place
   * covers, and clearing 100 m² of props around a half-configured location
   * would be a statement nobody made.
   *
   * Memoised: `placed` changes with the location list, and re-deriving this on
   * every pan would re-sample every area behind it.
   */
  // Scatter exclusions are POLYGONS in world metres since v6 (the shared
  // sampler ray-casts them; `@anima/scene-render` scatter.ts): the drawn
  // boundary through the ONE § A1.1 pin transform. A location without a
  // boundary has no area and excludes nothing — same rule as the server.
  //
  // TWO SOURCES, ONE LIST (§ A9b, user finding 2026-08-23): next to the drawn
  // location outlines stand the GROUND BOXES of the individually placed world
  // props, turned into the very same footprint shape by the shared package
  // (`propBoxFootprints` — a rotated rectangle as four points, so a prop at an
  // angle keeps exactly the ground it covers). A scatter instance is not
  // "placed" and contributes nothing here; only what an author put down by
  // hand does. The 3D client joins the identical two halves in `ground.ts`.
  /** The prop library's REAL heights by id — what a world prop's sprite is
   *  scaled to (the record's `height_m`, the same number a scatter row's
   *  instances are scaled to). */
  const propHeights = useMemo(() => {
    const out = new Map<string, number>()
    for (const p of propList) if (Number(p.height_m) > 0) out.set(p.id, Number(p.height_m))
    return out
  }, [propList])
  /** "Props from above" for the WORLD PROPS: per placement the mesh URL it
   *  shows (`worldPropModelUrl`, the server's variant rule) and its target
   *  height. Empty below the zoom gate, so nothing is rendered there. */
  const wpSpriteOf = useMemo(() => {
    const out = new Map<string, { url: string; targetHeightM: number }>()
    if (!propSpritesActive) return out
    for (const wp of worldProps) {
      const url = worldPropModelUrl(wp)
      if (!url || wp.building_info) continue // a building is its outline
      out.set(wp.id, { url, targetHeightM: propSpriteTargetH(propHeights.get(wp.prop_id)) })
    }
    return out
  }, [propHeights, propSpritesActive, worldProps])
  const wpSpriteUrls = useMemo(() => [...wpSpriteOf.values()].map((v) => v.url), [wpSpriteOf])
  const wpSprites = usePropSprites(wpSpriteUrls, propSpritesActive)
  const wpSpriteProps = useMemo(() => (propSpritesActive
    ? { of: wpSpriteOf, pictures: wpSprites } : undefined),
  [propSpritesActive, wpSpriteOf, wpSprites])

  const scatterFootprints = useMemo(() => [...placed.flatMap((l) => {
    const local = boundaryLocal(l)
    if (!local || l.pos_x == null || l.pos_z == null) return []
    const yaw = l.yaw_deg ?? 0
    return [{ points: local.map(([lx, lz]) => {
      const p = localToWorld(l.pos_x as number, l.pos_z as number, yaw, lx, lz)
      return [p.x, p.z] as [number, number]
    }) }]
  }), ...propBoxFootprints(wpBoxes)], [placed, wpBoxes])

  /** What the selected area GROWS, checked (finding B17). */
  const selScatter = useMemo(
    () => readScatter(selectedArea?.meta), [selectedArea])

  /** The selected area's WATER numbers, checked (plan "Ein Boden" § 2 G4).
   *  Read for every area, not only the water ones: an area that is not water
   *  simply has none of the keys, and the chip decides what to show. */
  const selWater = useMemo(
    () => readWater(selectedArea?.meta), [selectedArea])

  /** …and the bake's OWN mirror for it (`meta.water_profile`, server output).
   *  It is what the panel reads BACK where the author left an end level open:
   *  the rim median of that end's third, a number nothing on this side may
   *  compute a second time. */
  const selWaterProfile = useMemo(
    () => readWaterProfile(selectedArea?.meta), [selectedArea])

  /** The selected area's own MICRO-RELIEF, checked (§ A16.2). Read for every
   *  area: since 2026-08-23 the two numbers belong to the painted shape and
   *  not to its kind, so any area may carry them. */
  const selRelief = useMemo(
    () => readRelief(selectedArea?.meta), [selectedArea])

  /** WHO LIVES on the selected area, and what it is CALLED (spec § E3.2).
   *  Both read through the same checks every other `meta` key uses. */
  const selNpcSlots = useMemo(
    () => readNpcSlots(selectedArea?.meta), [selectedArea])
  const selAreaLabel = useMemo(
    () => readAreaLabel(selectedArea?.meta), [selectedArea])

  /** From which amplitude that relief outclimbs the walk gate, in metres —
   *  out of the SERVER's own two numbers, never a constant here (§ A16.2). */
  const reliefWarnM = useMemo(
    () => reliefWarnAmpM(maxSlopeDeg, tileStepM), [maxSlopeDeg, tileStepM])

  /**
   * The painted areas the tray lists, TOPMOST FIRST.
   *
   * The canvas hit test can only ever answer with the topmost polygon under
   * the cursor, so an area painted UNDER another one cannot be selected by
   * clicking at all (finding 5). The list is the second way in, and it is
   * ordered the way the map is read — the one drawn last is named first.
   *
   * Filtered to what is on screen, by bounding box, the same viewport filter
   * the roof preload uses: a world with hundreds of areas would otherwise
   * offer a list nobody can find anything in, and "in view" is the one
   * question a user can check by looking. `pane` is {0,0} until the canvas has
   * been measured; there is no visible rectangle then, and an unfiltered list
   * would be a different list for one frame.
   */
  const visibleAreas = useMemo(() => {
    const all = terrain?.areas || []
    if (!pane.w || !pane.h) return []
    const rect = visibleWorldRect(view, pane.w, pane.h)
    return all.filter((a) => areaInRect(a.polygon, rect)).reverse()
  }, [pane, terrain, view])

  /**
   * The height areas the tray lists — the same list, the same filter and the
   * same reason as `visibleAreas`: relief areas overlap too, and the canvas
   * hit test can only ever answer with one of them.
   *
   * Newest first, which is how they are drawn on top of each other, so the one
   * whose numbers the eye reads is the one named first.
   */
  const visibleHeights = useMemo(() => {
    if (!pane.w || !pane.h) return []
    const rect = visibleWorldRect(view, pane.w, pane.h)
    return heightAreas.filter((a) => areaInRect(a.polygon, rect)).reverse()
  }, [heightAreas, pane, view])

  /** Patch one area in the DRAFT — the local list is what this canvas renders,
   *  and re-sorting by layer is what makes "bring forward" visible without a
   *  refetch. */
  const patchAreaLocal = useCallback((id: string, fields: Partial<TerrainArea>) => {
    setTerrain((tp) => (tp
      ? { ...tp, areas: byZ(tp.areas.map((a) => (a.id === id ? { ...a, ...fields } : a))) }
      : tp))
  }, [])

  /** Change one area: patch the draft, remember the whole object for the next
   *  Save. THE ONE write path for every existing area — the ten handlers below
   *  differ only in which field they hand it.
   *
   *  The buffered body is a FULL replace (kind, polygon, z_order, meta), like
   *  the route it ends up in, so every field travels along; one carrying only
   *  the changed field would blank the rest.
   *
   *  That full body is why an area whose kind the catalog no longer knows
   *  cannot be reshaped: the server sanitizer checks `kind` FIRST and rejects
   *  the whole body before it ever looks at the polygon
   *  (`terrain.sanitize_area`), so a batch carrying it would come back with
   *  one refused object and no explanation the author can act on. It is caught
   *  here instead, at the gesture. The surfaces disable themselves as well —
   *  this is the net under them, not the only guard. Changing the kind is
   *  exactly the edit that rescues such an area, so the patch's kind wins. */
  const stageArea = useCallback((area: TerrainArea, patch: Partial<TerrainArea>) => {
    const next: TerrainArea = {
      kind: area.kind, polygon: area.polygon, z_order: area.z_order,
      meta: area.meta || {}, ...patch, id: area.id,
    }
    if (!typeMap[next.kind]) {
      toast(noKindMsg(), 'error')
      return
    }
    patchAreaLocal(area.id, next)
    updPendTerrain((buf) => queueUpsert(buf, area.id, next,
      stampsTerrainRef.current[area.id] || '',
      area.id.startsWith(TEMP_PREFIX) ? area.id : ''))
  }, [noKindMsg, patchAreaLocal, toast, typeMap, updPendTerrain])

  /** Draw a NEW area into the draft and select it. It carries a temp id until
   *  the next Save mints the real one (see the module docstring). */
  const stageNewArea = useCallback((kind: string,
    polygon: Array<[number, number]>, meta?: TerrainMeta) => {
    const id = nextTempId()
    const area: TerrainArea = { id, kind, polygon, z_order: 0, meta: meta || {} }
    setTerrain((tp) => (tp ? { ...tp, areas: byZ([...tp.areas, area]) } : tp))
    updPendTerrain((buf) => queueUpsert(buf, id, area, '', id))
    return id
  }, [nextTempId, updPendTerrain])

  // ── Height writes (§ A16) ────────────────────────────────────────────────
  // The very same three functions for the relief, and they stand here rather
  // than next to the height chip because the DRAW gesture below needs them.

  /** Patch one height area in the draft. */
  const patchHeightLocal = useCallback((id: string, fields: Partial<HeightArea>) => {
    setHeightAreas((as) => as.map((a) => (a.id === id ? { ...a, ...fields } : a)))
  }, [])

  /** Change one height area: patch the draft, remember the whole object. A
   *  FULL replace like its terrain twin, for the same reason. */
  const stageHeight = useCallback((area: HeightArea, patch: Partial<HeightArea>) => {
    const next: HeightArea = {
      polygon: area.polygon, height_m: area.height_m,
      falloff_m: area.falloff_m, meta: area.meta || {}, ...patch, id: area.id,
    }
    patchHeightLocal(area.id, next)
    updPendHeight((buf) => queueUpsert(buf, area.id, next,
      stampsHeightRef.current[area.id] || '',
      area.id.startsWith(TEMP_PREFIX) ? area.id : ''))
  }, [patchHeightLocal, updPendHeight])

  /** Draw a NEW height area into the draft; the id is minted at the Save. */
  const stageNewHeightArea = useCallback((polygon: Array<[number, number]>,
    heightM: number, falloffM: number) => {
    const id = nextTempId()
    const area: HeightArea = {
      id, polygon, height_m: heightM, falloff_m: falloffM, meta: {},
    }
    setHeightAreas((as) => [...as, area])
    updPendHeight((buf) => queueUpsert(buf, id, area, '', id))
    return id
  }, [nextTempId, updPendHeight])

  /**
   * A centre line plus a width becomes the polygon that will be stored — or
   * nothing, with a sentence saying which of the three ways it failed.
   *
   * The checks are on the GENERATED polygon, never on the click count: a
   * mitered join costs 2 points but a bevelled one costs 4, so a bendy line can
   * multiply its centre points by four (`4n − 4` worst case) and blow through
   * the server's `MAX_POINTS` limit that the decoration's own budget
   * (`MAX_DECORATED_POINTS`, a bound on the MITRED case only) looks safely
   * under.
   *
   * The area floor is `widthM²/100` — a hundredth of the smallest honest
   * ribbon, the square of one width. What it catches is the blob: two clicks
   * less than a hundredth of a width apart, which is a dab of paint and not a
   * line (0.3 m at width 50 gives 15 m², under the 25 m² floor). What it does
   * NOT catch, measured and not assumed, is a line retraced back over itself:
   * `[(0,0),(10,0),(0,0)]` at width 4 produces the corridor walked TWICE, 80 m²
   * of shoelace — while even-odd, the rule the engine answers point queries
   * with, calls its middle OUTSIDE. That is not a hole in the floor, it is the
   * self-overlap rule this tool accepts everywhere (the same thing happens
   * inside any hairpin, deliberately, so that render and query agree). No
   * cheap test separates the two, and the one that would — probing the centre
   * line against the ring — rejects the legitimate hairpin as well.
   */
  const strokePolygon = useCallback((pts: Array<[number, number]>,
    widthM: number): Array<[number, number]> | null => {
    const poly = strokeToPolygon(pts, widthM)
    if (!poly) {
      toast(t('This line is too short to become an area'), 'error')
      return null
    }
    if (poly.length > MAX_POINTS) {
      toast(t('This line makes {n} outline points, more than the {max} allowed — use fewer or gentler bends')
        .replace('{n}', String(poly.length)).replace('{max}', String(MAX_POINTS)), 'error')
      return null
    }
    if (polygonArea(poly) < (widthM * widthM) / 100) {
      toast(t('This line covers too little ground for its width — set the points further apart, or make it narrower'), 'error')
      return null
    }
    return poly
  }, [t, toast])

  /**
   * Close the running ring into a new area of the DRAFT.
   *
   * Nothing leaves the browser here any more, so the ring is simply dropped:
   * there is no round trip a connection blip could interrupt, no in-flight
   * flag keeping a second click from posting the same area twice, and no way
   * to lose a dozen deliberate clicks to an expired session. The area exists
   * from this moment on and goes out with the next Save.
   */
  const commitDraft = useCallback((pts: Array<[number, number]>) => {
    if (pts.length < MIN_POINTS) {
      toast(t('An area needs at least {n} points').replace('{n}', String(MIN_POINTS)), 'error')
      return
    }
    if (!paintKind) { toast(noKindMsg(), 'error'); return }
    stageNewArea(paintKind, pts)
    setDraft([])
    setDraftCursor(null)
  }, [noKindMsg, paintKind, stageNewArea, t, toast])

  /**
   * Close the running ring into a new HEIGHT area (§ A16).
   *
   * The same rules the terrain draft follows — nothing leaves the browser, the
   * ring simply becomes an area — with the two numbers of the toolbar instead
   * of a kind. The new area is SELECTED afterwards and the mode switches to
   * picking: the height and the ramp are what one edits next, and the chip is
   * where they live.
   *
   * WHAT THE GRID STEP DOES is only reported at the Save now (the batch
   * re-rasters once, and answers the step the world has afterwards): a ring
   * drawn far out coarsens the relief everywhere, and that sentence is worth
   * one toast per save rather than one per drawn ring.
   */
  const commitHeightDraft = useCallback((pts: Array<[number, number]>) => {
    if (pts.length < MIN_POINTS) {
      toast(t('An area needs at least {n} points').replace('{n}', String(MIN_POINTS)), 'error')
      return
    }
    setDraft([])
    setDraftCursor(null)
    setSelHeight(stageNewHeightArea(pts, newHeightM, newFalloffM))
    setHeightTool('select')
  }, [newFalloffM, newHeightM, stageNewHeightArea, t, toast])

  /** The recipe the toolbar currently arms — the clicked line plus everything
   *  set next to the Line button. ONE place builds it, so the three ways of
   *  finishing a line (button, Enter, double-click) cannot arm three different
   *  things. */
  const draftStroke = useCallback((pts: Array<[number, number]>): TerrainStroke => ({
    points: pts, width_m: strokeWidthM, style: strokeStyle,
    spacing_m: strokeSpacingM, amplitude_m: strokeAmplitudeM,
  }), [strokeAmplitudeM, strokeSpacingM, strokeStyle, strokeWidthM])

  /** Finish the running centre line into a new area — same rules as
   *  `commitDraft`, plus the recipe: the clicked line, its width and its style
   *  travel along in `meta.stroke`, so the area can be dragged back into shape
   *  later and regenerates the very same outline when it is. */
  const commitStroke = useCallback((recipe: TerrainStroke) => {
    if (recipe.points.length < MIN_STROKE_POINTS) {
      toast(t('A line needs at least {n} points')
        .replace('{n}', String(MIN_STROKE_POINTS)), 'error')
      return
    }
    const poly = strokePolygon(strokeLine(recipe), recipe.width_m)
    if (!poly) return
    if (!paintKind) { toast(noKindMsg(), 'error'); return }
    stageNewArea(paintKind, poly, { stroke: storedStroke(recipe) })
    setDraft([])
    setDraftCursor(null)
  }, [noKindMsg, paintKind, stageNewArea, strokePolygon, t, toast])

  /** What the Close/Finish button does — which depends on what is being drawn
   *  and on nothing else. */
  const closeDraft = useCallback(() => {
    if (mode === 'heights') commitHeightDraft(draft)
    else if (paintShape === 'line') commitStroke(draftStroke(draft))
    else commitDraft(draft)
  }, [commitDraft, commitHeightDraft, commitStroke, draft, draftStroke, mode,
    paintShape])

  /** One click while drawing: close the ring, or drop another vertex.
   *
   *  ONE gesture for both data sets — the ground and the relief are drawn with
   *  the same clicks, the same close tolerance and the same limits; only what
   *  the closed ring BECOMES differs. */
  const addDraftPoint = useCallback((wx: number, wz: number) => {
    const heights = modeRef.current === 'heights'
    if (!heights && !paintKind) { toast(noKindMsg(), 'error'); return }
    const x = r2(wx)
    const z = r2(wz)
    if (!inRange(x, z)) {
      toast(t('That point lies outside the world (±{n} m)')
        .replace('{n}', String(MAX_COORD)), 'error')
      return
    }
    const cur = draftRef.current
    const line = !heights && paintShape === 'line'
    // Closing is a click ON the first vertex, measured in PIXELS: the ring must
    // be equally easy to close at every zoom, and a metre tolerance would be
    // unreachable when zoomed out and hair-trigger when zoomed in. A LINE has
    // no such click — it is open, so coming back to its start is a legitimate
    // move and must stay one.
    if (!line && cur.length >= MIN_POINTS) {
      const tolM = CLOSE_TOL_PX / view.pxPerM
      if (Math.hypot(x - cur[0][0], z - cur[0][1]) <= tolM) {
        if (heights) commitHeightDraft(cur)
        else commitDraft(cur)
        return
      }
    }
    const cap = line ? MAX_STROKE_POINTS : MAX_DRAFT_POINTS
    if (cur.length >= cap) {
      toast((line
        ? t('A line holds at most {n} points')
        : t('An area holds at most {n} points')).replace('{n}', String(cap)), 'error')
      return
    }
    setDraft([...cur, [x, z]])
  }, [commitDraft, commitHeightDraft, noKindMsg, paintKind, paintShape, t,
    toast, view.pxPerM])

  /** Write a changed centre line (or width): regenerate the polygon and send
   *  BOTH. Polygon and recipe never travel apart — an area whose `meta.stroke`
   *  no longer produces its own outline would put the handles somewhere the
   *  shape is not. A regeneration that fails the checks writes nothing, and
   *  the area keeps the shape it had. */
  const putStroke = useCallback((a: TerrainArea, recipe: TerrainStroke) => {
    const poly = strokePolygon(strokeLine(recipe), recipe.width_m)
    if (!poly) return
    const meta: TerrainMeta = { ...a.meta, stroke: storedStroke(recipe) }
    stageArea(a, { polygon: poly, meta })
  }, [stageArea, strokePolygon])

  // The three point handlers below work on the CENTRE LINE of a stroke area
  // and on the POLYGON of every other one — same gestures, same indices, two
  // different lists. The layer hangs its handles on whichever it was given.

  /**
   * Enter finishes a line.
   *
   * It cannot ride along on the Escape handler: that one is bound ONCE for the
   * lifetime of the tab and reads everything through refs, while this key is
   * live for exactly one gesture and has to see the draft it is finishing. It
   * keeps out of the way of an open dialog and of every text field — the width
   * next to it is committed with the very same key.
   */
  useEffect(() => {
    if (mode !== 'paint' || paintShape !== 'line') return
    if (draft.length < MIN_STROKE_POINTS) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Enter') return
      const tag = document.activeElement?.tagName || ''
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      e.preventDefault()
      commitStroke(draftStroke(draft))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [commitStroke, draft, draftStroke, mode, paintShape])

  /**
   * Double-click finishes a line too — and has to undo half of itself first.
   *
   * The canvas knows only single clicks (it turns a press without travel into
   * one, on `pointerup`), so both presses of a double-click have already
   * dropped a point by the time `dblclick` arrives. The browser fires that
   * event only for two presses close together, so a trailing point within
   * `DBLCLICK_MERGE_PX` of its predecessor IS the second press and goes again;
   * a point further away was meant and stays. Never below two points.
   */
  const finishLineByDoubleClick = useCallback(() => {
    if (modeRef.current !== 'paint' || paintShape !== 'line') return
    const cur = draftRef.current
    if (cur.length < MIN_STROKE_POINTS) return
    const pts = [...cur]
    if (pts.length > MIN_STROKE_POINTS) {
      const [ax, az] = pts[pts.length - 2]
      const [bx, bz] = pts[pts.length - 1]
      if (Math.hypot(ax - bx, az - bz) * view.pxPerM <= DBLCLICK_MERGE_PX) pts.pop()
    }
    commitStroke(draftStroke(pts))
  }, [commitStroke, draftStroke, paintShape, view.pxPerM])

  const moveVertex = useCallback((i: number, x: number, z: number) => {
    const a = selectedArea
    if (!a) return
    if (!inRange(x, z)) {
      // Nothing was patched locally yet, so refusing is the whole undo — the
      // layer's drag preview ended with the pointer that raised this.
      toast(t('That point lies outside the world (±{n} m)')
        .replace('{n}', String(MAX_COORD)), 'error')
      return
    }
    if (selStroke) {
      if (i < 0 || i >= selStroke.points.length) return
      putStroke(a, { ...selStroke, points: selStroke.points.map(
        (p, k) => (k === i ? [x, z] as [number, number] : p)) })
      return
    }
    if (i < 0 || i >= a.polygon.length) return
    const poly = a.polygon.map((p, k) => (k === i ? [x, z] as [number, number] : p))
    stageArea(a, { polygon: poly })
  }, [putStroke, selStroke, selectedArea, stageArea, t, toast])

  const deleteVertex = useCallback((i: number) => {
    const a = selectedArea
    if (!a) return
    if (selStroke) {
      if (i < 0 || i >= selStroke.points.length) return
      if (selStroke.points.length <= MIN_STROKE_POINTS) {
        toast(t('A line needs at least {n} points')
          .replace('{n}', String(MIN_STROKE_POINTS)), 'error')
        return
      }
      putStroke(a, { ...selStroke, points: selStroke.points.filter((_, k) => k !== i) })
      return
    }
    if (i < 0 || i >= a.polygon.length) return
    if (a.polygon.length <= MIN_POINTS) {
      toast(t('An area needs at least {n} points').replace('{n}', String(MIN_POINTS)), 'error')
      return
    }
    const poly = a.polygon.filter((_, k) => k !== i)
    stageArea(a, { polygon: poly })
  }, [putStroke, selStroke, selectedArea, stageArea, t, toast])

  const insertVertex = useCallback((i: number, x: number, z: number) => {
    const a = selectedArea
    if (!a) return
    if (selStroke) {
      if (selStroke.points.length >= MAX_STROKE_POINTS) {
        toast(t('A line holds at most {n} points')
          .replace('{n}', String(MAX_STROKE_POINTS)), 'error')
        return
      }
      const pts = [...selStroke.points]
      pts.splice(i, 0, [x, z])
      putStroke(a, { ...selStroke, points: pts })
      return
    }
    if (a.polygon.length >= MAX_POINTS) {
      toast(t('An area holds at most {n} points').replace('{n}', String(MAX_POINTS)), 'error')
      return
    }
    const poly = [...a.polygon]
    poly.splice(i, 0, [x, z])
    stageArea(a, { polygon: poly })
  }, [putStroke, selStroke, selectedArea, stageArea, t, toast])

  /** A new width for the selected stroke — same line, wider ribbon. */
  const setStrokeAreaWidth = useCallback((widthM: number) => {
    const a = selectedArea
    if (!a || !selStroke || widthM === selStroke.width_m) return
    putStroke(a, { ...selStroke, width_m: widthM })
  }, [putStroke, selStroke, selectedArea])

  /** New rows along the selected stroke (§ A9 addendum 2026-09-09) — the
   *  recipe is rewritten whole, like a width change, so polygon and recipe
   *  keep travelling together. */
  const setStrokeAreaAlong = useCallback((entries: TerrainAlongEntry[]) => {
    const a = selectedArea
    if (!a || !selStroke) return
    const next: TerrainStroke = { ...selStroke }
    if (entries.length) next.along = entries
    else delete next.along
    putStroke(a, next)
  }, [putStroke, selStroke, selectedArea])

  /** Drop the recipe, keep the shape. The polygon is already the truth, so
   *  nothing about the area changes on the map — it simply stops being edited
   *  by a line and hands its outline to the point editor. There is no way
   *  back: a polygon cannot be reduced to the line that once made it. */
  const convertToArea = useCallback(() => {
    const a = selectedArea
    if (!a || !selStroke) return
    const meta: TerrainMeta = { ...a.meta }
    delete meta.stroke
    stageArea(a, { meta })
  }, [selStroke, selectedArea, stageArea])

  /** What this area grows (finding B17). `meta` is a full replace like every
   *  other area write, so the rest of it travels along — and an empty list
   *  DROPS the key rather than storing "grows nothing" as a fact. */
  const setAreaScatter = useCallback((entries: TerrainScatterEntry[]) => {
    const a = selectedArea
    if (!a) return
    const meta: TerrainMeta = { ...a.meta }
    if (entries.length) meta.scatter = entries
    else delete meta.scatter
    stageArea(a, { meta })
  }, [selectedArea, stageArea])

  /**
   * The NUMBERS an area authors about its own ground — one writer for two
   * panels, because it is one rule.
   *
   * WATER (§ A16.3, W1): its mirror, how deep the bed is carved under it, how
   * far the shore ramps back up, which way it FLOWS and what the bake paints
   * as its bed. RELIEF (§ A16.2, per area since 2026-08-23): how high and how
   * wide the random small hills over it stand.
   *
   * They ride in `meta` like the scatter list, so the same rule holds: the
   * write is a full replace, the rest of `meta` travels along, and an
   * `undefined` in the patch DELETES the key instead of storing a zero. That
   * is what hands a field back — the rim median for the level, the KIND's own
   * numbers for depth and ramp, still water for the flow, the bare world for
   * the bed, flat ground for a missing amplitude and the server's 32 m for a
   * missing wave.
   */
  const setAreaMeta = useCallback((
    patch: Partial<TerrainWater & TerrainRelief>,
  ) => {
    const a = selectedArea
    if (!a) return
    const meta: TerrainMeta = { ...a.meta }
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined) delete meta[key]
      else meta[key] = value
    }
    stageArea(a, { meta })
  }, [selectedArea, stageArea])

  /** WHO LIVES HERE and what the area is CALLED (spec § E3.2). Same rule as
   *  the scatter: `meta` is a full replace, so the rest of it travels along,
   *  and an empty list / an empty name DROPS its key instead of storing "" as
   *  a fact — an area with neither is an ordinary painted shape again. */
  const setAreaNpcSlots = useCallback((slots: NpcSlot[]) => {
    const a = selectedArea
    if (!a) return
    const meta: TerrainMeta = { ...a.meta }
    if (slots.length) meta.npc_slots = slots
    else delete meta.npc_slots
    stageArea(a, { meta })
  }, [selectedArea, stageArea])

  const setAreaLabel = useCallback((label: string) => {
    const a = selectedArea
    if (!a) return
    const meta: TerrainMeta = { ...a.meta }
    if (label) meta.label = label
    else delete meta.label
    stageArea(a, { meta })
  }, [selectedArea, stageArea])

  const setAreaKind = useCallback((kind: string) => {
    const a = selectedArea
    if (!a || a.kind === kind) return
    // `applies_inside_places` belongs to an OVERLAY kind only — the server
    // refuses the key on any other, so a switch to a ground kind drops it.
    if ('applies_inside_places' in (a.meta || {}) && !isOverlay(typeMap[kind])) {
      const meta: TerrainMeta = { ...a.meta }
      delete meta.applies_inside_places
      stageArea(a, { kind, meta })
      return
    }
    stageArea(a, { kind })
  }, [selectedArea, stageArea, typeMap])

  /** The area's own `applies_inside_places` (Harte Grenzen): `undefined`
   *  DROPS the key and hands the decision back to the kind. */
  const setAreaInsidePlaces = useCallback((value: boolean | undefined) => {
    const a = selectedArea
    if (!a) return
    const meta: TerrainMeta = { ...a.meta }
    if (value === undefined) delete meta.applies_inside_places
    else meta.applies_inside_places = value
    stageArea(a, { meta })
  }, [selectedArea, stageArea])

  /** "Bring forward" / "send back" is one layer, not a jump to the top: the
   *  areas around it keep their order relative to each other. */
  const bumpAreaZ = useCallback((delta: number) => {
    const a = selectedArea
    if (!a) return
    const z = Math.min(MAX_Z_ORDER, Math.max(-MAX_Z_ORDER, (a.z_order || 0) + delta))
    if (z === a.z_order) return
    stageArea(a, { z_order: z })
  }, [selectedArea, stageArea])

  /** Erase the selected area — a DRAFT change like every other one, which is
   *  why it needs no confirmation dialog of its own any more: Discard is the
   *  way back from it, together with everything else that is unsaved. An area
   *  that was only ever local simply leaves the buffer again
   *  (`pendingBuffer.queueDelete`). */
  const deleteArea = useCallback(() => {
    const a = selectedArea
    if (!a) return
    setSelArea('')
    setTerrain((tp) => (tp
      ? { ...tp, areas: tp.areas.filter((x) => x.id !== a.id) } : tp))
    updPendTerrain((buf) => queueDelete(buf, a.id, a,
      stampsTerrainRef.current[a.id] || ''))
  }, [selectedArea, updPendTerrain])

  // ── The relief chip's handlers (§ A16) ──────────────────────────────────
  // The three writers themselves live further up, next to the terrain ones —
  // the draw gesture needs them before this point.

  const selectedHeight = useMemo(
    () => heightAreas.find((a) => a.id === selHeight) || null,
    [heightAreas, selHeight],
  )

  const setHeightValue = useCallback((m: number) => {
    const a = selectedHeight
    if (!a || a.height_m === m) return
    stageHeight(a, { height_m: m })
  }, [selectedHeight, stageHeight])

  const setFalloffValue = useCallback((m: number) => {
    const a = selectedHeight
    if (!a || a.falloff_m === m) return
    stageHeight(a, { falloff_m: m })
  }, [selectedHeight, stageHeight])

  /** The SHAPE of the selected height area (terrain look stage 2): laid over
   *  its meta in the form the server stores (`withHeightShape`), staged like
   *  every other edit of it. */
  const setHeightShape = useCallback((patch: Partial<HeightShapeMeta>) => {
    const a = selectedHeight
    if (!a) return
    stageHeight(a, { meta: withHeightShape(a.meta, patch) })
  }, [selectedHeight, stageHeight])

  const moveHeightVertex = useCallback((i: number, x: number, z: number) => {
    const a = selectedHeight
    if (!a || i < 0 || i >= a.polygon.length) return
    if (!inRange(x, z)) {
      // Nothing was patched locally yet, so refusing is the whole undo.
      toast(t('That point lies outside the world (±{n} m)')
        .replace('{n}', String(MAX_COORD)), 'error')
      return
    }
    const poly = a.polygon.map((p, k) => (k === i ? [x, z] as [number, number] : p))
    stageHeight(a, { polygon: poly })
  }, [selectedHeight, stageHeight, t, toast])

  const deleteHeightVertex = useCallback((i: number) => {
    const a = selectedHeight
    if (!a || i < 0 || i >= a.polygon.length) return
    if (a.polygon.length <= MIN_POINTS) {
      toast(t('An area needs at least {n} points').replace('{n}', String(MIN_POINTS)), 'error')
      return
    }
    const poly = a.polygon.filter((_, k) => k !== i)
    stageHeight(a, { polygon: poly })
  }, [selectedHeight, stageHeight, t, toast])

  const insertHeightVertex = useCallback((i: number, x: number, z: number) => {
    const a = selectedHeight
    if (!a) return
    if (a.polygon.length >= MAX_POINTS) {
      toast(t('An area holds at most {n} points').replace('{n}', String(MAX_POINTS)), 'error')
      return
    }
    const poly = [...a.polygon]
    poly.splice(i, 0, [x, z])
    stageHeight(a, { polygon: poly })
  }, [selectedHeight, stageHeight, t, toast])

  /** Erase the selected height area — a draft change, undone by Discard. */
  const deleteHeightArea = useCallback(() => {
    const a = selectedHeight
    if (!a) return
    setSelHeight('')
    setHeightAreas((as) => as.filter((x) => x.id !== a.id))
    updPendHeight((buf) => queueDelete(buf, a.id, a,
      stampsHeightRef.current[a.id] || ''))
  }, [selectedHeight, updPendHeight])

  const onBackgroundClick = useCallback((wx: number, wz: number,
                                         e?: { shiftKey: boolean }) => {
    if (ghostRef.current) { void placeGhost(wx, wz); return }
    // Shift = free-hand, the tab's universal modifier (`PolygonHandles`).
    if (armedPropRef.current) {
      placeWorldProp(wx, wz, !!e?.shiftKey)
      return
    }
    const m = modeRef.current
    if (m === 'borders') { hbRef.current.mapClick(wx, wz, pxPerMRef.current); return }
    if (m === 'railways') { railRef.current.mapClick(wx, wz); return }
    if (m === 'flights') { airRef.current.mapClick(wx, wz); return }
    if (m === 'paint') { addDraftPoint(wx, wz); return }
    // A prop is a POINT, so there is nothing to hit-test here: the markers
    // carry their own handlers, and a click on the ground means "nothing".
    if (m === 'props') { setSelWp(''); return }
    if (m === 'heights') {
      if (heightToolRef.current === 'draw') { addDraftPoint(wx, wz); return }
      // Picking: the LAST area containing the point wins, the same
      // walk-from-the-end rule the terrain uses. Height areas carry no layer,
      // so "the last one drawn" is simply the most recent statement about that
      // ground — and it is the one the outline on top belongs to.
      const list = heightAreasRef.current
      for (let i = list.length - 1; i >= 0; i--) {
        if (pointInPolygon(wx, wz, list[i].polygon)) { setSelHeight(list[i].id); return }
      }
      setSelHeight('')
      return
    }
    if (m === 'edit-area') {
      // The list arrives bottom-to-top, so the TOPMOST area under the cursor
      // is the last one that contains the point — walk it from the end.
      const areas = areasRef.current
      for (let i = areas.length - 1; i >= 0; i--) {
        if (pointInPolygon(wx, wz, areas[i].polygon)) { setSelArea(areas[i].id); return }
      }
      setSelArea('')
      return
    }
    setSelId('')
  }, [addDraftPoint, placeGhost, placeWorldProp])

  /** Picking an area from the tray list. From the paint mode it also switches
   *  to `edit-area`: that is the mode the chip and the handles belong to, and
   *  a selection that shows neither would be a click without an answer. */
  const pickListedArea = useCallback((id: string) => {
    if (modeRef.current === 'paint') switchMode('edit-area')
    setSelArea(id)
  }, [switchMode])

  /** The same for the relief list: from the drawing gesture it switches to
   *  Select, because that is where the chip and the handles live. Switching
   *  the sub-tool drops the selection, so the id is set afterwards. */
  const pickListedHeight = useCallback((id: string) => {
    if (heightToolRef.current === 'draw') switchHeightTool('select')
    setSelHeight(id)
  }, [switchHeightTool])

  /** Arming a tray entry is a location gesture — it takes the canvas back to
   *  the location mode instead of leaving a ghost that the next click, meant
   *  for the ground, would place by accident. For the same reason it brings
   *  the locations BACK into view: placing an invisible square, next to
   *  invisible neighbours, is a gesture nobody can aim. */
  const armGhost = useCallback((loc: EditorLocation) => {
    switchMode('select')
    setLocsOn(true)
    const anchor = anchorWidthM(loc)
    setGhost({
      id: loc.id, name: loc.name,
      widthM: anchor ?? NO_ANCHOR_WIDTH_M, anchored: anchor != null,
      // A location that ALREADY carries an outline is previewed as that
      // outline — the click places exactly this shape, and a square ghost
      // over a long polygon promises ground the place does not cover. Only a
      // boundary-less entry keeps the square: there the square IS what the
      // seed will write.
      boundary: boundaryLocal(loc) || undefined,
      yawDeg: typeof loc.yaw_deg === 'number' && Number.isFinite(loc.yaw_deg)
        ? loc.yaw_deg : 0,
    })
    setGhostPt(null)
  }, [switchMode])

  /** Open the location in the World tab. */
  const editLocation = useCallback((loc: EditorLocation) => {
    sessionStorage.setItem('ga:world:select',
      JSON.stringify({ kind: 'location', locationId: loc.id }))
    window.location.hash = '#/world'
  }, [])

  // ── Render ───────────────────────────────────────────────────────────────

  if (locations == null) {
    return <div className="ga-empty">{t('Loading…')}</div>
  }

  // The switch is on but the zoom is under the budget gate — say so on the
  // switch itself, or the empty squares read as "there are no models".
  const roofsZoomedOut = roofOn && view.pxPerM < ROOF_MIN_PX_PER_M
  // The same sentence for the rooms, with the other floor (see
  // ROOMS_MIN_PX_PER_M) — and the fallback that goes with it: too far out,
  // the footprints carry nothing but their outline.
  const roomsZoomedOut = locView === 'rooms' && view.pxPerM < ROOMS_MIN_PX_PER_M
  const drawnLocView: LocationView | null = roomsZoomedOut ? null : locView

  const selAnchor = selected ? anchorWidthM(selected) : null

  // The unpainted ground: the default kind's colour, and nothing at all until
  // both the payload and the catalog have answered.
  const groundColor = typeMap[terrain?.default_kind || '']?.color || ''
  // The same kind, named for the hint: the catalog's name, the bare kind when
  // the catalog does not know it, and nothing at all before the payload has
  // answered — the sentence then says less rather than something invented.
  const defaultKindName = terrain?.default_kind
    ? (typeMap[terrain.default_kind]?.name || terrain.default_kind)
    : ''
  // An area the catalog cannot name is selectable but not reshapeable — see
  // `stageArea`. The chip says so; here the handles simply stay away.
  const selAreaEditable = !!(selectedArea && typeMap[selectedArea.kind])
  // Will the next click close the ring? The same pixel tolerance the click
  // handler uses — the highlight must not promise a close that will not happen,
  // and a LINE never closes at all.
  const paintingLine = mode === 'paint' && paintShape === 'line'
  const draftWillClose = !paintingLine && !!(draftCursor && draft.length >= MIN_POINTS
    && Math.hypot(draftCursor.x - draft[0][0], draftCursor.z - draft[0][1])
      <= CLOSE_TOL_PX / view.pxPerM)

  // The two GROUND modes. In them the painted areas move ABOVE the location
  // footprints: a footprint carrying an opaque roof snapshot swallowed the
  // 45 % fills underneath it — and with them the running draft, which made
  // painting inside a place a blind gesture (finding 4). The unpainted ground
  // stays at the very bottom: it is a full-canvas wash, and putting THAT on
  // top would grey out exactly the roof view that painting along a building's
  // outline needs.
  const groundMode = mode === 'paint' || mode === 'edit-area'
  // The hard borders layer: on by default when the world has any, always on
  // with the Borders tool in hand; an explicit switch wins otherwise.
  const blk = terrain?.blockers
  const hasBlockers = !!blk && (blk.boxes.length > 0 || blk.barriers.length > 0
    || !!blk.walk_bounds)
  const bordersOn = bordersChoice ?? hasBlockers
  const bordersShown = mode === 'borders' || bordersOn

  // The two-step toolbar, derived from the one canvas mode: WHAT is being
  // edited, and whether a click draws or picks. Nothing new is stored for it —
  // see `switchPrimary`/`switchSub`.
  const primary = primaryOf(mode)
  const sub: MapSub = primary === 'location'
    // The location subject has no dependent switch, so this value is never
    // read — it is named rather than fallen into, so nobody has to check
    // which branch of a terrain ternary a location happens to land in.
    ? 'select'
    : primary === 'heights'
      ? (heightTool === 'draw' ? 'new' : 'select')
      : (mode === 'paint' ? 'new' : 'select')

  /** Everything the terrain layer draws, in one place — it is rendered twice
   *  in the ground modes (ground below the locations, paint above them) and
   *  once everywhere else, and two copies of this list would drift. */
  const terrainProps = {
    areas: terrain?.areas || [],
    types: typeMap,
    groundColor,
    editing: mode === 'edit-area',
    editable: selAreaEditable,
    selectedId: selArea,
    centerline: selStroke ? selStroke.points : null,
    centerlineWidthM: selStroke ? selStroke.width_m : 0,
    centerlineDeco: selStroke ? strokeDeco(selStroke) : STRAIGHT_DECO,
    draft,
    draftCursor,
    draftLine: paintingLine,
    draftWidthM: strokeWidthM,
    draftDeco,
    draftColor: typeColor(typeMap, paintKind),
    draftWillClose,
    onVertexMove: moveVertex,
    onVertexDelete: deleteVertex,
    onEdgeInsert: insertVertex,
    scatterPreview: scatterOn,
    footprints: scatterFootprints,
    gameSeconds,
    propSprites: propSpritesActive,
    onPropSpriteBudget: reportPropSpriteBudget,
  }

  const trayEntry = (loc: EditorLocation) => {
    const anchor = anchorWidthM(loc)
    return (
      <button
        key={loc.id}
        type="button"
        className={'ga-map-tray-item' + (ghost && ghost.id === loc.id ? ' armed' : '')}
        onClick={() => armGhost(loc)}
        title={t('Click, then click the map to place it')}
      >
        <span className="ga-map-tray-name">{loc.name}</span>
        <VariantMark mark={markOf(marks, 'place', loc.id)} />
        <span className="ga-map-tray-stamp">
          {anchor ? fmtM(anchor) + ' m' : '?'}
        </span>
      </button>
    )
  }

  return (
    <div className="ga-map-layout">
      <aside className="ga-map-tray">
        {/* The tray answers the SAME question the primary switch does: it
            lists what the current subject can select, and nothing else. The
            location trays under a brush were shelves nobody could reach with
            the tool in hand (user finding 2026-08-13). */}
        {primary === 'terrain' ? (
          <TerrainAreaList areas={visibleAreas} types={typeMap}
            selectedId={selArea} onSelect={pickListedArea} />
        ) : null}
        {primary === 'heights' ? (
          <HeightAreaList areas={visibleHeights} selectedId={selHeight}
            onSelect={pickListedHeight}
            maxSlopeDeg={maxSlopeDeg} maxStepM={maxStepM} />
        ) : null}
        {primary === 'location' ? (
          <div className="ga-map-tray-section">
            <HiddenHere kinds={['place']} />
            <div className="ga-map-tray-title">{t('Unplaced')}</div>
            {unplaced.length === 0 ? (
              <div className="ga-map-tray-empty">{t('None')}</div>
            ) : (
              <div className="ga-map-tray-items">
                {unplaced.map((loc) => trayEntry(loc))}
              </div>
            )}
          </div>
        ) : null}
        {/* The prop library IS the tray of the props subject (§ A9a): pick a
            card, then click the map. The same palette the floor-plan editor
            uses — one picker, one arm contract, no second list to keep in
            step with the library. */}
        {primary === 'props' ? (
          <div className="ga-map-tray-section">
            <HiddenHere kinds={['world_prop', 'world_light']} second />
            <OwnWorldProps worldProps={worldProps} marks={marks} selectedId={selWp}
              onSelect={(wp) => { setSelWp(wp.id); setView((v) => ({ ...v, cx: wp.x, cz: wp.z })) }} />
            <PropsPalette onPick={armProp} armedPropId={armedProp?.id || ''} />
          </div>
        ) : null}
        {primary === 'borders' ? (
          <HardBordersPanel hb={hb} mapDirty={dirtyCount > 0}
            onFocus={(x, z) => setView((v) => ({ ...v, cx: x, cz: z }))} />
        ) : null}
        {primary === 'railways' ? (
          <RailwayPanel rail={rail} onFocus={(x, z) => setView((v) => ({ ...v, cx: x, cz: z }))} />
        ) : null}
        {primary === 'flights' ? (
          <FlightPanel air={air} onFocus={(x, z) => setView((v) => ({ ...v, cx: x, cz: z }))} />
        ) : null}
        {/* What the map DRAWS — the switches that belong to no subject, so
            they stay reachable in every one of them. */}
        <MapDisplayPanel
          open={displayOpen}
          onOpen={setDisplayOpen}
          scatterPreview={scatterOn}
          onScatterPreview={setScatterOn}
          propSprites={propSpritesOn}
          onPropSprites={setPropSpritesOn}
          propSpritesZoomedOut={propSpritesZoomedOut}
          propSpriteBudget={propSpriteBudget}
          locations={locsOn}
          onLocations={toggleLocs}
          roofs={roofOn}
          onRoofs={toggleRoofs}
          contours={contoursOn}
          onContours={setContoursOn}
          roofsZoomedOut={roofsZoomedOut}
          roofMinPxPerM={ROOF_MIN_PX_PER_M}
          borders={bordersOn}
          onBorders={setBordersChoice}
        />
        {/* WHICH of the three pictures a footprint carries. A view like the
            switches in the panel above, so it sits with them in the tray —
            and it is a three-state control rather than two checkboxes because
            the three never combine. */}
        <LocationViewSwitch
          value={locView}
          onChange={setLocationView}
          locationsOn={locsOn}
          roofsZoomedOut={roofsZoomedOut}
          roomsZoomedOut={roomsZoomedOut}
          roofMinPxPerM={ROOF_MIN_PX_PER_M}
          roomsMinPxPerM={ROOMS_MIN_PX_PER_M}
        />
        {primary === 'location' ? (
          <div className="ga-map-tray-hint">
            {t('Click an entry, then click the map to place it. Escape cancels.')}
          </div>
        ) : null}
        {primary === 'props' ? (
          <div className="ga-map-tray-hint">
            {t('Click a prop, then click the map — it stays armed for the next one. Escape cancels. A prop blocks walkers only when its library entry or its placement says so; the Borders tool shows what blocks.')}
          </div>
        ) : null}
      </aside>

      {building ? (
        <BuildingDialog id={building.id} at={building.at} options={building.options}
          onClose={() => setBuilding(null)}
          onSaved={(id) => { setSelWp(id); void reloadWorldProps() }} />
      ) : null}
      <div className="ga-map-main">
        <div className="ga-map-toolbar">
          {/* Reload re-reads the CATALOG too — it is the only way back from a
              failed type fetch, and everything the ground editor can do hangs
              off that one answer. */}
          <button type="button" className="ga-btn ga-btn-sm"
            onClick={() => { void reloadAll() }}>
            ↻ {t('Reload')}
          </button>
          <button type="button" className="ga-btn ga-btn-sm" onClick={fitView}
            disabled={!bounds}>
            {t('Fit view')}
          </button>
          {/* Where every place STANDS, saved and put back — next to Reload
              because it is the same kind of act: it changes no geometry of
              its own, it replaces what the server holds. */}
          <MapLayoutBackup onRestored={() => { void reloadAll() }} />
          {/* THE DRAFT. Both buttons exist only while there IS one: a Save
              that is permanently greyed out teaches nothing about when it
              would do something, and a Discard with nothing to discard is a
              trap. The number is the whole point of the label — it is the
              only place the size of the unsaved work is visible. */}
          {dirtyCount > 0 ? (
            <>
              <button type="button" className="ga-btn ga-btn-sm ga-btn-primary"
                disabled={saving}
                title={t('Write every change of this map in ONE go — one bake instead of one per edit')}
                onClick={() => { void saveDraft() }}>
                {saving
                  ? t('Saving…')
                  : t('Save ({n})').replace('{n}', String(dirtyCount))}
              </button>
              <button type="button"
                className={'ga-btn ga-btn-sm' + (discardArmed ? ' ga-btn-danger' : '')}
                disabled={saving}
                title={t('Throw the unsaved changes away and take what the server has')}
                onClick={() => {
                  if (discardArmed) discardDraft()
                  else setDiscardArmed(true)
                }}>
                {discardArmed
                  ? t('Really discard {n}').replace('{n}', String(dirtyCount))
                  : t('Discard')}
              </button>
              {discardArmed ? (
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => setDiscardArmed(false)}>
                  {t('Cancel')}
                </button>
              ) : null}
              {conflictCount > 0 ? (
                <span className="ga-map-arm warn">
                  {t('{n} changes were refused — somebody else saved them meanwhile. Reload takes the server’s version.')
                    .replace('{n}', String(conflictCount))}
                </span>
              ) : null}
            </>
          ) : null}
          <TerrainToolbar
            mode={mode}
            onPrimary={switchPrimary}
            sub={sub}
            onSub={switchSub}
            types={terrainTypes}
            paintKind={paintKind}
            onPaintKind={setPaintKind}
            shape={paintShape}
            onShape={switchShape}
            widthM={strokeWidthM}
            onWidth={setStrokeWidthM}
            strokeStyle={strokeStyle}
            onStrokeStyle={setStrokeStyle}
            spacingM={strokeSpacingM}
            onSpacingM={setStrokeSpacingM}
            amplitudeM={strokeAmplitudeM}
            onAmplitudeM={setStrokeAmplitudeM}
            cappedSpacingM={cappedSpacingM}
            draftLen={draft.length}
            onCloseDraft={closeDraft}
            onDiscardDraft={() => { setDraft([]); setDraftCursor(null) }}
            areaCount={terrain?.areas.length || 0}
            typesError={typesError}
            heightM={newHeightM}
            onHeightM={setNewHeightM}
            falloffM={newFalloffM}
            onFalloffM={setNewFalloffM}
            heightCount={heightAreas.length}
            maxSlopeDeg={maxSlopeDeg}
            maxStepM={maxStepM}
            gridStepM={heightStepM}
            gridStepDefaultM={heightStepDefaultM}
            propCount={worldProps.length}
            propMax={wpCap.max}
            propWarnAt={wpCap.warnAt}
          />
          {/* Scatter preview, Locations and Building roofs are VIEWS — they
              belong to no subject and changed nothing about the world, so they
              sit in the tray's Display panel instead of between the switches
              that arm a gesture (user finding 2026-08-13). */}
          {mode === 'select' ? (
            <label className="ga-map-toolbar-check"
              title={t('Placing and moving snap the centre onto a {n} m grid')
                .replace('{n}', String(SNAP_M))}>
              <input type="checkbox" checked={snapOn}
                onChange={(e) => setSnapOn(e.target.checked)} />
              {t('Snap {n} m').replace('{n}', String(SNAP_M))}
            </label>
          ) : null}
          {/* The props' own raster. Only in their tool: it is the only
              gesture on this canvas it applies to, and a grid picker offered
              while somebody paints ground would be a knob without an effect
              (§ A9a). */}
          {mode === 'props' ? (
            <>
              <PropGridPicker grid={propGrid} onGrid={setPropGrid} />
              <button type="button" className="ga-btn ga-btn-sm"
                title={t('Put up a building nobody can enter, or a stack of living boxes, in the middle of the view')}
                onClick={() => { void openBuilding('') }}>
                + {t('Building')}
              </button>
              {roughBuildings > 0 ? (
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('These buildings still stand as plain boxes. Blender builds their full hulls in the background.')}
                  onClick={() => { void buildFullHulls() }}>
                  {t('Build {n} full hulls').replace('{n}', String(roughBuildings))}
                </button>
              ) : null}
            </>
          ) : null}
          <span className="ga-map-toolbar-info">
            {t('{n} placed').replace('{n}', String(placed.length))}
          </span>
          {/* The repair button for a world authored before contract v6. It
              only exists while there is something to repair, and it says how
              much — a button that is always there teaches nothing. */}
          {mode === 'select' && missingMedia > 0 ? (
            <button type="button" className="ga-btn ga-btn-sm"
              title={t('These places have no day or night picture, or not their full hull yet. The server renders what is missing in the background; existing pictures stay.')}
              onClick={() => { void buildMissingMedia() }}>
              {t('Render missing media ({n} places)').replace('{n}', String(missingMedia))}
            </button>
          ) : null}
          {mode === 'select' && seedable.length > 0 ? (
            <button type="button" className="ga-btn ga-btn-sm"
              title={t('These locations stand on the map without a drawn outline, so they have no area at all — no ground, no walls, nothing to walk into. This writes each of them the centred square of its old width as a real boundary you can then reshape.')}
              onClick={() => { void seedAllBoundaries() }}>
              ✎ {t('Seed missing boundaries ({n})')
                .replace('{n}', String(seedable.length))}
            </button>
          ) : null}
          {ghost ? (
            <span className={'ga-map-arm' + (ghost.anchored ? '' : ' warn')}>
              {t('Placing “{name}” — click the map').replace('{name}', ghost.name)}
              {ghost.anchored
                ? ' · ' + fmtM(ghost.widthM) + ' m'
                : ' · ' + t('no scale anchor, {n} m placeholder')
                  .replace('{n}', String(NO_ANCHOR_WIDTH_M))}
              <button type="button" className="ga-btn ga-btn-sm"
                onClick={() => { setGhost(null); setGhostPt(null) }}>
                {t('Cancel')}
              </button>
            </span>
          ) : null}
          {armedProp ? (
            <span className={'ga-map-arm'
              + (wpCap.warnAt > 0 && worldProps.length >= wpCap.warnAt ? ' warn' : '')}>
              {t('Placing “{name}” — click the map, again for the next one')
                .replace('{name}', armedProp.name)}
              <button type="button" className="ga-btn ga-btn-sm"
                onClick={() => { setArmedProp(null); setGhostPt(null) }}>
                {t('Cancel')}
              </button>
            </span>
          ) : null}
        </div>

        {/* Only while painting: this is where the layer model turns into a
            decision, and it is the mode whose two gestures need explaining. */}
        {mode === 'paint' ? (
          <TerrainLayerHint defaultKindName={defaultKindName}
            open={helpOpen} onOpen={setHelpOpen} />
        ) : null}

        {/* The double-click that ends a line is caught HERE, on the pane: the
            canvas deals in single clicks only, and it is not this feature's
            business to teach it a second gesture. The handler checks the mode
            itself, so a double-click anywhere else stays inert. */}
        <div className="ga-map-canvas-pane" ref={setPaneEl}
          onDoubleClick={finishLineByDoubleClick}>
          <MapCanvas
            view={view}
            onViewChange={setView}
            onBackgroundClick={onBackgroundClick}
            onPointerWorldMove={onWorldMove}
            cursor={ghost || mode !== 'select' ? 'crosshair' : undefined}
          >
            {/* In a ground mode only the unpainted wash goes here; the painted
                areas and every overlay follow AFTER the placements. */}
            <TerrainLayer {...terrainProps} part={groundMode ? 'ground' : 'all'} />
            {/* The relief. FULL in its own mode — filled, labelled, editable.
                In every other one the "Contours" view draws the same areas as
                subdued outlines: where the ground rises is a question a painted
                path and a placed bench have too, and line work over the terrain
                is not the unreadable second polygon stack a filled copy would
                be. Inert either way outside heights, so the active tool keeps
                every click (see `HeightLayer`). */}
            {mode === 'heights' || contoursOn ? (
              <HeightLayer
                areas={heightAreas}
                subdued={mode !== 'heights'}
                selectedId={selHeight}
                editing={heightTool === 'select'}
                maxSlopeDeg={maxSlopeDeg}
                maxStepM={maxStepM}
                draft={draft}
                draftCursor={draftCursor}
                draftWillClose={draftWillClose}
                onVertexMove={moveHeightVertex}
                onVertexDelete={deleteHeightVertex}
                onEdgeInsert={insertHeightVertex}
              />
            ) : null}
            {/* Outside the location mode the footprints must let clicks
                through: a terrain click has to reach the canvas, which is
                where the point-in-polygon test lives. The layer's own root
                sets no pointer-events when nothing is armed, so it inherits
                this. Switched off entirely it is not rendered at all — hidden
                and inert are the same state, so nothing invisible can be
                clicked, dragged or selected. */}
            {locsOn ? (
              <g pointerEvents={mode === 'select' ? undefined : 'none'}>
                <PlacementLayer
                  locations={placed}
                  marks={markWords.place}
                  selectedId={selId}
                  onSelect={setSelId}
                  onMove={(id, x, z) => { void commitMove(id, x, z) }}
                  snapM={snapOn ? SNAP_M : 0}
                  roofUrl={roofUrl}
                  locView={drawnLocView}
                  surfaceColors={surfaceColors}
                  ghost={ghost}
                  ghostPt={ghostPt}
                  // The handles set their own pointer events, so the wrapping
                  // `none` above does not reach them — the mode has to be
                  // asked directly.
                  boundaryEdit={mode === 'select'}
                  onBoundary={(id, points) => {
                    const loc = locationsRef.current.find((l) => l.id === id)
                    if (loc) void putBoundary(loc, points)
                  }}
                />
              </g>
            ) : null}
            {/* The painted ground, on top of the placements while it is being
                edited — see `groundMode`. The overlays it carries (selection
                outline, centre line, handles, draft) come last inside it, so
                nothing on this canvas covers what the hand is working on. */}
            {groundMode ? (
              <TerrainLayer {...terrainProps} part="paint" />
            ) : null}
            {/* The world props LAST, so a marker stays clickable over a
                footprint and over painted ground. Outside their own mode they
                are inert but visible — a bench is a landmark while a location
                is being placed next to it (§ A9a). */}
            <g pointerEvents={mode === 'props' ? undefined : 'none'}>
              <WorldPropLayer
                worldProps={worldProps}
                marks={markWords.worldProp}
                selectedId={selWp}
                onSelect={setSelWp}
                onMove={(id, x, z) => { commitWorldProp(id, { x, z }) }}
                // The props' OWN raster (never the 10 m location grid), and 0
                // outside the props tool — the layer draws exactly the grid it
                // snaps to, so what is shown and what happens cannot drift.
                snapM={propGridM}
                ghostPt={armedProp ? ghostPt : null}
                // The ground each placement covers, straight from the server
                // (§ A9b) — the same block the scatter preview keeps clear, so
                // the rectangle on the map IS the ground that stays bare. It
                // follows a variant change with the refetch after the Save.
                boxes={wpBoxes}
                // Always on (user 2026-08-25): the footprint is part of the
                // map picture, not a tool overlay — the 6 px rule keeps the
                // overview clean.
                showBoxes
                // "Props from above": the model under the marker instead of
                // the rectangle, once its picture has landed.
                sprites={wpSpriteProps}
              />
            </g>
            <RailwayLayer rail={rail} editable={mode === 'railways'} />
            <FlightLayer air={air} editable={mode === 'flights'} />
            {/* The hard borders over everything — display only, from the
                saved world (`blockers` of /play/terrain), plus the leaks of the
                last enclosure check, which stay until the next check, a
                cleared result or a map save. */}
            {bordersShown || hb.check ? (
              <BlockerLayer
                blockers={bordersShown ? terrain?.blockers : null}
                hideEdge={hb.edgeDraft !== null}
                leaks={hb.check?.leaks}
                start={hb.check?.start ?? null}
              />
            ) : null}
            <EdgeDraftLayer hb={hb} editable={mode === 'borders'} />
          </MapCanvas>

          {selectedArea ? (
            <TerrainAreaChip
              key={selectedArea.id}
              area={selectedArea}
              types={typeMap}
              typeList={terrainTypes}
              typesError={typesError}
              stroke={selStroke}
              scatter={selScatter}
              water={selWater}
              waterProfile={selWaterProfile}
              props={propList}
              scatterColor={scatterColor}
              relief={selRelief}
              reliefWarnAmpM={reliefWarnM}
              label={selAreaLabel}
              npcSlots={selNpcSlots}
              onLabel={setAreaLabel}
              onNpcSlots={setAreaNpcSlots}
              insidePlaces={typeof selectedArea.meta?.applies_inside_places === 'boolean'
                ? selectedArea.meta.applies_inside_places : undefined}
              onInsidePlaces={setAreaInsidePlaces}
              onWater={setAreaMeta}
              onRelief={setAreaMeta}
              onKind={setAreaKind}
              onZOrder={bumpAreaZ}
              onWidth={setStrokeAreaWidth}
              onAlong={setStrokeAreaAlong}
              onScatter={setAreaScatter}
              onConvert={convertToArea}
              onDelete={() => { deleteArea() }}
              onClose={() => setSelArea('')}
            />
          ) : null}

          {selectedHeight ? (
            <HeightAreaChip
              key={selectedHeight.id}
              area={selectedHeight}
              maxSlopeDeg={maxSlopeDeg}
              maxStepM={maxStepM}
              onHeight={setHeightValue}
              onFalloff={setFalloffValue}
              onShape={setHeightShape}
              onDelete={() => { deleteHeightArea() }}
              onClose={() => setSelHeight('')}
            />
          ) : null}

          {/* The world prop chip (§ A9a): point, yaw, lift, variant, delete.
              Everything a placement HAS is editable here — the prop itself is
              not, because swapping it is placing a different prop. */}
          {selectedWp ? (
            <div className="ga-map-chip">
              <div className="ga-map-chip-head">
                <strong>{selectedWp.name || selectedWp.prop_id}</strong>
                <VariantMark mark={markOf(marks, 'world_prop', selectedWp.id)} />
                {selectedWp.missing ? (
                  <span className="ga-map-chip-tag">{t('prop deleted')}</span>
                ) : null}
                <button type="button" className="ga-modal-close"
                  title={t('Clear selection')} onClick={() => setSelWp('')}>×</button>
              </div>
              {selectedWp.missing ? (
                <div className="ga-map-chip-row ga-map-chip-warn">
                  {t('The prop behind this placement is gone — it renders nothing and can only be removed.')}
                </div>
              ) : selectedWp.building_info ? (
                <div className="ga-map-chip-row">
                  <span>{selectedWp.building_info.text}</span>
                  <button type="button" className="ga-btn ga-btn-sm" disabled={dirtyCount > 0}
                    title={dirtyCount > 0 ? t('Save or discard the changes of the map first') : undefined}
                    onClick={() => { void openBuilding(selectedWp.id) }}>
                    {t('Edit building')}
                  </button>
                </div>
              ) : <WorldPropSourceImage wp={selectedWp} />}
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-pos">
                  x {fmtPos(selectedWp.x)} · z {fmtPos(selectedWp.z)}
                </span>
              </div>
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-label">{t('Rotation')}</span>
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Turn left {n}°').replace('{n}', String(YAW_FINE))}
                  onClick={() => { commitWorldProp(selectedWp.id,
                    { yaw_deg: gridYaw((selectedWp.yaw_deg || 0) - YAW_FINE) }) }}>
                  ⟲{YAW_FINE}°
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Turn right {n}°').replace('{n}', String(YAW_FINE))}
                  onClick={() => { commitWorldProp(selectedWp.id,
                    { yaw_deg: gridYaw((selectedWp.yaw_deg || 0) + YAW_FINE) }) }}>
                  ⟳{YAW_FINE}°
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => { commitWorldProp(selectedWp.id,
                    { yaw_deg: gridYaw((selectedWp.yaw_deg || 0) + YAW_QUARTER) }) }}>
                  +{YAW_QUARTER}°
                </button>
                <input className="ga-input ga-map-chip-yaw" type="number" step={1}
                  value={wpYawDraft}
                  onChange={(e) => setWpYawDraft(e.target.value)}
                  onBlur={() => {
                    const v = parseFloat(wpYawDraft)
                    if (Number.isFinite(v)) {
                      commitWorldProp(selectedWp.id, { yaw_deg: gridYaw(v) })
                    } else setWpYawDraft(String(normYaw(selectedWp.yaw_deg || 0)))
                  }}
                  onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
                />
                <span className="ga-map-chip-label">°</span>
              </div>
              <div className="ga-map-chip-row">
                {/* The lift is a knob for a rock that should sit half buried —
                    the GROUND under the point is sampled by the renderer, it
                    is never authored here (§ A9a). */}
                <span className="ga-map-chip-label">{t('Lift')}</span>
                <input className="ga-input ga-map-chip-yaw" type="number" step={0.1}
                  value={wpOffsetDraft}
                  onChange={(e) => setWpOffsetDraft(e.target.value)}
                  onBlur={() => {
                    const v = parseFloat(wpOffsetDraft)
                    if (Number.isFinite(v)) {
                      commitWorldProp(selectedWp.id, { offset_y: v })
                    } else setWpOffsetDraft(String(selectedWp.offset_y || 0))
                  }}
                  onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
                />
                <span className="ga-map-chip-label">m</span>
              </div>
              {/* Which MESH of a multi-variant prop this one shows. "Auto"
                  is the formula of § A9a (the placement id decides) and says
                  which variant it lands on, a number pins it. Out-of-range
                  wraps server-side, so a variant the admin later deletes never
                  hides the prop — and the value below shows that wrap, i.e.
                  the mesh really rendered. A prop with ONE mesh has nothing to
                  choose from and shows no row. The footprint rectangle on the
                  map follows a change with the refetch after the Save: a
                  variant may be its own size. */}
              {(selectedWp.variant_count || 0) > 1 ? (
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-label">{t('Variant')}</span>
                <select className="ga-input"
                  title={t('Auto lets the placement id pick a mesh, so a row of the same prop is not the same mesh twice. A pinned variant may have its own size — the footprint rectangle follows it once the change is saved.')}
                  value={selectedWp.variant == null ? ''
                    : String(wrapVariant(selectedWp.variant,
                                         selectedWp.variant_count || 1))}
                  onChange={(e) => {
                    const raw = e.target.value
                    commitWorldProp(selectedWp.id,
                      { variant: raw === '' ? null : Number(raw) })
                  }}>
                  <option value="">
                    {t('Auto ({v})').replace('{v}',
                      variantLabel(selectedWp, selectedWp.variant_auto || 0, t))}
                  </option>
                  {Array.from({ length: selectedWp.variant_count || 1 },
                    (_, i) => (
                      <option key={i} value={i}>
                        {variantLabel(selectedWp, i, t)}
                      </option>
                    ))}
                </select>
              </div>
              ) : null}
              {/* BLOCKS WALKERS (Harte Grenzen): three states — the library's
                  flag (`null`), or an override per placement. The write is the
                  same full-row upsert as every other chip field, so the value
                  rides along with each later move, turn or lift. */}
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-label">{t('Blocks walkers')}</span>
                <select className="ga-input"
                  title={t('Whether this placement stops walking figures. Library = what the prop page says for every placement of this prop.')}
                  value={selectedWp.blocks === null || selectedWp.blocks === undefined
                    ? '' : selectedWp.blocks ? 'yes' : 'no'}
                  onChange={(e) => {
                    const raw = e.target.value
                    commitWorldProp(selectedWp.id,
                      { blocks: raw === '' ? null : raw === 'yes' })
                  }}>
                  <option value="">
                    {t('library ({v})').replace('{v}', selectedWp.prop_blocks
                      ? t('blocks') : t('does not block'))}
                  </option>
                  <option value="yes">{t('blocks')}</option>
                  <option value="no">{t('does not block')}</option>
                </select>
              </div>
              {/* RAIN SHELTER (Paket 4): the same three states — no drops and a
                  drier ground under this placement while the world rains. */}
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-label">{t('Rain shelter')}</span>
                <select className="ga-input"
                  title={t('Whether no rain falls under this placement and the ground under it stays drier (an awning, a canopy, a bridge). Library = what the prop page says for every placement of this prop.')}
                  value={selectedWp.shelter === null || selectedWp.shelter === undefined
                    ? '' : selectedWp.shelter ? 'yes' : 'no'}
                  onChange={(e) => {
                    const raw = e.target.value
                    commitWorldProp(selectedWp.id,
                      { shelter: raw === '' ? null : raw === 'yes' })
                  }}>
                  <option value="">
                    {t('library ({v})').replace('{v}', selectedWp.prop_shelter
                      ? t('shelters') : t('no shelter'))}
                  </option>
                  <option value="yes">{t('shelters')}</option>
                  <option value="no">{t('no shelter')}</option>
                </select>
              </div>
              {/* MOTION (Paket 6): this one's own fan, swing, steam or blinking. */}
              {!selectedWp.building_info && <SmallMotionForm propId={selectedWp.prop_id}
                value={selectedWp.motion && selectedWp.motion.kind !== 'none' ? selectedWp.motion : null}
                chosen={selectedWp.motion ? 'none' : ''}
                rest={[{ id: '', label: t('library ({v})').replace('{v}', selectedWp.prop_motion_text || t('stands still')) },
                  { id: 'none', label: t('Stands still') }]}
                onChange={(motion) => { commitWorldProp(selectedWp.id, { motion }) }}
                onRest={(id) => { commitWorldProp(selectedWp.id, { motion: id === 'none' ? { kind: 'none' } : null }) }} />}
              <div className="ga-map-chip-actions">
                {/* ONE click, no confirmation — a draft change like every
                    other, undone by Discard in the toolbar. */}
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Remove this placement from the draft')}
                  onClick={() => { removeWorldProp(selectedWp.id) }}>
                  {t('Delete')}
                </button>
              </div>
            </div>
          ) : null}

          {selected ? (
            <div className="ga-map-chip">
              <div className="ga-map-chip-head">
                <strong>{selected.name}</strong>
                <VariantMark mark={markOf(marks, 'place', selected.id)} />
                <button type="button" className="ga-modal-close"
                  title={t('Clear selection')} onClick={() => setSelId('')}>×</button>
              </div>
              <div className="ga-map-chip-row">
                {/* What the location COVERS: the drawn outline, and nothing
                    else since 2026-08-19 — without one it has NO area, not a
                    square. The width next to the point count is derived from
                    the outline's bounding box by the server; it is neither a
                    dial nor a shape of its own. */}
                <span className={selBoundary ? '' : 'ga-map-chip-warn'}>
                  {selBoundary
                    ? (selAnchor
                      ? t('Boundary · {n} points · {w} m wide')
                        .replace('{n}', String(selBoundary.length))
                        .replace('{w}', fmtM(selAnchor))
                      : t('Boundary · {n} points')
                        .replace('{n}', String(selBoundary.length)))
                    : t('No boundary — this location covers no ground yet')}
                </span>
                <span className="ga-map-chip-pos">
                  x {fmtPos(selected.pos_x || 0)} · z {fmtPos(selected.pos_z || 0)}
                </span>
              </div>
              <div className="ga-map-chip-row">
                <span className="ga-map-chip-label">{t('Rotation')}</span>
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Turn left {n}°').replace('{n}', String(YAW_FINE))}
                  onClick={() => { void commitYaw(selected, (selected.yaw_deg || 0) - YAW_FINE) }}>
                  ⟲{YAW_FINE}°
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Turn right {n}°').replace('{n}', String(YAW_FINE))}
                  onClick={() => { void commitYaw(selected, (selected.yaw_deg || 0) + YAW_FINE) }}>
                  ⟳{YAW_FINE}°
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => { void commitYaw(selected, (selected.yaw_deg || 0) - YAW_QUARTER) }}>
                  −{YAW_QUARTER}°
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => { void commitYaw(selected, (selected.yaw_deg || 0) + YAW_QUARTER) }}>
                  +{YAW_QUARTER}°
                </button>
                <input
                  className="ga-input ga-map-chip-yaw"
                  type="number" step={1} value={yawDraft}
                  onChange={(e) => setYawDraft(e.target.value)}
                  onBlur={() => {
                    const v = parseFloat(yawDraft)
                    if (Number.isFinite(v)) void commitYaw(selected, v)
                    else setYawDraft(String(normYaw(selected.yaw_deg || 0)))
                  }}
                  onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
                />
                <span className="ga-map-chip-label">°</span>
              </div>
              {/* WHERE THE "FLATTEN TERRAIN" BOX USED TO SIT (plan "Ein Boden"
                  § 2 G5). Levelling is no longer a handle: a location that
                  draws a built floor stamps its own plateau into the height
                  field, a natural one leaves the relief alone, and WHICH of
                  the two a place is stays the server's classification. So this
                  states the rule instead of asking the editor to re-derive
                  it. */}
              <div className="ga-map-chip-row ga-map-chip-label">
                {t('Ground is levelled automatically under built locations.')}
              </div>
              {/* What the SERVER says about the drawn outline (v6 Nr. 1 +
                  Nr. 9). Warnings, never refusals: a crossing outline and a
                  room hanging over the edge are both things the author has to
                  see, and neither stops anything from being saved. */}
              {shownProblems.map((p, i) => (
                <div key={`${p.kind}-${i}`} className="ga-anchor-banner">
                  <span>⚠ {problemText(p)}</span>
                </div>
              ))}
              <div className="ga-map-chip-actions">
                {/* The v6 conversion for everything that still stands on a
                    square: one click seeds the same centred square as a real
                    outline, and the vertices are dragged from there. */}
                {!selBoundary ? (
                  <button type="button" className="ga-btn ga-btn-sm"
                    title={t('Give this location a drawn outline: a centred square to start from, then drag, add (click an edge) and remove (double-click) its vertices.')}
                    onClick={() => { void seedBoundary(selected) }}>
                    ✎ {t('Draw boundary')}
                  </button>
                ) : null}
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={() => editLocation(selected)}>
                  {t('Edit location')}
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  title={t('Take it off the map — it keeps all its data')}
                  onClick={() => { void unplace(selected) }}>
                  {t('Unplace')}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}
