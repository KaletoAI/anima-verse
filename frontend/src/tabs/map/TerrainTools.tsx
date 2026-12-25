/**
 * TerrainTools — the terrain controls of the map toolbar and the chip of the
 * selected area. Purely presentational, like `PlanToolbar`: every handler and
 * all state live in `MapTab`, these components only decide what is armed,
 * disabled or shown.
 *
 * The modes are exclusive because their clicks mean different things — select
 * a location, drop a vertex, pick an area. A single "click on the map" that
 * guesses from context would be exactly the kind of hidden modality the plan
 * editor already learned to avoid.
 *
 * The user picks them in TWO steps (user finding 2026-08-13): WHAT is being
 * edited (`MapPrimary`: Location / Terrain / Heights), and — under Terrain and
 * Heights, with the same two words in both — WHETHER a click draws a new shape
 * or picks an existing one (`MapSub`: New / Select). Painting and reshaping
 * ground are one subject, not two peers of "Locations", and the pair of
 * gestures is the same question in both subjects.
 *
 * The limits below are the SERVER's (`app/models/terrain.py`), mirrored so a
 * refusal arrives as a sentence in the toolbar instead of a 400 after the
 * user has clicked 257 times. They are a copy, not a second opinion: the
 * server still validates, and any change there must land here too.
 */
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { Field, thumbUrl, thumbWidth } from '@anima/player-ui'
import { SliderInput } from '../../components/SliderInput'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { markOf, useVariantMarks } from '../../lib/variantMarks'
import type { PropRef } from '../../lib/refs'
import { NpcSlotsEditor } from '../world/NpcSlotsEditor'
import type { NpcSlot } from '../world/worldTypes'
import { fmtHeight, heightColor } from './HeightLayer'
import { scatterVariantCount } from './propSpriteMath'
import { minFalloffFor, reliefStepNotice, tooSteep } from './heightMath'
import {
  STROKE_STYLES, flowCompass, formatAreaM2, polygonAreaM2, scatterThinnedPercentText,
  type StrokeStyle,
} from './mapMath'
import { typeColor } from './TerrainLayer'
import {
  FLOW_DIR_MAX_DEG, FLOW_DIR_MIN_DEG, FLOW_SPEED_DEFAULT_M_S,
  FLOW_SPEED_MAX_M_S, FLOW_SPEED_MIN_M_S, RELIEF_AMP_MAX_M, RELIEF_AMP_MIN_M,
  RELIEF_OCTAVES_MAX, RELIEF_WAVE_DEFAULT_M, RELIEF_WAVE_MAX_M, RELIEF_WAVE_MIN_M,
  HEIGHT_SHAPES, MOUNTAIN_ROUGHNESS_DEFAULT, RIDGE_WAVE_DEFAULT_M, RIDGE_WAVE_MAX_M,
  RIDGE_WAVE_MIN_M, readHeightShape,
  ALONG_OFFSET_MAX_M, ALONG_SIDES, ALONG_SPACING_MAX_M, ALONG_SPACING_MIN_M,
  MAX_ALONG_ENTRIES, NEW_ALONG_ENTRY, SCATTER_PAYLOAD_KEYS,
  SCATTER_YAW_MODES, SHORE_RAMP_MAX_M, SHORE_RAMP_MIN_M,
  WATER_DEPTH_MAX_M, WATER_DEPTH_MIN_M, isWaterKind, waterKindDefaults,
  BARRIER_MIN_WIDTH_M, isBarrierKind, isOverlay, overlayInsidePlaces,
} from './mapTypes'
import type {
  AlongSide, FlowAlong, HeightArea, HeightShape, HeightShapeMeta, ScatterPlaceMode, ScatterSidesMode, ScatterYawMode,
  TerrainAlongEntry, TerrainArea, TerrainRelief, TerrainScatterEntry,
  TerrainStroke, TerrainType, TerrainWater, TerrainWaterProfile,
} from './mapTypes'

/**
 * What a click on the map does. `select` is the location editor of Task 3;
 * `heights` edits the world RELIEF (§ A16) and has a sub-tool of its own
 * (`HeightTool`), the way `paint` has a shape.
 *
 * This stays the ONE state the canvas, the layer order and the hit tests read.
 * The two-step toolbar is a view of it: `paint` and `edit-area` are the two
 * halves of the Terrain subject, and `heights` splits along `HeightTool`
 * instead. Nothing about a click changed when the buttons were regrouped.
 */
export type TerrainMode = 'select' | 'paint' | 'edit-area' | 'heights' | 'props' | 'borders' | 'railways' | 'flights'

/** WHAT the toolbar is editing — the primary switch. */
export type MapPrimary = 'location' | 'terrain' | 'heights' | 'props' | 'borders' | 'railways' | 'flights'

/** WHETHER a click draws a new shape or picks an existing one. The dependent
 *  switch of Terrain and Heights, worded identically in both. */
export type MapSub = 'new' | 'select'

/** The subject a canvas mode belongs to. The toolbar, the tray lists and the
 *  layer order all ask this question, so it is answered in one place. */
export function primaryOf(mode: TerrainMode): MapPrimary {
  if (mode === 'heights') return 'heights'
  if (mode === 'props') return 'props'
  if (mode === 'borders') return 'borders'
  if (mode === 'railways') return 'railways'
  if (mode === 'flights') return 'flights'
  if (mode === 'select') return 'location'
  return 'terrain'
}

/**
 * What a click means inside the heights mode: pick an existing height area, or
 * drop the next vertex of a new one. Explicit rather than guessed from
 * whatever happens to sit under the cursor — the same reason the modes
 * themselves are a visible switch.
 */
export type HeightTool = 'select' | 'draw'

/**
 * HOW the paint mode draws. Both produce the very same thing — a polygon in
 * `terrain_areas` — they only differ in what the user's clicks mean: the
 * outline of a ring (`area`), or the centre line of a ribbon (`line`) whose
 * outline the editor computes from a width.
 */
export type PaintShape = 'area' | 'line'

/** Server mirrors — `_sanitize_polygon`/`sanitize_area` in
 *  `app/models/terrain.py`. */
export const MIN_POINTS = 3
export const MAX_POINTS = 2050
export const MAX_COORD = 100000

/** Clicks ONE hand-drawn ring may take. Not a server mirror: the storage cap
 *  above is what the LINE TOOL generates (a sampled `wavy` kilometre is 670
 *  outline points), and nobody clicks a ring two thousand times — a gesture
 *  that long is a stuck mouse button, and every one of those clicks is a
 *  handle to drag afterwards. */
export const MAX_DRAFT_POINTS = 256
export const MAX_Z_ORDER = 10000

/** Server mirror — `app/models/terrain.MAX_SCATTER_ENTRIES`. */
export const MAX_SCATTER_ENTRIES = 8

/** What a freshly added scatter row starts as. There is no target height to
 *  seed (finding 12, and Task 9 retired the field): the instances are as
 *  tall as the prop really is in the library — every tree once ended up
 *  avatar-high because a seeded 2 m was an authored answer nobody had given. */
const NEW_SCATTER_ENTRY: TerrainScatterEntry = {
  density_per_100m2: 1,
}

/** How many knot levels the water panel spells out before it collapses the run
 *  (W5b). Twelve fits a chip row at the panel's width; a river drawn over even
 *  ground ships the knots it was drawn with and stays well under it, while one
 *  over broken ground can carry up to `heightfield.WATER_AXIS_MAX_KNOTS` and
 *  would otherwise print a paragraph of decimals into a label. */
const LEVEL_CHIPS_MAX = 12

/** How many of them the collapsed form shows at EACH end — the source level and
 *  the mouth are what an author reads a river's profile against. */
const LEVEL_CHIPS_HEAD = 3

/** Server mirror — `app/models/terrain.MIN_SPACING_MAX_M`. The widest gap a
 *  scatter row may keep between its own props; the server clamps to it rather
 *  than refusing, so this is the knob's range and not a rejection threshold. */
export const SCATTER_SPACING_MAX_M = 100

/** What a row switched to "Along the edge" starts spacing its stations at,
 *  in metres, and the smallest distance the field accepts. The sampler walks
 *  no station at all without a positive spacing
 *  (`@anima/scene-render` → `scatterAxis`), so the mode brings its own
 *  sensible number instead of an empty row nobody can explain. */
const EDGE_SPACING_DEFAULT_M = 10
const EDGE_SPACING_MIN_M = 0.1

/** Server mirror — `app/models/terrain.SCATTER_OFFSET_MAX_M`. How far inside
 *  the rim an edge row may be set; the server clamps to it rather than
 *  refusing, so it is the knob's range. */
const SCATTER_OFFSET_MAX_M = 100

/** Server mirror — `app/models/terrain.RESHUFFLE_MIN_MAX`. The longest
 *  reshuffle interval in GAME minutes; clamped there too. */
const RESHUFFLE_MIN_MAX = 100000

/** The URL a scatter `model` stores: exactly the `model_url` the prop library
 *  hands out on the server (`app/core/props.py`), and exactly what the 3D
 *  client passes to its model loader unchanged (`native/Scatter/ScatterLayer.cs`
 *  → `native/Scatter/ScatterField.cs`). Site-relative like every other asset URL in the payload,
 *  so a client on another host resolves it against its own API origin. */
export function propModelUrl(id: string): string {
  return `/assets/props/${encodeURIComponent(id)}/model`
}

/** The library picture of a prop: the product shot its mesh was made from
 *  (`GET /assets/props/{id}/source`) — the very image the Props tab shows in
 *  its list, so both surfaces mean the same picture. Site-relative like
 *  `propModelUrl`. A prop that was uploaded without a source answers 404,
 *  which is the normal "no image" state and not an error. */
function propImageUrl(id: string): string {
  return `/assets/props/${encodeURIComponent(id)}/source`
}

/** A line needs two points to have a direction at all. */
export const MIN_STROKE_POINTS = 2

/** Click limit of a centre LINE. It is not the server's — the server only ever
 *  sees the generated polygon, which a bendy line inflates by up to 4n−4
 *  points. This caps the GESTURE; the generated polygon is checked against
 *  `MAX_POINTS` on top of it, because a hairpin chain overruns that anyway. */
export const MAX_STROKE_POINTS = 100

/** Stroke width in metres: a footpath at the bottom, a broad river at the top,
 *  3 m — a cart track — as the thing most people draw first. */
export const STROKE_WIDTH_MIN_M = 0.5
export const STROKE_WIDTH_MAX_M = 50
export const STROKE_WIDTH_DEFAULT_M = 3

/** How far apart the deflections of a decorated line sit, in metres, and how
 *  far they swing to either side. Both are the SERVER's clamps
 *  (`app/models/terrain.STROKE_SPACING_MIN_M` …), mirrored here so a knob
 *  cannot ask for something the store would quietly correct. The defaults are
 *  a bank one can see the shape of: a deflection every 10 m, 2 m out. */
export const STROKE_SPACING_MIN_M = 2
export const STROKE_SPACING_MAX_M = 100
/** The decoration a stroke gets when the recipe authors a style but no
 *  numbers — defined in the shared package since 2026-09-09, because the 3D
 *  client regenerates the same centre line to grow rows along it. */
export { STROKE_SPACING_DEFAULT_M, STROKE_AMPLITUDE_DEFAULT_M } from '@anima/scene-render'
export const STROKE_AMPLITUDE_MIN_M = 0.5
export const STROKE_AMPLITUDE_MAX_M = 30

/** The width as it may be stored: inside the range, on the 2-decimal metre
 *  grid the server keeps coordinates on. */
function clampStrokeWidth(v: number, minM: number = STROKE_WIDTH_MIN_M): number {
  if (!Number.isFinite(v)) return STROKE_WIDTH_DEFAULT_M
  const c = Math.min(STROKE_WIDTH_MAX_M, Math.max(minM, v))
  return Math.round(c * 100) / 100
}

/**
 * The width field, used both in the toolbar (the width the NEXT line gets) and
 * in the chip (the width the selected one HAS).
 *
 * It keeps its own text draft so a half-typed "0." is not thrown away and
 * clamped mid-keystroke; the value is committed on blur and on Enter, and a
 * value outside the range is corrected instead of refused — the field is a
 * knob, not a form. Enter is stopped here: the paint mode listens for it to
 * finish a line, and finishing the drawing while the cursor sits in a number
 * field is not what that key means here.
 *
 * `commit` NEVER writes the field. It hands the number to the parent and asks
 * for a resync; what the box then shows is `widthM` — the width the thing
 * actually has. That matters because the parent may refuse: a width that makes
 * an unusable outline is toasted and dropped without `widthM` ever moving, and
 * a field that had written the refused number itself would be the last place
 * in the editor still claiming it. The token is what makes the effect run in
 * that case at all, since `widthM` did not change.
 */
function WidthField({ widthM, onWidth, minM }: {
  widthM: number; onWidth: (m: number) => void
  /** The smallest width this line may have, replacing the general stroke
   *  minimum — a BARRIER line may be as thin as `BARRIER_MIN_WIDTH_M`. */
  minM?: number
}) {
  const { t } = useI18n()
  const floor = minM ?? STROKE_WIDTH_MIN_M
  const [draft, setDraft] = useState(String(widthM))
  const [resync, setResync] = useState(0)
  useEffect(() => { setDraft(String(widthM)) }, [widthM, resync])
  const commit = () => {
    setResync((n) => n + 1)
    const v = parseFloat(draft)
    if (!Number.isFinite(v)) return
    // An untouched field writes nothing — a 0.3 m barrier line that became a
    // ground kind keeps its width (marked) instead of jumping on a mere blur.
    if (v === widthM) return
    const c = clampStrokeWidth(v, floor)
    if (c !== widthM) onWidth(c)
  }
  return (
    <label className="ga-terrain-width"
      title={t('Width of the ribbon the centre line becomes ({min}–{max} m)')
        .replace('{min}', String(floor))
        .replace('{max}', String(STROKE_WIDTH_MAX_M))}>
      {t('Width')}
      <input
        className={'ga-input' + (widthM < floor ? ' ga-tt-invalid' : '')}
        type="number" step={floor < STROKE_WIDTH_MIN_M ? 0.1 : 0.5}
        min={floor} max={STROKE_WIDTH_MAX_M}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return
          e.stopPropagation()
          e.currentTarget.blur()
        }}
      />
      m
    </label>
  )
}

/**
 * A number knob of a scatter entry — the `WidthField` pattern, generalised.
 *
 * Its own text draft so a half-typed "0." survives, committed on blur and on
 * Enter (which is stopped here: the paint mode listens for it to finish a
 * line). It never writes itself — it hands the number up and shows whatever
 * comes back, so a value the server clamps is not left claimed by the field.
 * An empty field is a real state and commits as `null`: "no inset" is not the
 * same as "0 m in". `placeholder` is what the empty field then inherits — the
 * number shown greyed out is the one that really applies.
 * `min` is the smallest number that MEANS something (0 for nearly all of
 * them, 0.1 for a station distance, where 0 would place nothing at all): a
 * smaller one is refused and the field snaps back to what still holds.
 * `max`, where given, is a bound another field sets (a jitter is measured
 * against its spacing): a larger number is CLAMPED to it, as the server
 * clamps, so the field never claims more than what will be stored.
 */
function ScatterNum({ label, title, value, step, min = 0, max, placeholder, onCommit }: {
  label: string; title: string; value: number | null; step: number
  min?: number
  max?: number
  placeholder?: string
  onCommit: (v: number | null) => void
}) {
  const [draft, setDraft] = useState(value === null ? '' : String(value))
  const [resync, setResync] = useState(0)
  useEffect(() => { setDraft(value === null ? '' : String(value)) }, [value, resync])
  const commit = () => {
    setResync((n) => n + 1)
    const text = draft.trim()
    if (text === '') { if (value !== null) onCommit(null); return }
    const v = parseFloat(text)
    if (!Number.isFinite(v) || v < min) return
    const r = Math.round(Math.min(v, max ?? Infinity) * 1000) / 1000
    if (r !== value) onCommit(r)
  }
  return (
    <label title={title}>
      {label}
      <input
        className="ga-input"
        type="number" min={min} max={max} step={step}
        placeholder={placeholder}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return
          e.stopPropagation()
          e.currentTarget.blur()
        }}
      />
    </label>
  )
}

/** How wide the hover preview's picture is, in CSS pixels: small enough to sit
 *  beside a row without covering the fields next to it, large enough to tell a
 *  fir from an oak. */
const PREVIEW_IMG_PX = 128

/** Padding around the picture and the gap the card keeps from the swatch and
 *  from the window edge. The card's own size is derived from both, because the
 *  flip has to know how much room it needs BEFORE the card is on screen. */
const PREVIEW_PAD_PX = 8
const PREVIEW_CARD_W = PREVIEW_IMG_PX + 2 * PREVIEW_PAD_PX
/** …plus the name line under the picture. */
const PREVIEW_CARD_H = PREVIEW_IMG_PX + 2 * PREVIEW_PAD_PX + 22

/**
 * The colour icon of a scatter row — and, on hover or keyboard focus, WHAT
 * THAT ROW PLANTS (user request 2026-08-25).
 *
 * The colour alone only says which dots on the scatter preview belong to this
 * row; the name in the picker says what the model is CALLED. Neither shows the
 * thing, and picking `oak_2` over `oak_3` from two names is guesswork. The
 * picture is the prop library's own product shot, so the editor shows the same
 * image the Props tab does instead of inventing a second thumbnail.
 *
 * It is a BUTTON, not a decorated span: a preview reachable by mouse alone is
 * one half of the room's authors locked out, and focus opens exactly what
 * hover opens. It commits nothing, so the click does nothing either.
 *
 * The picture is fetched on the FIRST hover and never before — a chip with
 * eight rows would otherwise pull eight full-size renders for a panel the user
 * opened to change one density. The `<img>` is unmounted with the card, and the
 * browser cache makes every hover after the first one instant.
 *
 * The card is a PORTAL on document.body: the chip it sits in is a scrolling
 * tray with its own overflow, and a preview drawn inside it would be clipped to
 * a sliver at the row's edge (the ModelPicker lesson, 2026-08-24). It is
 * `pointerEvents: none` so it can never eat the click meant for the row under
 * it, and it flips to the other side of the swatch resp. up the window when the
 * side it prefers has no room.
 */
function ScatterSwatch({ color, name, imageUrl }: {
  color: string
  /** What the preview calls this row — the prop's name, or the reason there is
   *  no prop (a tuft, an unknown model URL). Always shown, even without a
   *  picture. */
  name: string
  /** The prop's library picture, or '' when this row has no prop at all. */
  imageUrl: string
}) {
  const { t } = useI18n()
  const ref = useRef<HTMLButtonElement | null>(null)
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  // The picture 404s (a prop uploaded without a source) — remembered per URL so
  // a second hover shows the hint straight away instead of a broken image.
  const [failed, setFailed] = useState(false)
  useEffect(() => { setFailed(false) }, [imageUrl])

  const place = () => {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    const g = PREVIEW_PAD_PX
    let left = r.right + g
    if (left + PREVIEW_CARD_W > window.innerWidth - g) {
      left = r.left - g - PREVIEW_CARD_W
    }
    left = Math.max(g, left)
    let top = r.top
    if (top + PREVIEW_CARD_H > window.innerHeight - g) {
      top = window.innerHeight - g - PREVIEW_CARD_H
    }
    top = Math.max(g, top)
    setPos({ left, top })
  }
  const show = () => { setOpen(true); place() }
  const hide = () => { setOpen(false); setPos(null) }
  useEffect(() => {
    if (!open) return
    const onMove = () => place()
    window.addEventListener('resize', onMove)
    // capture: the tray scrolls in its own container and fires no window scroll.
    window.addEventListener('scroll', onMove, true)
    return () => {
      window.removeEventListener('resize', onMove)
      window.removeEventListener('scroll', onMove, true)
    }
  }, [open])

  return (
    <>
      <button
        ref={ref}
        type="button"
        className="ga-terrain-swatch"
        style={{ background: color, padding: 0, cursor: 'default' }}
        aria-label={t('Show what this scatter plants: {name}').replace('{name}', name)}
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={show}
        onBlur={hide}
      />
      {open && pos && createPortal(
        <div role="tooltip" style={{
          position: 'fixed', left: pos.left, top: pos.top,
          width: PREVIEW_CARD_W, pointerEvents: 'none', zIndex: 2000,
          padding: PREVIEW_PAD_PX, boxSizing: 'border-box',
          background: 'var(--panel, #161b22)',
          border: '1px solid var(--border, #30363d)', borderRadius: 6,
          boxShadow: '0 6px 20px rgba(0,0,0,0.4)', fontSize: '0.85em',
        }}>
          {imageUrl && !failed ? (
            <img
              src={thumbUrl(imageUrl, thumbWidth(PREVIEW_IMG_PX))}
              alt=""
              width={PREVIEW_IMG_PX}
              height={PREVIEW_IMG_PX}
              style={{ display: 'block', width: PREVIEW_IMG_PX,
                height: PREVIEW_IMG_PX, objectFit: 'contain' }}
              onError={() => setFailed(true)}
            />
          ) : (
            <div style={{
              width: PREVIEW_IMG_PX, height: PREVIEW_IMG_PX,
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              opacity: 0.6,
            }}>
              {t('no image')}
            </div>
          )}
          <div style={{
            marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}>{name}</div>
        </div>,
        document.body,
      )}
    </>
  )
}

/** Take the payload-only prop facts (`SCATTER_PAYLOAD_KEYS`) off a local
 *  scatter or along entry — what the editors do when a row is given a NEW
 *  model, because those facts describe the old one. The two the type does
 *  not declare (`sway_factor`, `ground_offset_m`) ride along untyped, hence
 *  the string-keyed view. */
function dropPropFacts(entry: TerrainScatterEntry | TerrainAlongEntry): void {
  const bag = entry as unknown as Record<string, unknown>
  for (const key of SCATTER_PAYLOAD_KEYS) delete bag[key]
}

/**
 * WHICH MESH A ROW PLANTS — the `variant` select of a scatter or along row
 * (§ A9, Task 8, 2026-09-10). "Random" (no key) leaves the mix to the shared
 * formula; "Variant n" pins every instance of the row to list position n − 1
 * of the prop's active variants — stored 0-based, shown 1-based exactly like
 * the world props' `variantLabel`, so the two screens never disagree about
 * which mesh is meant. A stored position past the list (a variant switched
 * off since the row was authored) is offered as "(missing)" and stays
 * selectable, so a save never silently loses it. Shown in EVERY placement.
 */
function ScatterVariantSelect({ value, count, onChange }: {
  value: number | undefined
  count: number
  onChange: (v: number | undefined) => void
}) {
  const { t } = useI18n()
  const n = Number.isFinite(count) && count >= 1 ? Math.floor(count) : 1
  const missing = typeof value === 'number' && value >= n ? value : null
  return (
    <label title={t('Which of the prop’s model variants this row plants. Random = the shared formula mixes the variants per instance.')}>
      {t('Variant')}
      <select
        className="ga-input"
        value={typeof value === 'number' ? String(value) : ''}
        onChange={(ev) => {
          const v = ev.target.value
          onChange(v === '' ? undefined : Math.max(0, Math.floor(Number(v))))
        }}
      >
        <option value="">{t('Random')}</option>
        {Array.from({ length: n }, (_, k) => (
          <option key={k} value={String(k)}>
            {t('Variant {n}').replace('{n}', String(k + 1))}
          </option>
        ))}
        {missing !== null ? (
          <option value={String(missing)}>
            {t('Variant {n} (missing)').replace('{n}', String(missing + 1))}
          </option>
        ) : null}
      </select>
    </label>
  )
}

/**
 * What an area GROWS — the list editor of finding B17.
 *
 * It sits in the AREA chip and not in the type dialog because that is where
 * the decision is: the shape one means is already selected, and the "Scatter
 * preview" switch in the toolbar shows the very points the 3D client will
 * plant (both sides call the ONE sampler, `@anima/scene-render`).
 *
 * Every change writes straight through, like the kind and the layer next to
 * it — the numbers commit on blur, the pickers on choice. `colorOf` is the
 * same index colour the preview draws with, so a row and its dots can be told
 * apart by eye. The "sides" pick (Task 10) is offered on every area, but not
 * on every row: on a painted polygon it names the rim edges, on a stroke the
 * two kerbs of the band the line is widened into (Task 11) — and there it
 * reaches the edge row alone, because a stroke's axis is its centre line and
 * takes no sides. `isStroke` says which of the two the area is (`meta.stroke`).
 */
function ScatterEditor({ entries, props, colorOf, isStroke, onChange }: {
  entries: TerrainScatterEntry[]
  props: PropRef[]
  colorOf: (index: number) => string
  isStroke: boolean
  onChange: (entries: TerrainScatterEntry[]) => void
}) {
  const { t } = useI18n()
  const patch = (i: number, next: Partial<TerrainScatterEntry>) => {
    const out = entries.map((e, k) => (k === i ? { ...e, ...next } : e))
    // An absent key is not the same as an empty one — the server whitelist
    // drops `model`/`min_spacing_m` when they are not set, and so must this,
    // or a cleared field would travel as `null` and read back as junk.
    const e = out[i]
    // A NEW MODEL is a new prop, and the payload-only facts on the local
    // entry (`SCATTER_PAYLOAD_KEYS`: the variant maps, the library height,
    // the sway factor, the ground offset) describe the OLD one. Dropped here,
    // so the sprite does not show the previous prop until the refetch brings
    // the new prop's facts.
    // A new prop has its own variant list, so the pin names nothing any
    // more: back to Random.
    if ('model' in next) { dropPropFacts(e); delete e.variant }
    if (!(typeof e.min_spacing_m === 'number' && e.min_spacing_m > 0)) {
      delete e.min_spacing_m
    }
    if (!e.model) delete e.model
    // A turn without a mode is a number that acts on nothing — the server
    // drops it, and so does this (§ A9, 2026-09-09).
    if (!e.yaw_mode) { delete e.yaw_mode; delete e.yaw_deg }
    else if (!(typeof e.yaw_deg === 'number' && Number.isFinite(e.yaw_deg))) {
      e.yaw_deg = 0
    }
    // The placement decides whether the row may carry an inset: it belongs
    // to an edge row alone, and a field the mode does not use is REMOVED and
    // not merely hidden, so a switch back and forth never leaves the server
    // a stray number. The pinned variant belongs to every placement (Task 8)
    // — "Random" is its absence.
    if (e.place !== 'edge' && e.place !== 'center') delete e.place
    if (e.place !== 'edge') delete e.offset_m
    // The spacing jitter is measured against the station spacing, so it
    // goes with the edge mode AND with the spacing (the server's pairing),
    // and it never exceeds the spacing it breathes around.
    if (e.place !== 'edge' || !(typeof e.min_spacing_m === 'number' && e.min_spacing_m > 0)
      || !(typeof e.spacing_jitter_m === 'number' && e.spacing_jitter_m > 0)) {
      delete e.spacing_jitter_m
    } else if (e.spacing_jitter_m > e.min_spacing_m) {
      e.spacing_jitter_m = e.min_spacing_m
    }
    if (!(typeof e.variant === 'number' && e.variant >= 0)) delete e.variant
    // The sides word belongs to every placement (Task 10) — it acts on the
    // axis of an aligned turn as much as on an edge row — so a mode switch
    // never removes it; only "All sides" (the empty pick) does.
    if (e.sides !== 'longest' && e.sides !== 'opposite') delete e.sides
    if (!(typeof e.reshuffle_min === 'number' && e.reshuffle_min >= 1)) {
      delete e.reshuffle_min
    }
    onChange(out)
  }
  return (
    <div className="ga-terrain-scatter">
      {entries.map((e, i) => {
        const model = e.model || ''
        const prop = props.find((p) => propModelUrl(p.id) === model)
        const known = !model || !!prop
        return (
          <div className="ga-terrain-scatter-row" key={i}>
            {/* The row's colour — and, on hover/focus, the thing it plants.
                A row without a prop still has a preview: it says what it is
                (a tuft, or a model URL the library does not know) instead of
                showing nothing at all. */}
            <ScatterSwatch
              color={colorOf(i)}
              name={prop ? (prop.name || prop.id)
                : (model || t('Tuft (no model)'))}
              imageUrl={prop ? propImageUrl(prop.id) : ''}
            />
            <label className="ga-terrain-scatter-model">
              <select
                className="ga-input"
                value={model}
                title={t('A prop from the library replaces the tuft. Only props that already have a mesh are offered.')}
                onChange={(ev) => patch(i, { model: ev.target.value })}
              >
                <option value="">{t('Tuft (no model)')}</option>
                {props.map((p) => (
                  <option key={p.id} value={propModelUrl(p.id)}>{p.name || p.id}</option>
                ))}
                {/* A model URL the library does not know — hand-authored, or a
                    prop that has since been deleted. It stays selected and
                    visible instead of silently falling back to the tuft. */}
                {known ? null : <option value={model}>{model}</option>}
              </select>
            </label>
            {/* HOW MANY — only a row SPREAD over the ground is counted by
                area. An edge row is spaced along the rim and a centred row is
                exactly one, so the density would be a number acting on
                nothing; it stays in the entry (the server requires it) but
                its knob goes away. */}
            {e.place ? null : (
              <ScatterNum
                label={t('per 100 m²')}
                title={t('How many of these stand on 100 m² of this area. 0 = none.')}
                value={Number.isFinite(e.density_per_100m2) ? e.density_per_100m2 : 0}
                step={0.5}
                onCommit={(v) => patch(i, { density_per_100m2: v ?? 0 })}
              />
            )}
            {/* HOW TALL is not a knob here (Task 9): the instances are as tall
                as the prop is in the Props tab, and a model this world has no
                prop for stands 2 m (the tuft 0.8 m). */}
            {/* HOW FAR THIS ROW'S OWN PROPS STAY APART. It is a per-ROW knob
                and not a per-area one: a wood is trees far apart with ferns
                between them, and the two rows that make it say two different
                distances. Empty and 0 are the same answer — no constraint —
                so the field carries no placeholder to inherit. */}
            {e.place === 'center' ? null : (
              <ScatterNum
                label={e.place === 'edge'
                  ? t('Spacing (m)') : t('Min. spacing (m)')}
                title={e.place === 'edge'
                  ? t('The distance between two instances along the edge, in metres — one station every so many metres.')
                  : t('Instances of this entry keep at least this distance from each other. 0 = none.')}
                value={typeof e.min_spacing_m === 'number' ? e.min_spacing_m : null}
                step={0.5}
                min={e.place === 'edge' ? EDGE_SPACING_MIN_M : 0}
                onCommit={(v) => patch(i, {
                  min_spacing_m: v && v > 0
                    ? Math.min(v, SCATTER_SPACING_MAX_M) : undefined,
                })}
              />
            )}
            {/* HOW MUCH THE SPACING BREATHES (Task 9). Only an edge row has
                stations to shift; the bound is the spacing itself, and a
                switch away from the edge removes the field with its value
                (`patch`), never merely hides it. */}
            {e.place === 'edge' && typeof e.min_spacing_m === 'number' && e.min_spacing_m > 0 ? (
              <ScatterNum
                label={t('± (m)')}
                title={t('Random shift of every station along the edge, in metres either way — parked cars that do not stand like a fence. 0 or empty = evenly spaced. At most the spacing.')}
                value={typeof e.spacing_jitter_m === 'number' ? e.spacing_jitter_m : null}
                placeholder="0"
                step={0.1}
                max={e.min_spacing_m}
                onCommit={(v) => patch(i, {
                  spacing_jitter_m: v !== null && v > 0 ? v : undefined,
                })}
              />
            ) : null}
            {/* HOW THE ROW TURNS ITS PROPS (§ A9, 2026-09-10). Random is the
                absent key — the wood every scatter has been so far; aligned
                is for things with a front, and it reads the angle against
                the LOCAL surface axis: the nearest polygon edge, or the
                direction of the centre line on a stroke area. The angle
                field appears only with a mode, because without one it would
                be a number that acts on nothing. Positions never move: only
                the yaw draw is read differently, so switching modes turns
                props in place. */}
            <label title={t('How these props are turned. Random = every one its own way (plants, rocks). Aligned to surface = at the angle, measured against the nearest edge of the area or the direction of the road. Changing the mode never moves a prop, it only turns it.')}>
              {t('turn')}
              <select
                className="ga-input"
                value={e.yaw_mode || ''}
                onChange={(ev) => {
                  const mode = ev.target.value as ScatterYawMode | ''
                  patch(i, mode
                    ? { yaw_mode: mode, yaw_deg: e.yaw_deg ?? 0 }
                    : { yaw_mode: undefined, yaw_deg: undefined })
                }}
              >
                <option value="">{t('Random')}</option>
                {SCATTER_YAW_MODES.map((m) => (
                  <option key={m} value={m}>{t('Aligned to surface')}</option>
                ))}
              </select>
            </label>
            {e.yaw_mode ? (
              <ScatterNum
                label={t('angle (°)')}
                title={t('0° = along the edge or road, 90° = facing the middle, 270° = facing outward')}
                value={typeof e.yaw_deg === 'number' ? e.yaw_deg : 0}
                step={15}
                onCommit={(v) => patch(i, { yaw_deg: ((v ?? 0) % 360 + 360) % 360 })}
              />
            ) : null}
            {/* WHERE THE ROW STANDS (2026-09-10). Spread is the absent key —
                what every scatter did so far. The two other modes are the
                shapes an author draws by hand today: a row along the rim
                (a fence, parked cars) and the ONE thing in the middle of a
                square (a fountain, a monument). */}
            <label title={t('Where these props stand. Spread over the area = anywhere on the ground, as many as the density says. Along the edge = an evenly spaced row along the rim, one every “Spacing (m)”, set inward by the inset — the density has no effect. Centred = exactly one, at the point farthest from the edge.')}>
              {t('position')}
              <select
                className="ga-input"
                value={e.place || ''}
                onChange={(ev) => {
                  const place = ev.target.value as ScatterPlaceMode | ''
                  // `patch` drops what the new mode does not use, so the
                  // switch only has to say the mode — except for the edge
                  // row's STATION DISTANCE: the sampler walks no stations at
                  // all without one, so a row switched to the rim would
                  // silently plant nothing. It starts at a car length plus a
                  // gap, the same order as an along row's 20 m.
                  patch(i, (place === 'edge'
                    && !(typeof e.min_spacing_m === 'number' && e.min_spacing_m > 0))
                    ? { place, min_spacing_m: EDGE_SPACING_DEFAULT_M }
                    : { place: place || undefined })
                }}
              >
                <option value="">{t('Spread over the area')}</option>
                <option value="edge">{t('Along the edge')}</option>
                <option value="center">{t('Centred')}</option>
              </select>
            </label>
            {e.place === 'edge' ? (
              <ScatterNum
                label={t('Inset (m)')}
                title={t('How far inside the edge the row stands, in metres. 0 = right on the rim.')}
                value={typeof e.offset_m === 'number' ? e.offset_m : null}
                placeholder="0"
                step={0.1}
                onCommit={(v) => patch(i, {
                  offset_m: v !== null && v > 0
                    ? Math.min(v, SCATTER_OFFSET_MAX_M) : undefined,
                })}
              />
            ) : null}
            {/* WHICH EDGES COUNT (Task 10, 2026-09-10; roads Task 11) — the
                pick is shown where it ACTS: on a painted polygon under an
                aligned turn (the axis) or on an edge row (the stations); on a
                stroke area only on the edge row, whose stations run along the
                two KERBS of the band, since the axis there is the centre line
                and ignores the word. The empty pick is the absent key: every
                edge, the row of before. */}
            {(isStroke ? e.place === 'edge'
              : (e.yaw_mode === 'aligned' || e.place === 'edge')) ? (
              <label title={t('Which polygon edges count: every edge, only the longest one, or the two longest (a rectangle’s long sides). Sets the axis for aligned turns and the edges an edge row runs along. On a road stroke: every edge of the ribbon including both ends, one road side (the longer), or both road sides.')}>
                {t('sides')}
                <select
                  className="ga-input"
                  value={e.sides || ''}
                  onChange={(ev) => {
                    const sides = ev.target.value as ScatterSidesMode | ''
                    patch(i, { sides: sides || undefined })
                  }}
                >
                  <option value="">{t('All sides')}</option>
                  <option value="longest">{t('One side (longest)')}</option>
                  <option value="opposite">{t('Opposite sides (two longest)')}</option>
                </select>
              </label>
            ) : null}
            {/* WHICH MESH — only a row with a prop has variants to pick
                from; the tuft is one tuft. */}
            {model ? (
              <ScatterVariantSelect
                value={e.variant}
                count={scatterVariantCount(e)}
                onChange={(v) => patch(i, { variant: v })}
              />
            ) : null}
            {/* HOW OFTEN THE ROW IS DRAWN ANEW — in GAME minutes, so a frozen
                world freezes the mix with it. Empty is the state every row
                has had so far: one draw, for good. */}
            <ScatterNum
              label={t('New mix every (game min)')}
              title={t('The row draws a new random mix every this many GAME minutes — parked cars that are not the same cars tomorrow. Empty = never, the placement stays as it is.')}
              value={typeof e.reshuffle_min === 'number' ? e.reshuffle_min : null}
              placeholder={t('never')}
              step={1}
              onCommit={(v) => patch(i, {
                reshuffle_min: v !== null && v >= 1
                  ? Math.min(Math.floor(v), RESHUFFLE_MIN_MAX) : undefined,
              })}
            />
            <button type="button" className="ga-btn ga-btn-sm"
              title={t('Remove this scatter')}
              onClick={() => onChange(entries.filter((_, k) => k !== i))}>
              ×
            </button>
          </div>
        )
      })}
      <div className="ga-terrain-scatter-row">
        <button type="button" className="ga-btn ga-btn-sm"
          disabled={entries.length >= MAX_SCATTER_ENTRIES}
          title={entries.length >= MAX_SCATTER_ENTRIES
            ? t('At most {n} scatters per area').replace('{n}', String(MAX_SCATTER_ENTRIES))
            : t('Add another prop to this ground')}
          onClick={() => onChange([...entries, { ...NEW_SCATTER_ENTRY }])}>
          + {t('Scatter')}
        </button>
        <span className="ga-map-chip-label">
          {t('Placement is deterministic per area and skips the footprints of placed locations. Ground covered by an area painted on top of this one stays bare. Switch on “Scatter preview” to see the very points the 3D world plants — the automatic undergrowth of the ground type is grown by the 3D client alone and never appears here.')}
        </span>
      </div>
    </div>
  )
}

/**
 * What stands ALONG a drawn line — the row editor of § A9's 2026-09-09
 * addendum, the sibling of `ScatterEditor` for stroke areas.
 *
 * A row is a prop at regular STATIONS along the centre line, beside it by
 * an offset, on one side or both, turned relative to the walking direction.
 * The same write-through discipline as the scatter rows: numbers commit on
 * blur, pickers on choice, and a key the server would drop is dropped here
 * too, so a cleared field never travels as junk. `colorOf` continues the
 * scatter colours, so the preview dots of a road's lamps and its scatter
 * can be told apart.
 */
function AlongEditor({ entries, widthM, props, colorOf, onChange }: {
  entries: TerrainAlongEntry[]
  widthM: number
  props: PropRef[]
  colorOf: (index: number) => string
  onChange: (entries: TerrainAlongEntry[]) => void
}) {
  const { t } = useI18n()
  const patch = (i: number, next: Partial<TerrainAlongEntry>) => {
    const out = entries.map((e, k) => (k === i ? { ...e, ...next } : e))
    const e = out[i]
    // a new model is a new prop, and the pin named the old one's list — see
    // `ScatterEditor.patch`
    if ('model' in next) { dropPropFacts(e); delete e.variant }
    if (!e.model) delete e.model
    if (!e.side || e.side === 'right') delete e.side
    if (!(typeof e.yaw_deg === 'number' && Number.isFinite(e.yaw_deg))) delete e.yaw_deg
    if (e.yaw_mode !== 'random') delete e.yaw_mode
    if (!(typeof e.start_m === 'number' && e.start_m >= 0)) delete e.start_m
    // the jitter breathes around the spacing and never exceeds it
    if (!(typeof e.spacing_jitter_m === 'number' && e.spacing_jitter_m > 0)) {
      delete e.spacing_jitter_m
    } else if (e.spacing_jitter_m > e.spacing_m) {
      e.spacing_jitter_m = e.spacing_m
    }
    if (!(typeof e.variant === 'number' && e.variant >= 0)) delete e.variant
    if (!(typeof e.reshuffle_min === 'number' && e.reshuffle_min >= 1)) {
      delete e.reshuffle_min
    }
    // A blocking row is a WALL: only `true` is stored, and it never
    // reshuffles (the server refuses the pair — the wall would move with the
    // game clock), so switching it on clears the period.
    if (e.blocks !== true) delete e.blocks
    else delete e.reshuffle_min
    onChange(out)
  }
  const sideWords = (side: AlongSide): string => (side === 'left' ? t('left')
    : side === 'both' ? t('both sides') : side === 'alternate' ? t('alternating')
      : t('right'))
  return (
    <div className="ga-terrain-scatter">
      {entries.map((e, i) => {
        const model = e.model || ''
        const prop = props.find((p) => propModelUrl(p.id) === model)
        const known = !model || !!prop
        return (
          <div className="ga-terrain-scatter-row" key={i}>
            <ScatterSwatch
              color={colorOf(i)}
              name={prop ? (prop.name || prop.id) : (model || t('No prop yet'))}
              imageUrl={prop ? propImageUrl(prop.id) : ''}
            />
            <label className="ga-terrain-scatter-model">
              <select
                className="ga-input"
                value={model}
                title={t('The prop that stands at every station of this row. Only props that already have a mesh are offered.')}
                onChange={(ev) => patch(i, { model: ev.target.value })}
              >
                <option value="">{t('No prop yet')}</option>
                {props.map((p) => (
                  <option key={p.id} value={propModelUrl(p.id)}>{p.name || p.id}</option>
                ))}
                {known ? null : <option value={model}>{model}</option>}
              </select>
            </label>
            <ScatterNum
              label={t('every (m)')}
              title={t('The distance between two stations along the line, in metres — a lamp every 25 m, a parked car every 7 m.')}
              value={e.spacing_m}
              step={1}
              onCommit={(v) => patch(i, {
                spacing_m: Math.min(ALONG_SPACING_MAX_M,
                  Math.max(ALONG_SPACING_MIN_M, v ?? NEW_ALONG_ENTRY.spacing_m)),
              })}
            />
            {/* HOW MUCH THE SPACING BREATHES (Task 9) — the twin of the edge
                row's field; the bound is the spacing. */}
            <ScatterNum
              label={t('± (m)')}
              title={t('Random shift of every station along the line, in metres either way — parked cars that do not stand like a fence. 0 or empty = evenly spaced. At most the spacing.')}
              value={typeof e.spacing_jitter_m === 'number' ? e.spacing_jitter_m : null}
              placeholder="0"
              step={0.1}
              max={e.spacing_m}
              onCommit={(v) => patch(i, {
                spacing_jitter_m: v !== null && v > 0 ? v : undefined,
              })}
            />
            <ScatterNum
              label={t('beside (m)')}
              title={t('How far the row stands beside the centre line, in metres. Half the width ({w} m) is the edge of the ribbon; a little more puts the row on the verge, a little less on the road itself.')
                .replace('{w}', String(widthM / 2))}
              value={e.offset_m}
              step={0.5}
              onCommit={(v) => patch(i, {
                offset_m: Math.min(ALONG_OFFSET_MAX_M, Math.max(0, v ?? 0)),
              })}
            />
            <label title={t('Which side of the line the row stands on, walking in the order the line was drawn. Alternating puts one prop per station, left and right in turn; both sides puts one on each.')}>
              {t('side')}
              <select
                className="ga-input"
                value={e.side || 'right'}
                onChange={(ev) => patch(i, { side: ev.target.value as AlongSide })}
              >
                {ALONG_SIDES.map((sd) => (
                  <option key={sd} value={sd}>{sideWords(sd)}</option>
                ))}
              </select>
            </label>
            <label title={t('How the prop is turned. Along the line = relative to the walking direction (0° faces along the line, 90° faces across it — the same number works on both sides). Random = every prop its own way, for trees.')}>
              {t('turn')}
              <select
                className="ga-input"
                value={e.yaw_mode || ''}
                onChange={(ev) => patch(i, ev.target.value === 'random'
                  ? { yaw_mode: 'random', yaw_deg: undefined }
                  : { yaw_mode: undefined, yaw_deg: e.yaw_deg ?? 0 })}
              >
                <option value="">{t('Along the line')}</option>
                <option value="random">{t('Random')}</option>
              </select>
            </label>
            {e.yaw_mode === 'random' ? null : (
              <ScatterNum
                label={t('angle (°)')}
                title={t('The turn relative to the walking direction, in degrees: 0 = a parked car in the direction of traffic, 90 = a bench looking across the line, 180 = facing back. On the left side the direction is reversed first, so one number faces the road from either side.')}
                value={typeof e.yaw_deg === 'number' ? e.yaw_deg : 0}
                step={15}
                onCommit={(v) => patch(i, { yaw_deg: ((v ?? 0) % 360 + 360) % 360 })}
              />
            )}
            {/* WHICH MESH — the same select a scatter row has; a lamp row
                usually wants ONE. */}
            {model ? (
              <ScatterVariantSelect
                value={e.variant}
                count={scatterVariantCount(e)}
                onChange={(v) => patch(i, { variant: v })}
              />
            ) : null}
            {/* The same reshuffle knob the scatter rows carry, in GAME
                minutes: a row of parked cars that is a different row every
                hour. Empty = never, the row every line has had so far. */}
            {e.blocks ? (
              <span className="ga-map-chip-label"
                title={t('A blocking row never reshuffles — the wall would move with the game clock.')}>
                {t('New mix: never (blocking row)')}
              </span>
            ) : (
              <ScatterNum
                label={t('New mix every (game min)')}
                title={t('The row draws a new random mix every this many GAME minutes — parked cars that are not the same cars tomorrow. Empty = never, the placement stays as it is.')}
                value={typeof e.reshuffle_min === 'number' ? e.reshuffle_min : null}
                placeholder={t('never')}
                step={1}
                onCommit={(v) => patch(i, {
                  reshuffle_min: v !== null && v >= 1
                    ? Math.min(Math.floor(v), RESHUFFLE_MIN_MAX) : undefined,
                })}
              />
            )}
            {/* BLOCKS WALKERS (Harte Grenzen): every station becomes a blocker
                of its prop's mesh box plus pad. Locked while the row reshuffles,
                because the server refuses the pair. */}
            <label title={typeof e.reshuffle_min === 'number'
              ? t('Clear “New mix every” first — a row that reshuffles cannot block walkers.')
              : t('Every station is planted and stops walkers; no gap closes by itself — keep the spacing at or below the prop’s length for a closed wall.')}>
              <input type="checkbox" checked={!!e.blocks}
                disabled={typeof e.reshuffle_min === 'number'}
                onChange={(ev) => patch(i, { blocks: ev.target.checked ? true : undefined })} />
              {t('Blocks walkers')}
            </label>
            {e.blocks ? (
              <span className="ga-map-chip-label">
                {t('every station is planted; no gap closes by itself — spacing ≤ prop length for a wall')}
              </span>
            ) : null}
            <button type="button" className="ga-btn ga-btn-sm"
              title={t('Remove this row')}
              onClick={() => onChange(entries.filter((_, k) => k !== i))}>
              ×
            </button>
          </div>
        )
      })}
      <div className="ga-terrain-scatter-row">
        <button type="button" className="ga-btn ga-btn-sm"
          disabled={entries.length >= MAX_ALONG_ENTRIES}
          title={entries.length >= MAX_ALONG_ENTRIES
            ? t('At most {n} rows per line').replace('{n}', String(MAX_ALONG_ENTRIES))
            : t('Add a row of props along this line')}
          onClick={() => onChange([...entries,
            // A new row starts on the VERGE: half the ribbon plus a metre,
            // which is where a lamp or a bench stands beside a road.
            { ...NEW_ALONG_ENTRY, offset_m: Math.round((widthM / 2 + 1) * 2) / 2 }])}>
          + {t('Row')}
        </button>
        <span className="ga-map-chip-label">
          {t('Props at regular stations along the centre line — lamps, trees, parked cars. They follow every bend of the line, skip the footprints of placed locations and ground painted over this one, and appear in the “Scatter preview”.')}
        </span>
      </div>
    </div>
  )
}

/** Server mirrors — `app/models/heightfield.py`. Heights are CLAMPED there
 *  rather than refused, so these are the knobs' range and not a refusal
 *  threshold; the editor simply never sends anything outside them. */
export const HEIGHT_MAX_M = 300
export const FALLOFF_MAX_M = 1000
/** What a freshly drawn height area starts as: a low rise with a ramp that is
 *  walkable AT THE DEFAULT LIMITS — 3 m over 10 m is 0.3 m per metre, under
 *  both the 0.4 m step and the 40° slope. A default that starts out warned
 *  would teach the warning to be ignored. */
export const HEIGHT_DEFAULT_M = 3
export const FALLOFF_DEFAULT_M = 10

/**
 * WHICH PAINTED GROUND CARRIES A WATER MIRROR — asked of the CATALOG since W1
 * (`mapTypes.isWaterKind`, § A16.3 addendum).
 *
 * There is no hardcoded kind id here any more. `meta.water` on the terrain
 * type is the one predicate the server, the bake, the layer table and this
 * editor all ask, so a world whose river is called `lagoon` carves exactly
 * like one whose river is called `water` — and the kind editor can turn any
 * ground into water with a click. The two carved numbers default from the KIND
 * (`waterKindDefaults`) and a painted area may override them.
 *
 * The level has no constant default: it is the MEDIAN HEIGHT ALONG THE RIM of
 * the polygon, which only the server can compute — an unset level says
 * "auto (rim)" and no number.
 */
/**
 * A metre knob with a NAMED clamp — the `WidthField` pattern, with a sign and
 * a limit that says itself. The relief's height and ramp are typed into it,
 * and so are the spacing and the swing of a decorated line.
 *
 * Its own text draft, so a half-typed "−" or "0." is not clamped mid-keystroke;
 * committed on blur and on Enter (which is stopped here, or it would finish
 * the polygon being drawn). It NEVER writes itself: it hands the number up and
 * shows what comes back, so a value the server clamps is not left claimed by
 * the field. The token makes the effect run even when the parent's value did
 * not move.
 *
 * THE CLAMP IS SAID WHILE IT IS TYPED (finding 14, 2026-08-13). It always
 * clamped — 80 became the 50 m of `heightfield.MAX_HEIGHT_M` (300 m since
 * terrain look stage 2) — but silently,
 * one round trip later, and a mountain that simply refused to grow past a
 * number nobody named reads as a broken field. Typing past the limit now marks
 * the input and names the limit right there. Nothing is refused: the value is
 * still committed, clamped, exactly as the server stores it.
 */
function MetreNum({ label, title, value, step, min, max, onCommit }: {
  label: string; title: string; value: number; step: number
  min: number; max: number; onCommit: (v: number) => void
}) {
  const { t } = useI18n()
  const [draft, setDraft] = useState(String(value))
  const [resync, setResync] = useState(0)
  useEffect(() => { setDraft(String(value)) }, [value, resync])
  const typed = parseFloat(draft)
  // Only a NUMBER can be out of range: a half-typed "−" or "0." is neither
  // wrong nor worth shouting about.
  const over = Number.isFinite(typed) && typed > max
  const under = Number.isFinite(typed) && typed < min
  const commit = () => {
    setResync((n) => n + 1)
    const v = parseFloat(draft)
    if (!Number.isFinite(v)) return
    const c = Math.round(Math.min(max, Math.max(min, v)) * 100) / 100
    if (c !== value) onCommit(c)
  }
  return (
    <label className="ga-terrain-width" title={title}>
      {label}
      <input
        className={'ga-input' + (over || under ? ' ga-tt-invalid' : '')}
        type="number" step={step} min={min} max={max}
        value={draft}
        aria-invalid={over || under}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return
          e.stopPropagation()
          e.currentTarget.blur()
        }}
      />
      m
      {over || under ? (
        <span className="ga-height-clamp">
          {over
            ? t('max {n} m').replace('{n}', String(max))
            : t('min {n} m').replace('{n}', String(min))}
        </span>
      ) : null}
    </label>
  )
}

/** A palette entry: colour swatch plus the type's name. */
function TypeChip({ type, armed, onPick }: {
  type: TerrainType; armed: boolean; onPick: () => void
}) {
  const { t } = useI18n()
  return (
    <button
      type="button"
      className={'ga-terrain-chip' + (armed ? ' armed' : '')}
      onClick={onPick}
      title={type.passable
        ? t('{kind} — passable, speed ×{f}')
          .replace('{kind}', type.kind).replace('{f}', String(type.speed_factor))
        : t('{kind} — impassable').replace('{kind}', type.kind)}
    >
      <span className="ga-terrain-swatch" style={{ background: type.color }} />
      {type.name || type.kind}
    </button>
  )
}

export interface TerrainToolbarProps {
  mode: TerrainMode
  /** The primary switch. `MapTab` maps a subject back onto a canvas mode — it
   *  is the one that knows which half of Terrain the user was last in. */
  onPrimary: (p: MapPrimary) => void
  /** The dependent switch of Terrain and Heights, and where it stands. */
  sub: MapSub
  onSub: (s: MapSub) => void
  /** The effective catalog, already sorted by the server. */
  types: TerrainType[]
  /** The armed kind; empty until one is picked. */
  paintKind: string
  onPaintKind: (kind: string) => void
  /** Which gesture the paint mode is on, and the width the next LINE gets. */
  shape: PaintShape
  onShape: (s: PaintShape) => void
  widthM: number
  onWidth: (m: number) => void
  /** How the next line is BENT: the style, and the two numbers that shape its
   *  deflections. They only apply to `line` and only past `straight`. */
  strokeStyle: StrokeStyle
  onStrokeStyle: (s: StrokeStyle) => void
  spacingM: number
  onSpacingM: (m: number) => void
  amplitudeM: number
  onAmplitudeM: (m: number) => void
  /** The spacing the point budget FORCED on the running draft, or 0 when the
   *  one asked for holds (`mapMath.decorateStroke`). A line drawn coarser than
   *  its own field claims has to say so. */
  cappedSpacingM: number
  /** Vertices in the running draft. */
  draftLen: number
  onCloseDraft: () => void
  onDiscardDraft: () => void
  areaCount: number
  /** The heights mode (§ A16): the two numbers the NEXT drawn area gets, how
   *  many height areas there are, and the walk limit the steepness warning is
   *  measured against. Which gesture is armed is the shared `sub` switch. */
  heightM: number
  onHeightM: (m: number) => void
  falloffM: number
  onFalloffM: (m: number) => void
  heightCount: number
  /** The two walk limits the steepness warning is measured against
   *  (§ A1.3) — the STEP is usually the binding one, see `heightMath`. */
  maxSlopeDeg: number
  maxStepM: number
  /** How coarse the world's relief GRID is right now and the finest it can be,
   *  both straight from the server (`GET /world/height-areas`). 0 = not
   *  answered yet. Shown while the Heights mode is open, as soon as the grid
   *  is coarser than the finest one — see `heightMath.reliefStepNotice`. */
  gridStepM: number
  gridStepDefaultM: number
  /** World props (§ A9a): how many are placed, the server's hard ceiling and
   *  the count from which the badge warns. All three from the server — the
   *  editor never invents a limit of its own. */
  propCount: number
  propMax: number
  propWarnAt: number
  /** The catalog fetch FAILED — an empty palette then means "not loaded",
   *  not "nothing defined", and the way out is Reload, not another click. */
  typesError?: boolean
}

export function TerrainToolbar({
  mode, onPrimary, sub, onSub, types, paintKind, onPaintKind, shape, onShape,
  widthM, onWidth, strokeStyle, onStrokeStyle, spacingM, onSpacingM,
  amplitudeM, onAmplitudeM, cappedSpacingM,
  draftLen, onCloseDraft, onDiscardDraft, areaCount,
  typesError,
  heightM, onHeightM, falloffM, onFalloffM, heightCount, maxSlopeDeg,
  maxStepM, gridStepM, gridStepDefaultM,
  propCount, propMax, propWarnAt,
}: TerrainToolbarProps) {
  const { t } = useI18n()
  const isLine = shape === 'line'
  const primary = primaryOf(mode)
  const drawingHeights = primary === 'heights' && sub === 'new'
  const needFalloff = minFalloffFor(heightM, maxSlopeDeg, maxStepM)
  const nextTooSteep = tooSteep(heightM, falloffM, maxSlopeDeg, maxStepM)
  const stepNotice = reliefStepNotice(gridStepM, gridStepDefaultM)
  const btn = (p: MapPrimary, icon: string, label: string, title: string) => (
    <button
      type="button"
      className={'ga-btn ga-btn-sm' + (primary === p ? ' ga-btn-primary' : '')}
      title={title}
      onClick={() => onPrimary(p)}
    >
      {icon} {label}
    </button>
  )
  const subBtn = (s: MapSub, icon: string, label: string, title: string) => (
    <button
      type="button"
      className={'ga-btn ga-btn-sm' + (sub === s ? ' ga-btn-primary' : '')}
      title={title}
      onClick={() => onSub(s)}
    >
      {icon} {label}
    </button>
  )
  const shapeBtn = (s: PaintShape, icon: string, label: string, title: string) => (
    <button
      type="button"
      className={'ga-btn ga-btn-sm' + (shape === s ? ' ga-btn-primary' : '')}
      title={title}
      onClick={() => onShape(s)}
    >
      {icon} {label}
    </button>
  )
  /** How a line style presents itself. Driven off `STROKE_STYLES`, so the
   *  toolbar offers exactly the styles `decorateStroke` can draw — a fourth
   *  one would appear here by adding it there. */
  const styleWords = (s: StrokeStyle) => (s === 'jagged'
    ? { icon: '⋀', label: t('Jagged'),
      title: t('Triangular spikes of random height, across the line') }
    : s === 'wavy'
      ? { icon: '∿', label: t('Wavy'),
        title: t('A soft wave of random phase and height, across the line') }
      : { icon: '╱', label: t('Straight'),
        title: t('The line exactly as it is clicked') })
  const styleBtn = (s: StrokeStyle) => {
    const w = styleWords(s)
    return (
      <button
        key={s}
        type="button"
        className={'ga-btn ga-btn-sm' + (strokeStyle === s ? ' ga-btn-primary' : '')}
        title={w.title}
        onClick={() => onStrokeStyle(s)}
      >
        {w.icon} {w.label}
      </button>
    )
  }
  return (
    <>
      {/* WHAT is being edited. Three subjects, not four tools: drawing ground
          and reshaping it are the same subject, and listing the two terrain
          gestures here made them look like peers of the location editor. */}
      <span className="ga-terrain-modes">
        {btn('location', '⬚', t('Location'),
          t('Place, move and turn locations'))}
        {btn('terrain', '🖌', t('Terrain'),
          t('Paint the ground: draw new areas, or select one and reshape it'))}
        {btn('heights', '⛰', t('Heights'),
          t('Shape the ground: areas that stand higher or lower than the flat world'))}
        {/* The fourth subject (§ A9a): SINGLE props outside any location. The
            painted ground next door says how densely something grows — only
            this one can say "that rock, there". */}
        {btn('props', '🪵', t('Props'),
          t('Place single props on the world plane: a landmark rock, a signpost, a bench'))}
        {/* The fifth subject: what walkers cannot cross — the world edge,
            and the check whether an area is closed (package "Harte Grenzen"). */}
        {btn('borders', '🧱', t('Borders'),
          t('The world edge, the hard blockers and the enclosure check'))}
        {btn('railways', '🚆', t('Railways'),
          t('Viaducts over the world and the trains on them'))}
        {btn('flights', '🛸', t('Air traffic'),
          t('Drones, flying cars and blimps on their ways'))}
      </span>
      {/* …and WHETHER a click draws or picks. The same two words under both
          subjects: it is the same question, and two vocabularies for it were
          the reason the heights sub-tools read as something else entirely. */}
      {primary === 'location' || primary === 'props' || primary === 'borders' || primary === 'railways' || primary === 'flights' ? null : (
        <span className="ga-terrain-modes">
          {/* Not the pentagon of the shape buttons next to it: "New" is the
              gesture, "Area/Line" is HOW it draws, and one icon for two
              questions makes them look like the same switch. */}
          {subBtn('new', '✚', t('New'), primary === 'heights'
            ? t('Click the outline of a new height area; click the first point again to close it')
            : t('Draw terrain: an area from its outline, or a line with a width'))}
          {subBtn('select', '✋', t('Select'), primary === 'heights'
            ? t('Click a height area to select it, then drag its points')
            : t('Click an area to select it, then drag its points'))}
        </span>
      )}
      {mode === 'borders' || mode === 'railways' || mode === 'flights' ? null : mode === 'props' ? (
        // The cap badge (§ A9a). Both numbers come from the server, so the
        // editor holds no ceiling of its own: it refuses nothing, it only
        // says how close the world is to the one the server will refuse at.
        <span className={'ga-map-toolbar-info'
          + (propWarnAt > 0 && propCount >= propWarnAt ? ' ga-map-chip-warn' : '')}
          title={propWarnAt > 0 && propCount >= propWarnAt
            ? t('Every world prop is its own draw call — from here on the map gets heavier with each one.')
            : undefined}
        >
          {t('{n} of {max} props').replace('{n}', String(propCount))
            .replace('{max}', String(propMax))}
        </span>
      ) : (
        <span className="ga-map-toolbar-info">
          {mode === 'heights'
            ? t('{n} height areas').replace('{n}', String(heightCount))
            : t('{n} areas').replace('{n}', String(areaCount))}
        </span>
      )}

      {mode === 'paint' ? (
        <>
          {/* WHAT the clicks mean, next to the palette that says what they
              paint. Switching drops a running draft (MapTab) — an outline is
              not a centre line, and reading one as the other would move
              ground nobody drew. */}
          <span className="ga-terrain-modes">
            {shapeBtn('area', '⬟', t('Area'),
              t('Click the outline; click the first point again to close it'))}
            {shapeBtn('line', '➜', t('Line'),
              t('Click a centre line; it becomes an area of the width below'))}
          </span>
          {isLine ? (
            <>
              <WidthField widthM={widthM} onWidth={onWidth}
                minM={isBarrierKind(types.find((ty) => ty.kind === paintKind))
                  ? BARRIER_MIN_WIDTH_M : undefined} />
              {/* HOW the centre line runs before it is widened. A river bank
                  drawn with the ruler reads as a canal, and the two numbers
                  are only asked for once there is something to shape — a
                  spacing next to a straight line would be a dead knob. */}
              <span className="ga-terrain-modes">
                {STROKE_STYLES.map((s) => styleBtn(s))}
              </span>
              {strokeStyle === 'straight' ? null : (
                <>
                  <MetreNum
                    label={t('Spacing')}
                    title={t('Roughly how far apart the deflections sit along the line. It is an average, not a raster — every deflection has a size of its own.')}
                    value={spacingM} step={1}
                    min={STROKE_SPACING_MIN_M} max={STROKE_SPACING_MAX_M}
                    onCommit={onSpacingM} />
                  <MetreNum
                    label={t('Swing')}
                    title={t('How far the deflections reach out to either side of the clicked line. The ribbon is that much wider than its width alone.')}
                    value={amplitudeM} step={0.5}
                    min={STROKE_AMPLITUDE_MIN_M} max={STROKE_AMPLITUDE_MAX_M}
                    onCommit={onAmplitudeM} />
                </>
              )}
              {/* One area holds `MAX_POINTS` outline points and every centre
                  point costs two of them, so a line long enough to overrun
                  that is drawn coarser instead of being refused on save — and
                  says so, because a line drawn coarser than its own field
                  claims is the kind of silence that gets read as a broken
                  knob. It takes some three kilometres of `wavy` river to get
                  here. */}
              {cappedSpacingM > 0 ? (
                <span className="ga-map-arm warn"
                  title={t('An area may hold {max} outline points, and every point of the centre line spends two of them. The line still gets its style — just at the closest spacing that fits. Shorten the line or set a wider spacing to draw the one you asked for.')
                    .replace('{max}', String(MAX_POINTS))}>
                  {t('Too many deflections for one area — this line is drawn with one every {n} m.')
                    .replace('{n}', String(Math.round(cappedSpacingM * 10) / 10))}
                </span>
              ) : null}
            </>
          ) : null}
        </>
      ) : null}

      {/* The palette and the way into the type editor. The CHIPS only mean
          something while painting (they arm the next stroke), but the link is
          the only door to passability, speed, surface and the move animation
          of a type — and one edits those while looking at the area one drew,
          not while holding a brush (user finding 2026-08-13: the button was
          reachable in Paint alone). */}
      {mode === 'paint' || mode === 'edit-area' ? (
        <span className="ga-terrain-palette">
          {mode !== 'paint' ? null : types.length === 0 ? (
            <span className="ga-map-tray-empty">
              {typesError
                ? t('Terrain types could not be loaded — retry via Reload')
                : t('No terrain types')}
            </span>
          ) : types.map((ty) => (
            <TypeChip key={ty.kind} type={ty} armed={ty.kind === paintKind}
              onPick={() => onPaintKind(ty.kind)} />
          ))}
          {/* The vocabulary is EDITED in its own tab (Terrain), not in a modal
              over the canvas: a ground has five aspects and a dozen fields,
              and the palette is where one notices the vocabulary is missing
              something — not where one wants to author it. The link is a plain
              hash href, which is exactly how this app switches tabs. */}
          <a className="ga-btn ga-btn-sm" href="#/terrain"
            title={t('Open the Terrain tab — add kinds or change colour, surface, passability, speed and relief')}>
            {t('Manage terrain types')}
          </a>
        </span>
      ) : null}

      {mode === 'paint' ? (
        <span className={'ga-map-arm' + (paintKind ? '' : ' warn')}>
            {!paintKind
              ? (typesError
                ? t('Terrain types could not be loaded — retry via Reload')
                : t('Pick a terrain type first'))
              : draftLen === 0
                ? (isLine
                  ? t('Click the map to set the first point of the line')
                  : t('Click the map to set the first point'))
                : (isLine
                  // A line is OPEN: there is no first point to come back to,
                  // so the way to end it has to be said outright.
                  ? t('{n} of {max} points — double-click or Enter finishes the line, Escape discards')
                    .replace('{n}', String(draftLen))
                    .replace('{max}', String(MAX_STROKE_POINTS))
                  : t('{n} of {max} points — click the first one to close, Escape discards')
                    .replace('{n}', String(draftLen))
                    .replace('{max}', String(MAX_DRAFT_POINTS)))}
            {draftLen > 0 ? (
              <>
                <button type="button" className="ga-btn ga-btn-sm"
                  disabled={draftLen < (isLine ? MIN_STROKE_POINTS : MIN_POINTS)}
                  onClick={onCloseDraft}
                  title={isLine
                    ? t('Turn the line into an area; the map’s Save stores it')
                    : t('Close the ring; the map’s Save stores the area')}>
                  {isLine ? t('Finish') : t('Close')}
                </button>
                <button type="button" className="ga-btn ga-btn-sm"
                  onClick={onDiscardDraft}>
                  {t('Discard')}
                </button>
              </>
            ) : null}
        </span>
      ) : null}

      {/* HOW COARSE THE GROUND'S OVERVIEW GRID IS, permanently, while heights
          are being edited (finding 14). Nobody sets this number — the server
          doubles it until the grid over the whole painted extent fits its
          point budget, so one area drawn far out flattens the small hills of
          every other one. It only appears once the grid IS coarser than the
          finest, which is the state nothing else on screen shows.
          WHAT IT COSTS IS THE DISTANCE, and only that, since the relief is
          delivered twice (§ A16.3): the fine tiles every rule and the near
          ground read are never coarsened. The sentence says so, because a
          warning that sounded like "your world is now walked on a 32 m grid"
          would send the author hunting for a problem that is not there. */}
      {mode === 'heights' && stepNotice ? (
        <span className="ga-map-arm warn" title={t('The relief grid is one shared raster over everything painted in the world. The further apart those areas lie, the coarser it has to be to stay inside the server’s point budget — and support points are what carries a hill. Since the relief is delivered twice, this coarsens the distant view alone: every rule and the ground near a character read the fine height tiles.')}>
          {t('World relief overview step is now {n} m (painted extent forces a coarser grid) — details under {d} m vanish from the DISTANT view; walk rules and the near ground always read the fine height tiles.')
            .replace('{n}', String(stepNotice.stepM))
            .replace('{d}', String(stepNotice.lostUnderM))}
        </span>
      ) : null}

      {mode === 'heights' ? (
        <>
          {drawingHeights ? (
            <>
              <MetreNum
                label={t('Height')}
                title={t('How high the ground stands inside the new area. Negative digs a hollow.')}
                value={heightM} step={0.5}
                min={-HEIGHT_MAX_M} max={HEIGHT_MAX_M} onCommit={onHeightM} />
              <MetreNum
                label={t('Ramp')}
                title={t('Over how many metres before the outline the ground climbs to that height. 0 = a wall at the edge.')}
                value={falloffM} step={0.5}
                min={0} max={FALLOFF_MAX_M} onCommit={onFalloffM} />
              <span className={'ga-map-arm' + (nextTooSteep ? ' warn' : '')}>
                {nextTooSteep
                  ? t('This ramp is too steep for walkers — it needs {n} m or more')
                    .replace('{n}', String(needFalloff))
                  : draftLen === 0
                    ? t('Click the map to set the first point')
                    : t('{n} of {max} points — click the first one to close, Escape discards')
                      .replace('{n}', String(draftLen))
                      .replace('{max}', String(MAX_DRAFT_POINTS))}
                {draftLen > 0 ? (
                  <>
                    <button type="button" className="ga-btn ga-btn-sm"
                      disabled={draftLen < MIN_POINTS}
                      onClick={onCloseDraft}
                      title={t('Close the ring; the map’s Save stores the height area')}>
                      {t('Close')}
                    </button>
                    <button type="button" className="ga-btn ga-btn-sm"
                      onClick={onDiscardDraft}>
                      {t('Discard')}
                    </button>
                  </>
                ) : null}
              </span>
            </>
          ) : (
            <span className="ga-map-arm">
              {t('Click a height area to select it')}
            </span>
          )}
        </>
      ) : null}
    </>
  )
}

export interface TerrainLayerHintProps {
  /** The kind unpainted ground has, named for a reader: the catalog's name for
   *  `terrain.default_kind`, or the bare kind when the catalog has no entry
   *  for it. Empty until both answers are in — the sentence then drops the
   *  clause instead of naming a kind nobody confirmed. */
  defaultKindName: string
  /** The long explanation, open or not. The state lives in `MapTab` on
   *  purpose: this block is unmounted whenever the mode is not `paint`, and
   *  help that closed itself every time the user looked at a location would
   *  have to be found a second time. */
  open: boolean
  onOpen: (open: boolean) => void
}

/**
 * What painting DOES to the ground, said out loud — a line under the toolbar,
 * plus the long version behind the "?".
 *
 * It belongs to the paint mode and nowhere else: this is the one place where
 * the layer model becomes an actual decision, because the next ring will sit
 * ON something. Its own block under the toolbar rather than another item in
 * it — a sentence wedged between a palette and a button reflows into a column
 * two words wide and is not read.
 *
 * Read-only, all of it: nothing in here changes the map.
 */
export function TerrainLayerHint({ defaultKindName, open, onOpen }: TerrainLayerHintProps) {
  const { t } = useI18n()
  return (
    <div className="ga-terrain-guide">
      <div className="ga-terrain-hint">
        <span>
          {defaultKindName
            ? t('Areas may overlap — the topmost wins; unpainted ground is {kind}. Reorder via the selection chip.')
              .replace('{kind}', defaultKindName)
            : t('Areas may overlap — the topmost wins. Reorder via the selection chip.')}
        </span>
        <button type="button" className="ga-terrain-help-btn"
          aria-expanded={open}
          title={t('How terrain layers and the line tool work')}
          onClick={() => onOpen(!open)}>
          ?
        </button>
      </div>
      {open ? (
        <div className="ga-terrain-help">
          <p>{t('Every area sits on a layer of its own: where two of them overlap, only the topmost one counts — for the colour on the map and for the answer the server gives about that spot.')}</p>
          <p>{t('Ground nobody painted keeps the default kind, so there is no need to paint a base layer under everything else.')}</p>
          <p>{t('Select an area and use “Bring forward” or “Send back” in its chip to move it one layer at a time.')}</p>
          <p>{t('The Line tool reads your clicks as a centre line and turns it into an area of the width you set; you then edit that area by its centre-line points and its width, not by its outline, until you convert it into an ordinary area.')}</p>
          <p>{t('A jagged or wavy line hangs deflections of random size off that centre line before it is widened — the spacing and the swing say how far apart and how far out. The line is set for the NEXT stroke; an area keeps the style it was drawn with.')}</p>
        </div>
      ) : null}
    </div>
  )
}

/**
 * WHAT A WATER AREA SAYS ABOUT ITSELF (§ A16.3, addendum "Ein Wasser-Gesetz").
 *
 * A lake used to be the one surface in this world that was FLAT, and until the
 * bake knew that, distant terrain kept poking through it: the mirror was drawn
 * on one raster and the ground under it on another, so a coarse level of
 * detail put a green ridge where the near view had water. The bake now presses
 * the bed to `level − depth` under the whole polygon and ramps it back to the
 * untouched land over the shore width, and "is the ground under the water?"
 * has a single answer at every distance.
 *
 * SINCE W1 THE MIRROR IS A PROFILE, not a number. A FLOW DIRECTION tilts it
 * along the flow axis between an upstream and a downstream level, and every
 * one of those two ends may be left open — the rim median of that end's third
 * of the polygon answers then, and the read-back line names what the bake
 * really used. No flow direction = still water = one constant level, the lake
 * of every round before this one.
 *
 * AND SINCE W4a AN AREA DRAWN AS A LINE FLOWS ALONG THAT LINE, so this panel
 * offers EXACTLY ONE flow control and which one depends on the area:
 *
 * * drawn with the line tool → the three-way choice (still / along the line /
 *   against it, `meta.flow_along`), because a river bends and one bearing
 *   cannot say where a meander runs;
 * * an ordinary polygon → the bearing field of W1 (`meta.flow_dir_deg`), which
 *   is the straight axis such an area has and nothing more.
 *
 * NEVER BOTH, and not only for tidiness: the bake lets the line win over the
 * bearing (`heightfield.is_flowing`), so a visible degree field on a drawn
 * river would be a control that changes nothing. The other way round it would
 * be worse — a bearing left over from before the line was drawn keeps flowing
 * the area while the panel says "still" — so the three-way choice CLEARS
 * `flow_dir_deg` whenever it writes.
 *
 * EVERY FIELD MAY BE EMPTY, and empty is the normal state. Depth and shore
 * ramp then come from the KIND (the placeholder names the number in force),
 * the level from the rim, and the bed from the bare world.
 *
 * THE THREE METRE FIELDS ARE TYPED, NOT SWEPT (user request 2026-08-23). A
 * water level is a world height somebody reads off the terrain, a depth and a
 * shore ramp are numbers somebody knows — none of the three is found by
 * dragging, and the track only ate the room the number needed. They keep their
 * clamps, their steps and their "empty = the kind/the rim decides" state; only
 * the slider is gone (`SliderInput slider={false}`). With it goes the level's
 * ±10 m window around an already-set level, which existed so a DRAG could still
 * trim centimetres there: as a clamp on a TYPED field it would refuse the very
 * number the field is for (a lake moved from 2 m to 40 m would silently land at
 * 12). The level therefore accepts the whole world height range, set or not.
 */
function WaterFields({ water, profile, hasLine, kindType, typeList, onWater }: {
  water: TerrainWater
  /** The bake's own mirror for this area (server output) — the read-back of
   *  the two end levels where the author left them open. */
  profile: TerrainWaterProfile | null
  /** Was this area DRAWN AS A LINE (`meta.stroke`)? Then it has an axis of its
   *  own and flows along it; otherwise it is a polygon with a bearing. */
  hasLine: boolean
  /** The area's own terrain type: it carries the depth/ramp DEFAULTS the
   *  empty fields fall back to. */
  kindType: TerrainType | undefined
  /** The whole catalog, for the bed-kind picker. */
  typeList: TerrainType[]
  onWater: (patch: Partial<TerrainWater>) => void
}) {
  const { t } = useI18n()
  const level = water.water_level
  // The two numbers in force where this area authors none — the KIND's, never
  // the module's, so the placeholder shows what the bake will really do.
  const kindDefaults = waterKindDefaults(kindType)
  const flow = water.flow_dir_deg
  // DOES THIS WATER FLOW AT ALL? — the same rule the bake uses
  // (`heightfield.is_flowing`), read off the two authoring fields: a drawn line
  // flows when it says so, a polygon flows when it carries a bearing. Only then
  // is a flow SPEED a control at all: a lake reads `uSpeed`, the kind's
  // still-water dial, and this number would change nothing on it.
  const flowing = hasLine ? !!water.flow_along : flow !== undefined
  // A bed kind the catalog no longer holds stays SELECTABLE, the way a missing
  // surface texture does: it is a legitimate reference to a ground that may
  // come back, and dropping it from the list would rewrite the area on the
  // next save. Water kinds are not offered — a bed of water is a second lake
  // under the first one, and the layer bake would paint one over the other.
  const bed = water.bed_kind || ''
  const bedUnlisted = !!bed && !typeList.some((ty) => ty.kind === bed)
  return (
    <>
      <div className="ga-map-chip-row">
        <SliderInput
          label={t('Water level (m)')}
          title={t('The height the water surface stands at, as a world height in metres. Empty = the server pins it to the median height along the rim of this area.')}
          value={level}
          fallback={0}
          slider={false}
          min={-HEIGHT_MAX_M} max={HEIGHT_MAX_M} step={0.05} fineStep="any"
          clearable placeholder={t('auto (rim)')}
          onChange={(v) => onWater({ water_level: v })}
          onClear={() => onWater({ water_level: undefined })}
          readback={level === undefined
            ? <span className="ga-map-chip-label">{t('auto (rim)')}</span>
            : null}
        />
      </div>
      <div className="ga-map-chip-row">
        <SliderInput
          label={t('Depth (m)')}
          title={t('How far the bed is carved below the water surface. Empty = the depth this terrain kind defaults to.')}
          value={water.water_depth_m}
          fallback={kindDefaults.depthM}
          slider={false}
          min={WATER_DEPTH_MIN_M} max={WATER_DEPTH_MAX_M} step={0.1}
          fineStep="any"
          clearable placeholder={String(kindDefaults.depthM)}
          onChange={(v) => onWater({ water_depth_m: v })}
          onClear={() => onWater({ water_depth_m: undefined })}
        />
        <SliderInput
          label={t('Shore ramp (m)')}
          title={t('Over how many metres the bed climbs back to the untouched land at the water’s edge. 0 = a wall at the shore. Empty = the ramp this terrain kind defaults to.')}
          value={water.shore_ramp_m}
          fallback={kindDefaults.rampM}
          slider={false}
          min={SHORE_RAMP_MIN_M} max={SHORE_RAMP_MAX_M} step={0.5}
          fineStep="any"
          clearable placeholder={String(kindDefaults.rampM)}
          onChange={(v) => onWater({ shore_ramp_m: v })}
          onClear={() => onWater({ shore_ramp_m: undefined })}
        />
      </div>
      {/* THE FLOW — the one control that turns a lake into a river, and which
          one it is depends on what the area IS (W4a). A drawn line flows along
          itself; a polygon flows along a bearing. Exactly one of the two is on
          screen, never both. */}
      {hasLine ? (
        <>
          <div className="ga-map-chip-row">
            <span className="ga-map-chip-label">{t('Flow')}</span>
            <select
              className="ga-input"
              style={{ flex: 1, minWidth: 0 }}
              value={water.flow_along || ''}
              title={t('Which way this water runs along the line it was drawn as. The mirror falls from knot to knot down that line and the ripples follow every bend.')}
              onChange={(e) => onWater({
                flow_along: (e.target.value || undefined) as FlowAlong | undefined,
                // The bearing of W1 is the straight axis this line replaced.
                // The bake ignores it here, so leaving it stored would be a
                // number that acts on nothing — except when the choice goes
                // back to "still", where it would keep the area flowing behind
                // the panel's back. It goes, either way.
                flow_dir_deg: undefined,
              })}
            >
              <option value="">{t('Still')}</option>
              <option value="forward">{t('Along the line')}</option>
              <option value="reverse">{t('Against the line')}</option>
            </select>
          </div>
          <div className="ga-map-chip-row ga-map-chip-label">
            {t('This area was drawn as a line, so its own centre line is the flow axis — “along” runs in the order the points were drawn, “against” the other way. The arrows on the map follow it bend by bend, and the water level falls from one line point to the next; it never runs uphill.')}
          </div>
        </>
      ) : (
        <div className="ga-map-chip-row">
          <SliderInput
            label={t('Flow direction (°)')}
            title={t('Which way this water flows, as a bearing in degrees: 0° south, 90° east, 180° north, 270° west. It tilts the mirror between an upstream and a downstream level and points the ripples the same way. Empty = still water — one level everywhere, which is what a lake is.')}
            value={flow}
            fallback={0}
            min={FLOW_DIR_MIN_DEG} max={FLOW_DIR_MAX_DEG} step={5} fineStep="any"
            clearable placeholder={t('still')}
            unit="°"
            onChange={(v) => onWater({ flow_dir_deg: v })}
            onClear={() => onWater({ flow_dir_deg: undefined })}
            readback={
              <span className="ga-map-chip-label">
                {flow === undefined ? t('still water (lake)') : flowCompass(flow)}
              </span>
            }
          />
        </div>
      )}
      {/* HOW FAST IT RUNS (finding 2026-08-23 no. 2, `meta.flow_speed_m_s`).
          ONLY ON FLOWING WATER, and that is not tidiness: the shader reads the
          still-water dial on a lake, so this number would sit there doing
          nothing at all. It is an OVERRIDE — empty means the water's surface
          KIND answers, which is where a world speeds up every river at once.
          A number left behind by an area that has since been set back to
          "still" is NOT cleared: unlike the bearing of W4a it acts on nothing
          while the water stands, and it is the speed the author picked for the
          moment the flow comes back. */}
      {flowing ? (
        <>
          <div className="ga-map-chip-row">
            <SliderInput
              label={t('Flow speed (m/s)')}
              title={t('How fast this one water runs, in metres per second. Empty = the speed of its surface kind. It changes the ripple and nothing else — the bed, the mirror and the flow direction stay exactly as they are.')}
              value={water.flow_speed_m_s}
              fallback={FLOW_SPEED_DEFAULT_M_S}
              slider={false}
              min={FLOW_SPEED_MIN_M_S} max={FLOW_SPEED_MAX_M_S} step={0.01}
              clearable
              placeholder={t('kind ({n} m/s)')
                .replace('{n}', String(FLOW_SPEED_DEFAULT_M_S))}
              unit="m/s"
              onChange={(v) => onWater({ flow_speed_m_s: v })}
              onClear={() => onWater({ flow_speed_m_s: undefined })}
            />
          </div>
          <div className="ga-map-chip-row ga-map-chip-label">
            {t('Empty = the flow speed of this water’s surface kind ({n} m/s unless that kind was dialled elsewhere), so one setting speeds up every river of a world and this field is for the single torrent that differs. 0 stops the current without turning the water into a lake.')
              .replace('{n}', String(FLOW_SPEED_DEFAULT_M_S))}
          </div>
        </>
      ) : null}
      {/* WHAT THE BAKE READ BACK. Where the author leaves an end open, the rim
          median of that third answers — a number only the server can compute,
          so it is shown rather than re-derived here.
          FLOWING IS "AT LEAST TWO KNOTS", once and for both kinds of area: the
          profile's axis is one knot for still water, so the very same test
          covers the bearing river of W1 and the drawn one of W4a without this
          panel reading either authoring field a second time. */}
      {profile && profile.axis.length >= 2 ? (
        <div className="ga-map-chip-row ga-map-chip-label">
          {t('The bake carves this water from {up} m upstream down to {down} m downstream.')
            .replace('{up}', profile.level_up.toFixed(2))
            .replace('{down}', profile.level_down.toFixed(2))}
        </div>
      ) : null}
      {/* THE KNOTS THEMSELVES — the levels the bake measured along the line, in
          flow order. On a bent river the two ends above say almost nothing:
          they cannot show that the middle of the run sits between them, nor
          that it never climbs back (the bake's running minimum). This does,
          and it is READ-ONLY — every one of these numbers is derived from the
          ground the line crosses, and the only knots an author may set are the
          two ends, through the level fields above.
          SINCE W5b THE COUNT IS THE GROUND'S, not the author's: the bake
          samples the drawn line every 2 m and keeps a knot wherever the mirror
          bends, so a river over broken ground can carry dozens. A chip row is
          not a table — past LEVEL_CHIPS_MAX the ends are shown with the count
          of what lies between them, and the shape is read on the map. */}
      {profile && profile.axis.length >= 2 ? (
        <div className="ga-map-chip-row ga-map-chip-label">
          {profile.axis.length <= LEVEL_CHIPS_MAX
            ? t('Levels along the line: {levels} m')
              .replace('{levels}', profile.axis
                .map((knot) => knot[3].toFixed(1)).join(' → '))
            : t('Levels along the line: {head} → … → {tail} m ({n} knots)')
              .replace('{head}', profile.axis.slice(0, LEVEL_CHIPS_HEAD)
                .map((knot) => knot[3].toFixed(1)).join(' → '))
              .replace('{tail}', profile.axis.slice(-LEVEL_CHIPS_HEAD)
                .map((knot) => knot[3].toFixed(1)).join(' → '))
              .replace('{n}', String(profile.axis.length))}
        </div>
      ) : null}
      {/* THE BED — what the layer bake paints UNDER this water. Since W1 a
          water layer never paints its own texture on the ground: the mirror is
          its own surface above, and painting the lake twice had the two work
          against each other. */}
      <div className="ga-map-chip-row">
        <span className="ga-map-chip-label">{t('Bed kind')}</span>
        <select
          className="ga-input"
          style={{ flex: 1, minWidth: 0 }}
          value={bed}
          title={t('Which ground the bake paints under this water — sand, gravel, rock. Empty = the bare world, the ground that is there anyway.')}
          onChange={(e) => onWater({ bed_kind: e.target.value || undefined })}
        >
          <option value="">{t('— bare world —')}</option>
          {bedUnlisted ? (
            <option value={bed}>{`${bed} ${t('(missing)')}`}</option>
          ) : null}
          {typeList.filter((ty) => !isWaterKind(ty)).map((ty) => (
            <option key={ty.kind} value={ty.kind}>{ty.name || ty.kind}</option>
          ))}
        </select>
      </div>
      <div className="ga-map-chip-row ga-map-chip-label">
        {t('This keeps terrain from poking through the water at any distance: the world height field is carved down to the water level minus the depth and ramped back up to the land over the shore width, so every level of detail stays below the same mirror. Depth and shore ramp are empty until this one area needs its own — the terrain kind answers otherwise, and the level comes from the rim.')}
      </div>
    </>
  )
}

/**
 * HOW BUMPY THIS ONE AREA IS (§ A16.2) — two numbers, typed, not swept.
 *
 * The micro-relief is BAKED into the world heightfield: random small hills
 * wherever this area lies, in the one field the walk rules, the server gate and
 * both renderers read. Nothing renders it separately, so what is set here moves
 * the ground itself, exactly as a height area does.
 *
 * IT IS A PROPERTY OF THIS AREA, NOT OF ITS KIND (decision 2026-08-23), which
 * is why the fields live in this panel and not in the Terrain tab any more. A
 * kind-level amplitude made every meadow of a world equally bumpy; "grass" can
 * now be a rolling upland in one place and a flat pasture in the next. The
 * pattern still comes from the kind (the noise seed is a hash of its name), so
 * two neighbouring areas of one kind with the same two numbers still have no
 * seam between them.
 *
 * EMPTY IS THE NORMAL STATE: no amplitude = flat ground, no wave = the server's
 * 32 m swell. The numbers go out UNCLAMPED — the server clamps and the panel
 * refills from what it stored, so a typed 5 comes back as the stored 2.
 *
 * THE STEEPNESS WARNING under them is informative and clamps nothing: from
 * `tile_step_m · tan(max_slope_deg) / 2` on, the worst flank the noise can
 * build between two support points is steeper than the walk gate lets anybody
 * climb, and single spots of this ground turn into obstacles. Both numbers come
 * from the server; without them the line simply says nothing.
 */
function ReliefFields({ relief, warnAmpM, onRelief }: {
  relief: TerrainRelief
  /** From which amplitude the hills outclimb the walk gate, in metres — or
   *  null while the server has not answered the two numbers it is made of. */
  warnAmpM: number | null
  onRelief: (patch: Partial<TerrainRelief>) => void
}) {
  const { t } = useI18n()
  const amp = relief.relief_amplitude_m
  // The typed value is CLAMPED before it is judged, exactly as the server will
  // store it: warning about a typed 5 would name a ground nobody ever gets.
  const ampClamped = amp === undefined
    ? undefined
    : Math.min(RELIEF_AMP_MAX_M, Math.max(RELIEF_AMP_MIN_M, amp))
  const steep = warnAmpM !== null && ampClamped !== undefined
    && ampClamped > warnAmpM
  return (
    <>
      <div className="ga-map-chip-row">
        {/* step 0.1: the number field's up/down arrows walk in tenths of a
            metre (user 2026-08-23) — with fineStep "any" the browser stepped
            them by a whole metre. Typing stays free: commit rounds to the
            step's decimals, which one decimal is. */}
        <SliderInput
          label={t('Relief amplitude (m)')}
          title={t('How high the random small hills of this area stand, in metres. It is baked into the world heightfield, so figures walk over it. Empty = flat ground.')}
          value={amp}
          fallback={0}
          slider={false}
          min={RELIEF_AMP_MIN_M} max={RELIEF_AMP_MAX_M} step={0.1}
          clearable placeholder={t('flat')}
          onChange={(v) => onRelief({ relief_amplitude_m: v })}
          onClear={() => onRelief({ relief_amplitude_m: undefined })}
        />
        <SliderInput
          label={t('Relief wavelength (m)')}
          title={t('How wide ONE swell of those hills is, in metres — small values make a choppy field, large ones a gentle roll. Empty = the server’s {n} m.')
            .replace('{n}', String(RELIEF_WAVE_DEFAULT_M))}
          value={relief.relief_wave_m}
          fallback={RELIEF_WAVE_DEFAULT_M}
          slider={false}
          min={RELIEF_WAVE_MIN_M} max={RELIEF_WAVE_MAX_M} step={1}
          fineStep="any"
          clearable placeholder={String(RELIEF_WAVE_DEFAULT_M)}
          onChange={(v) => onRelief({ relief_wave_m: v })}
          onClear={() => onRelief({ relief_wave_m: undefined })}
        />
        {/* OCTAVES (terrain look stage 2): finer layers of the same hills on
            top, each half as wide and half as high; the server keeps the sum
            inside the amplitude, so this never makes the ground taller. Empty
            and 1 are the same single swell — the server stores no key for 1. */}
        <SliderInput
          label={t('Relief octaves')}
          title={t('How many layers of hills lie on top of each other: 1 = one smooth swell, more adds finer bumps (each half as wide and half as high) for rougher, more natural ground. The total never exceeds the amplitude. Empty = 1.')}
          value={relief.relief_octaves}
          fallback={1}
          slider={false}
          min={1} max={RELIEF_OCTAVES_MAX} step={1}
          clearable placeholder="1"
          onChange={(v) => onRelief({ relief_octaves: v })}
          onClear={() => onRelief({ relief_octaves: undefined })}
        />
      </div>
      {steep ? (
        <div className="ga-map-chip-row ga-map-chip-warn">
          {t('Above ~{max} m the random hills get steeper than walkers can climb — spots of this area become impassable.')
            .replace('{max}', (warnAmpM as number).toFixed(2))}
        </div>
      ) : null}
    </>
  )
}

export interface TerrainAreaChipProps {
  area: TerrainArea
  types: Record<string, TerrainType>
  /** The catalog in display order, for the kind palette. */
  typeList: TerrainType[]
  /** The catalog fetch FAILED — then NO area can be named and the hint must
   *  say that, instead of blaming every single one of them on the user. */
  typesError?: boolean
  /** The area's stroke recipe, already CHECKED (`MapTab.readStroke`) — null
   *  for an ordinary painted area. */
  stroke: TerrainStroke | null
  onKind: (kind: string) => void
  /** Move one layer up (+1) or down (−1). */
  onZOrder: (delta: number) => void
  /** New width for a stroke area — the polygon is regenerated from it. */
  onWidth: (m: number) => void
  /** The rows along a stroke area's centre line (`meta.stroke.along`). */
  onAlong: (entries: TerrainAlongEntry[]) => void
  /** What this area GROWS (`meta.scatter`, already checked by the caller) and
   *  the prop library its model picker offers. */
  scatter: TerrainScatterEntry[]
  props: PropRef[]
  /** The area's water numbers, already CHECKED (`mapTypes.readWater`). Only
   *  an area of a WATER KIND (`meta.water`) shows them; every other one
   *  carries an empty object and the chip says nothing about water. */
  water: TerrainWater
  /** The bake's own mirror for this area (`meta.water_profile`, server
   *  output) — null for still water and for anything that is not water. */
  waterProfile: TerrainWaterProfile | null
  /** The area's own MICRO-RELIEF, already CHECKED (`mapTypes.readRelief`).
   *  Every area may carry it — it is the shape's property, not the kind's. */
  relief: TerrainRelief
  /** From which amplitude those hills outclimb the walk gate, in metres
   *  (`heightMath.reliefWarnAmpM` out of the server's own two numbers), or
   *  null while the server has not answered them. */
  reliefWarnAmpM: number | null
  /** The preview colour of the n-th entry — the same one the map draws. */
  scatterColor: (index: number) => string
  onScatter: (entries: TerrainScatterEntry[]) => void
  /** Write one or more water numbers. `undefined` in the patch DROPS the key,
   *  which hands the field back to the server's default. */
  onWater: (patch: Partial<TerrainWater>) => void
  /** The same for the two relief numbers — `undefined` DROPS the key, which is
   *  how "flat" and "the default wave" are written. */
  onRelief: (patch: Partial<TerrainRelief>) => void
  /** What this area is CALLED (`meta.label`) — free text, and the only thing
   *  an NPC living here is told about its home (spec § E3.2). */
  label: string
  /** Who should be standing around here, already CHECKED
   *  (`mapTypes.readNpcSlots`). */
  npcSlots: NpcSlot[]
  onLabel: (label: string) => void
  onNpcSlots: (slots: NpcSlot[]) => void
  /** The area's own `applies_inside_places` (undefined = the kind's default)
   *  and its writer — `undefined` DROPS the key. Only offered on an overlay. */
  insidePlaces: boolean | undefined
  onInsidePlaces: (value: boolean | undefined) => void
  /** Drop `meta.stroke` and keep the polygon: the area becomes an ordinary
   *  one, editable point by point. One way, hence the confirmation. */
  onConvert: () => void
  onDelete: () => void
  onClose: () => void
}

/**
 * The selected area, floating over the canvas — the same chip pattern the
 * location selection uses. Deleting needs no confirmation of its own: it
 * changes the local draft, and the toolbar's Discard is the one way back from
 * every unsaved change at once (plan-map-save-batch.md). Converting a line to
 * an area still arms one: it drops the recipe that made the shape, and once
 * that is saved there is no way back to the line.
 *
 * An area whose kind the catalog no longer knows can only do ONE thing: get a
 * kind. Every other write is a full replace whose unknown `kind` the server
 * rejects before it reads anything else, so reshaping and re-layering are shut
 * off — and the chip SAYS why instead of leaving three dead buttons to be
 * discovered by clicking them. Deleting stays open: erasing needs no kind, and
 * it is the other honest answer to an area nobody can name any more.
 *
 * A STROKE area is the same area with a recipe attached. Its chip counts the
 * line's points instead of the polygon's (those are what the handles edit),
 * carries the width, and offers the one-way exit: converting it drops the
 * recipe, keeps the polygon and hands the outline back to the point editor.
 *
 * What the area GROWS is edited here too (finding B17), folded away until
 * asked for — see `ScatterEditor`.
 *
 * …and WHO LIVES HERE (spec § E3.2), folded away the same way: an area may
 * carry NPC slots exactly as a location does, and the ones it spawns take the
 * polygon itself as their home. That is what the LABEL is for — it is the one
 * word those NPCs are told about where they are, which is why the server
 * refuses to store slots on an unnamed area and the field says so here.
 */
export function TerrainAreaChip({
  area, types, typeList, typesError, stroke, scatter, props, water,
  waterProfile, relief, reliefWarnAmpM, scatterColor, label, npcSlots,
  insidePlaces,
  onKind, onZOrder, onWidth, onAlong, onScatter, onWater, onRelief, onLabel,
  onNpcSlots, onInsidePlaces, onConvert, onDelete, onClose,
}: TerrainAreaChipProps) {
  const { t } = useI18n()
  const [convArmed, setConvArmed] = useState(false)
  const [scatterOpen, setScatterOpen] = useState(false)
  const [slotsOpen, setSlotsOpen] = useState(false)
  const known = types[area.kind]
  return (
    <div className="ga-map-chip">
      <div className="ga-map-chip-head">
        <span className="ga-terrain-swatch"
          style={{ background: typeColor(types, area.kind) }} />
        <strong>{known?.name || area.kind}</strong>
        {stroke ? <span className="ga-map-chip-tag">{t('line')}</span> : null}
        {/* WHICH line, when it is not the plain one. The style is set for the
            NEXT line in the toolbar; here it is a read-out, so an area whose
            outline nobody can place any more can at least be recognised. */}
        {stroke && stroke.style && stroke.style !== 'straight' ? (
          <span className="ga-map-chip-tag">
            {stroke.style === 'jagged' ? t('jagged') : t('wavy')}
          </span>
        ) : null}
        {/* Layering sits in the header as two arrows, right next to the close
            button: it is the one action used again and again while stacking
            areas, and a full button row buys it nothing. The disabled state is
            the same one every other write carries — an area whose kind the
            catalog no longer knows cannot be re-layered either. */}
        <button type="button" className="ga-modal-close ga-map-chip-z"
          disabled={!known}
          title={t('Bring forward') + ' — ' + t('Draw this area over the ones around it')}
          aria-label={t('Bring forward')}
          onClick={() => onZOrder(1)}>↑</button>
        <button type="button" className="ga-modal-close ga-map-chip-z"
          disabled={!known}
          title={t('Send back') + ' — ' + t('Draw this area under the ones around it')}
          aria-label={t('Send back')}
          onClick={() => onZOrder(-1)}>↓</button>
        <button type="button" className="ga-modal-close"
          title={t('Clear selection')} onClick={onClose}>×</button>
      </div>
      <div className="ga-map-chip-row">
        {known ? (
          <span>
            {stroke
              ? t('{n} line points · {m} in the outline')
                .replace('{n}', String(stroke.points.length))
                .replace('{m}', String(area.polygon.length))
              : t('{n} points').replace('{n}', String(area.polygon.length))}
          </span>
        ) : (
          <span className="ga-map-chip-warn">
            {t('Unknown terrain type “{kind}”').replace('{kind}', area.kind)}
          </span>
        )}
        <span className="ga-map-chip-pos">{t('layer {n}').replace('{n}', String(area.z_order))}</span>
      </div>
      {/* HOW MUCH GROUND THIS AREA COVERS. The point count says how the shape
          is BUILT and nothing about how big it is — a four-corner rectangle can
          be a courtyard or a whole valley — and the size is what a scatter
          density (per 100 m²), a bake cost and a walk across it are read
          against. Every kind of area, not just water: it is geometry, and the
          kind has no say in it. For an area drawn as a LINE this is the
          generated ribbon, which is the ground it really covers; its centre
          line has no area at all. */}
      <div className="ga-map-chip-row ga-map-chip-label">
        {t('Area: {area}').replace('{area}',
          formatAreaM2(polygonAreaM2(area.polygon)))}
      </div>
      {stroke && known ? (
        <>
          <div className="ga-map-chip-row">
            <WidthField widthM={stroke.width_m} onWidth={onWidth}
              minM={isBarrierKind(known) ? BARRIER_MIN_WIDTH_M : undefined} />
          </div>
          {isBarrierKind(known) ? (
            <div className="ga-map-chip-row ga-map-chip-label">
              {t('A barrier line is at least {min} m wide (a person is about 0.5 m across) — a thinner ribbon slips between the walk grid’s sample points. Now {w} m.')
                .replace('{min}', String(BARRIER_MIN_WIDTH_M))
                .replace('{w}', String(stroke.width_m))}
            </div>
          ) : null}
          <div className="ga-map-chip-row">
            <span className="ga-map-chip-label">{t('Along the line')}</span>
          </div>
          <AlongEditor entries={stroke.along ?? []} widthM={stroke.width_m}
            props={props} colorOf={(i) => scatterColor(scatter.length + i)}
            onChange={onAlong} />
        </>
      ) : null}
      <div className="ga-map-chip-row">
        <span className="ga-map-chip-label">{t('Type')}</span>
      </div>
      <div className="ga-terrain-palette">
        {typeList.map((ty) => (
          <TypeChip key={ty.kind} type={ty} armed={ty.kind === area.kind}
            onPick={() => onKind(ty.kind)} />
        ))}
      </div>
      {/* THE WATER MIRROR (§ A16.3, W1). Not folded away like the scatter: an
          area that is water has these numbers and nothing else to say about
          them, and the level is the field the shore optics hang on. WHICH
          areas are water is the CATALOG's answer (`meta.water`) and never the
          kind's name — an area whose kind the catalog no longer knows cannot
          be written at all, so it does not offer them either. */}
      {/* INSIDE PLACES (Harte Grenzen) — only an overlay kind has the rule,
          and the server refuses the key on any other. Three states: the
          kind's default (no key), yes, no. */}
      {isOverlay(known) || insidePlaces !== undefined ? (
        <div className="ga-map-chip-row">
          <label className="ga-map-chip-label"
            title={t('Whether this area’s walking rule also counts inside the boundary of placed locations. Kind default = what the terrain type says.')}>
            {t('Inside places')}{' '}
            <select className="ga-input"
              value={insidePlaces === undefined ? '' : insidePlaces ? 'yes' : 'no'}
              onChange={(ev) => onInsidePlaces(ev.target.value === ''
                ? undefined : ev.target.value === 'yes')}>
              <option value="">
                {t('kind default ({v})').replace('{v}',
                  overlayInsidePlaces(known) ? t('yes') : t('no'))}
              </option>
              <option value="yes" disabled={!isOverlay(known)}>{t('yes')}</option>
              <option value="no" disabled={!isOverlay(known)}>{t('no')}</option>
            </select>
          </label>
          {/* A key left behind after the kind stopped being an overlay: the
              server refuses every write of this area until it goes. */}
          {!isOverlay(known) ? (
            <span className="ga-map-chip-warn">
              {t('This kind is no overlay any more — set “kind default” to remove the setting, or the area cannot be saved.')}
            </span>
          ) : null}
        </div>
      ) : null}
      {isWaterKind(known) ? (
        <WaterFields water={water} profile={waterProfile} kindType={known}
          hasLine={!!stroke && stroke.points.length >= 2}
          typeList={typeList} onWater={onWater} />
      ) : null}
      {/* HOW BUMPY THIS AREA IS (§ A16.2). Not folded away and not limited to
          one sort of ground: since 2026-08-23 the micro-relief is the AREA's
          own, so every area may say it — a water area included, whose bed the
          hills roughen under the mirror. An area whose kind the catalog no
          longer knows cannot be written at all, hence the same gate every
          other write here carries. */}
      {known ? (
        <ReliefFields relief={relief} warnAmpM={reliefWarnAmpM}
          onRelief={onRelief} />
      ) : null}
      {/* What grows here (finding B17). Folded away by default: most areas
          grow nothing, and an area is selected far more often to be reshaped
          or re-layered than to be planted. An area whose kind the catalog no
          longer knows cannot be written at all (every write is a full replace
          the server rejects on the kind), so it does not offer this either. */}
      <div className="ga-map-chip-row">
        <button type="button"
          className={'ga-btn ga-btn-sm' + (scatter.length ? ' ga-tt-scatter-on' : '')}
          disabled={!known}
          aria-expanded={scatterOpen}
          title={t('What grows on this area — props, how many per 100 m², how tall')}
          onClick={() => setScatterOpen((o) => !o)}>
          {t('Scatter')}
          {scatter.length ? ` (${scatter.length})` : ` — ${t('none')}`}
          {scatterOpen ? ' ▾' : ' ▸'}
        </button>
      </div>
      {scatterOpen && known ? (
        <ScatterEditor entries={scatter} props={props} colorOf={scatterColor}
          isStroke={!!stroke} onChange={onScatter} />
      ) : null}
      {/* WHO LIVES HERE (spec § E3.2) — folded away like the scatter, and for
          the same reason: most areas are ground, not a home. The NAME comes
          first and stays visible once slots exist, because the server refuses
          to store them without it — an author must not have to discover that
          from a rejected save. */}
      <div className="ga-map-chip-row">
        <button type="button"
          className={'ga-btn ga-btn-sm' + (npcSlots.length ? ' ga-tt-scatter-on' : '')}
          disabled={!known}
          aria-expanded={slotsOpen}
          title={t('Who should be standing around here — the area itself becomes their home')}
          onClick={() => setSlotsOpen((o) => !o)}>
          {t('NPC slots')}
          {npcSlots.length ? ` (${npcSlots.length})` : ` — ${t('none')}`}
          {slotsOpen ? ' ▾' : ' ▸'}
        </button>
      </div>
      {(slotsOpen || npcSlots.length > 0) && known ? (
        <div className="ga-map-chip-row">
          <Field label={t('Name of this area')}
            hint={t('What its NPCs are told they are standing in — required as soon as the area has slots.')}>
            <input className="ga-input" value={label}
              placeholder={t('e.g. the Hunting Ground')}
              onChange={(e) => onLabel(e.target.value)} />
          </Field>
        </div>
      ) : null}
      {(slotsOpen || npcSlots.length > 0) && known && !label.trim()
        && npcSlots.length > 0 ? (
          <div className="ga-map-chip-row ga-map-chip-warn">
            {t('Give the area a name — without one the slots cannot be saved.')}
          </div>
        ) : null}
      {slotsOpen && known ? (
        <NpcSlotsEditor variant="area" areaId={area.id} value={npcSlots}
          onChange={onNpcSlots} />
      ) : null}
      <div className="ga-map-chip-actions">
        {stroke && known ? (
          convArmed ? (
            <>
              <button type="button" className="ga-btn ga-btn-sm ga-btn-danger"
                onClick={() => { setConvArmed(false); onConvert() }}>
                {t('Really convert')}
              </button>
              <button type="button" className="ga-btn ga-btn-sm"
                onClick={() => setConvArmed(false)}>
                {t('Cancel')}
              </button>
            </>
          ) : (
            <button type="button" className="ga-btn ga-btn-sm"
              title={t('Keep the shape, drop the line: the outline becomes editable point by point. This cannot be undone.')}
              onClick={() => setConvArmed(true)}>
              {t('Convert to area')}
            </button>
          )
        ) : null}
        {/* ONE click, no confirmation: deleting is a change of the local
            draft like every other, and Discard in the toolbar is the way back
            from it — together with everything else that is unsaved. */}
        <button type="button" className="ga-btn ga-btn-sm"
          title={t('Erase this painted area from the draft — Save writes it, Discard brings it back')}
          onClick={onDelete}>
          {t('Delete area')}
        </button>
      </div>
      <div className={'ga-map-chip-row ' + (known ? 'ga-map-chip-label' : 'ga-map-chip-warn')}>
        {known
          ? (stroke
            ? t('Drag a line point to move it · double-click removes it · click between two to add one')
            : t('Drag a point to move it · double-click removes it · click an edge to add one'))
          : (typesError
            ? t('Terrain types could not be loaded — retry via Reload')
            : t('Pick a terrain type first'))}
      </div>
    </div>
  )
}

export interface TerrainAreaListProps {
  /** The areas to offer, TOPMOST FIRST. Filtering (what is on screen) and
   *  ordering are the caller's — `MapTab` owns the view, this only draws. */
  areas: TerrainArea[]
  /** The effective catalog by kind, for colour and name. */
  types: Record<string, TerrainType>
  selectedId: string
  onSelect: (id: string) => void
}

/**
 * The painted areas in view, as a list — the second way to select one.
 *
 * The canvas hit test can only ever return the TOPMOST polygon under the
 * cursor (that is what makes it agree with the engine about which kind is at a
 * spot). Where two areas overlap, the lower one is therefore unreachable by
 * clicking, and no click sequence gets to it (finding 5). Naming all of them
 * does, and it costs no new gesture on the canvas.
 *
 * Ordered the way the map is read: the area drawn LAST is the one the eye
 * sees, so it is named first. The row says the type's colour, the type's name
 * and which layer the area sits on — the three things that tell two areas of
 * the same kind apart, and the same wording the chip uses.
 */
export function TerrainAreaList({
  areas, types, selectedId, onSelect,
}: TerrainAreaListProps) {
  const { t } = useI18n()
  const marks = useVariantMarks()
  return (
    <div className="ga-map-tray-section">
      <div className="ga-map-tray-title">{t('Terrain areas')}</div>
      <HiddenHere kinds={['terrain_area']} />
      {areas.length === 0 ? (
        <div className="ga-map-tray-empty">{t('No areas in view')}</div>
      ) : (
        <div className="ga-map-tray-items ga-map-tray-areas">
          {areas.map((a) => (
            <button
              key={a.id}
              type="button"
              className={'ga-map-tray-item'
                + (a.id === selectedId ? ' selected' : '')}
              onClick={() => onSelect(a.id)}
              title={t('Select this area — the topmost one is listed first')}
            >
              <span className="ga-terrain-swatch"
                style={{ background: typeColor(types, a.kind) }} />
              <span className="ga-map-tray-name">
                {types[a.kind]?.name || a.kind}
              </span>
              <VariantMark mark={markOf(marks, 'terrain_area', a.id)} />
              <span className="ga-map-tray-stamp">
                {t('layer {n}').replace('{n}', String(a.z_order))}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export interface HeightAreaListProps {
  /** The height areas to offer, newest first — filtering (what is on screen)
   *  and ordering are the caller's, exactly as for `TerrainAreaList`. */
  areas: HeightArea[]
  selectedId: string
  onSelect: (id: string) => void
  /** The two walk limits, so a ramp nobody can walk up is marked in the list
   *  as well as on the map (§ A1.3). */
  maxSlopeDeg: number
  maxStepM: number
}

/**
 * The height areas in view, as a list — the same second way in the painted
 * areas have.
 *
 * A relief area has no name, so the row says what an author actually tells two
 * of them apart by: which way the ground goes (colour and sign), how far, and
 * how wide the ramp is. Overlapping relief is as unreachable by clicking as
 * overlapping terrain — the canvas can only answer with one polygon — and this
 * is the way to the one underneath.
 */
export function HeightAreaList({
  areas, selectedId, onSelect, maxSlopeDeg, maxStepM,
}: HeightAreaListProps) {
  const { t } = useI18n()
  const marks = useVariantMarks()
  return (
    <div className="ga-map-tray-section">
      <div className="ga-map-tray-title">{t('Height areas')}</div>
      <HiddenHere kinds={['height_area']} />
      {areas.length === 0 ? (
        <div className="ga-map-tray-empty">{t('No height areas in view')}</div>
      ) : (
        <div className="ga-map-tray-items ga-map-tray-areas">
          {areas.map((a) => {
            const shape = readHeightShape(a.meta).shape
            const steep = tooSteep(a.height_m, a.falloff_m, maxSlopeDeg, maxStepM,
              shape)
            return (
              <button
                key={a.id}
                type="button"
                className={'ga-map-tray-item'
                  + (a.id === selectedId ? ' selected' : '')}
                onClick={() => onSelect(a.id)}
                title={steep
                  ? t('Select this height area — its ramp is too steep for walkers')
                  : t('Select this height area')}
              >
                <span className="ga-terrain-swatch"
                  style={{ background: heightColor(a.height_m) }} />
                <span className="ga-map-tray-name">
                  {(steep ? '⚠ ' : '') + fmtHeight(a.height_m)}
                </span>
                <VariantMark mark={markOf(marks, 'height_area', a.id)} />
                <span className="ga-map-tray-stamp">
                  {(shape === 'plateau' ? '' : shapeLabel(t, shape) + ' · ')
                    + t('ramp {n} m').replace('{n}', String(a.falloff_m))}
                </span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

export interface MapDisplayPanelProps {
  /** Folded or not. Session state in `MapTab` like the switches themselves. */
  open: boolean
  onOpen: (open: boolean) => void
  scatterPreview: boolean
  onScatterPreview: (on: boolean) => void
  /** "Props from above": every placed prop and every previewed instance as
   *  its model seen from above. Gated on the roof zoom like the roofs. */
  propSprites: boolean
  onPropSprites: (on: boolean) => void
  propSpritesZoomedOut: boolean
  /** How many instances got a picture of how many wanted one, when the
   *  sprite budget thinned them; null = every one drawn. */
  propSpriteBudget: { drawn: number; wanted: number } | null
  locations: boolean
  onLocations: (on: boolean) => void
  roofs: boolean
  /** The roof switch takes no argument — flipping it also drops the rendered
   *  pictures, which is how they are refreshed (see `MapTab`). */
  onRoofs: () => void
  /** The relief contours outside the heights mode. Remembered per browser,
   *  unlike the session-only switches above it. */
  contours: boolean
  onContours: (on: boolean) => void
  /** The zoom is under the budget gate: the switch says so instead of showing
   *  empty squares that read as "there are no models". */
  roofsZoomedOut: boolean
  roofMinPxPerM: number
  /** The hard borders layer (blocker boxes, barrier outlines, world edge). */
  borders: boolean
  onBorders: (on: boolean) => void
}

/**
 * What the map DRAWS — four switches that change nothing about the world.
 *
 * They sit in the tray, not in the toolbar, and folded away by default: they
 * are set once and then looked at rarely, while the toolbar next to them is
 * where every gesture is armed. Mixing "what am I editing" with "what can I
 * see" in one row was what made that row unreadable (user finding 2026-08-13).
 *
 * Folded, the header still SAYS what is not in its default state. Two of these
 * switches explain something the user would otherwise see as a defect — an
 * empty map (locations off) and footprints without roofs (zoomed out) — and
 * hiding the cause behind a chevron would turn a setting into a mystery. The
 * markers are the same icons as the switches, so the fold is the only thing
 * the panel hides.
 */
export function MapDisplayPanel({
  open, onOpen, scatterPreview, onScatterPreview, propSprites, onPropSprites,
  propSpritesZoomedOut, propSpriteBudget, locations, onLocations,
  roofs, onRoofs, contours, onContours, roofsZoomedOut, roofMinPxPerM,
  borders, onBorders,
}: MapDisplayPanelProps) {
  const { t } = useI18n()
  // What is NOT at its default — a marker for the header, a sentence for the
  // tooltip. Both are built from the same five questions, in the order the
  // switches stand in.
  const marks: string[] = []
  const said: string[] = []
  if (scatterPreview) {
    marks.push('🌲')
    said.push(t('Scatter preview is on'))
  }
  if (propSprites && propSpritesZoomedOut) {
    marks.push('🪑 ' + t('(zoom in)'))
    said.push(t('Zoom in to at least {n} px per metre to see the props from above')
      .replace('{n}', String(roofMinPxPerM)))
  } else if (propSprites) {
    marks.push('🪑')
    said.push(t('Props from above are on'))
  }
  /** The budget note beside the switch: "~x % of n" in the badges' own
   *  wording, only while the budget bit. */
  const spriteNote = propSprites && !propSpritesZoomedOut && propSpriteBudget
    && propSpriteBudget.wanted > 0 && propSpriteBudget.drawn < propSpriteBudget.wanted
    ? t('~{p}% of {n}')
      .replace('{p}', scatterThinnedPercentText(propSpriteBudget.drawn, propSpriteBudget.wanted))
      .replace('{n}', String(propSpriteBudget.wanted))
    : ''
  if (!locations) {
    marks.push('📍 ' + t('off'))
    said.push(t('The locations are switched off — the map draws no footprints'))
  } else if (roofs && roofsZoomedOut) {
    marks.push('🏢 ' + t('(zoom in)'))
    said.push(t('Zoom in to at least {n} px per metre to see the roofs')
      .replace('{n}', String(roofMinPxPerM)))
  } else if (roofs) {
    marks.push('🏢')
    said.push(t('The building roofs are on'))
  }
  // This one is on by DEFAULT, so the header speaks up when it is off — the
  // relief silently missing from the map is exactly the state worth naming.
  if (!contours) {
    marks.push('⛰ ' + t('off'))
    said.push(t('The relief contours are switched off'))
  }
  const base = t('What the map draws — none of it changes the world')
  return (
    <div className="ga-map-tray-section">
      <button type="button" className="ga-map-tray-toggle"
        aria-expanded={open}
        title={!open && said.length ? base + ' — ' + said.join(' · ') : base}
        onClick={() => onOpen(!open)}>
        <span className="ga-map-tray-title">{t('Display')}</span>
        {!open && marks.length ? (
          <span className="ga-map-tray-flags">{marks.join(' ')}</span>
        ) : null}
        <span>{open ? '▾' : '▸'}</span>
      </button>
      {open ? (
        <div className="ga-map-tray-checks">
          <label className="ga-map-toolbar-check"
            title={t('Show what the areas grow, as dots. Zoomed in it draws exactly the props the 3D world plants; zoomed out too far for that, a thinned sample that says on the map which fraction of the density it shows. Footprints of placed locations stay clear either way.')}>
            <input type="checkbox" checked={scatterPreview}
              onChange={(e) => onScatterPreview(e.target.checked)} />
            🌲 {t('Scatter preview')}
          </label>
          {/* The props as pictures instead of dots and markers — the roof
              view's counterpart for everything that is not a building. Same
              zoom gate as the roofs: below it nothing is rendered and the
              switch says so. */}
          <label className="ga-map-toolbar-check"
            title={propSpritesZoomedOut
              ? t('Zoom in to at least {n} px per metre to see the props from above')
                .replace('{n}', String(roofMinPxPerM))
              : t('Show every placed prop and every previewed scatter instance as its model seen from above, turned as it stands and sized in true metres. A dot or a footprint stays only until the picture has loaded.')}>
            <input type="checkbox" checked={propSprites}
              onChange={(e) => onPropSprites(e.target.checked)} />
            🪑 {t('Props from above')}
            {propSpritesZoomedOut ? ' ' + t('(zoom in)') : ''}
            {spriteNote ? ' ' + spriteNote : ''}
          </label>
          {/* Locations are a VIEW too, and the one that can be IN THE WAY: a
              footprint is drawn with an opaque picture, so ground and relief
              points underneath it are neither visible nor grabbable (finding
              6). Switching the layer off is the way to them; it changes
              nothing about the world, and nothing is placed or moved while it
              is off (the layer takes no pointer events at all). */}
          <label className="ga-map-toolbar-check"
            title={t('Draw the placed locations. Switch them off to reach ground and relief points that lie under a building.')}>
            <input type="checkbox" checked={locations}
              onChange={(e) => onLocations(e.target.checked)} />
            📍 {t('Locations')}
          </label>
          {/* With the locations off there is nothing to draw a roof into, so
              the switch says so instead of doing nothing. */}
          <label className="ga-map-toolbar-check"
            title={locations
              ? (roofsZoomedOut
                ? t('Zoom in to at least {n} px per metre to see the roofs')
                  .replace('{n}', String(roofMinPxPerM))
                : t('Show each building model from above inside its footprint. Switch off and on again to refresh the pictures.'))
              : t('Switch the locations back on to see the roofs')}>
            <input type="checkbox" checked={roofs} onChange={onRoofs}
              disabled={!locations} />
            🏢 {t('Building roofs')}
            {roofsZoomedOut && locations ? ' ' + t('(zoom in)') : ''}
          </label>
          {/* The relief as background line work in every other mode. The
              heights tool draws its own layer full-strength whatever this
              says — a switch must not take the relief away from the editor
              that edits it. */}
          <label className="ga-map-toolbar-check"
            title={t('Draw the outlines of the height areas over every tool, dimmed and click-through. The Heights tool always shows the full relief.')}>
            <input type="checkbox" checked={contours}
              onChange={(e) => onContours(e.target.checked)} />
            ⛰ {t('Contours')}
          </label>
          <label className="ga-map-toolbar-check"
            title={t('Draw what walkers cannot cross: blocking props and rows as boxes, barrier outlines and the world edge, as the server saved them.')}>
            <input type="checkbox" checked={borders}
              onChange={(e) => onBorders(e.target.checked)} />
            🧱 {t('Hard borders')}
          </label>
        </div>
      ) : null}
    </div>
  )
}

export interface HeightAreaChipProps {
  area: HeightArea
  /** The two walk limits (worldmap payload, § A1.3). */
  maxSlopeDeg: number
  maxStepM: number
  onHeight: (m: number) => void
  onFalloff: (m: number) => void
  /** Patch the area's SHAPE (terrain look stage 2): shape, roughness, ridge
   *  spacing — an undefined number removes its key (= the server default). */
  onShape: (patch: Partial<HeightShapeMeta>) => void
  onDelete: () => void
  onClose: () => void
}

/** The English label of a height shape, for the select and the tray. */
function shapeLabel(t: (s: string) => string, shape: HeightShape): string {
  if (shape === 'hill') return t('Hill')
  if (shape === 'mountain') return t('Mountain')
  return t('Plateau')
}

/**
 * The selected HEIGHT area — the same floating chip the terrain and the
 * locations use, with the two numbers that make a relief.
 *
 * The steepness line is the point of it. A ramp climbs its full height over
 * exactly `falloff_m` metres, so its gradient is fixed the moment both numbers
 * are set, and a plateau whose flank is steeper than `max_slope_deg` is sealed
 * against every walker — server AND client refuse the step (§ A15 Nr. 8). That
 * is a legitimate thing to build (a mesa reached through an opening) and a
 * miserable thing to build by accident, so it is said out loud, with the width
 * that would fix it, and nothing is refused.
 *
 * The warning is about THIS area and nothing else. A location dropped on the
 * flank may soften it — a BUILT one stamps its own plateau into the height
 * field (plan "Ein Boden" § 2 G5) — but which locations are built is the
 * server's classification, so that is said once as a side note and never
 * counted on as a plateau the editor can predict.
 *
 * Deleting needs no confirmation: it changes the local draft, and the
 * toolbar's Discard is the way back from every unsaved change at once
 * (plan-map-save-batch.md).
 */
export function HeightAreaChip({
  area, maxSlopeDeg, maxStepM, onHeight, onFalloff, onShape, onDelete, onClose,
}: HeightAreaChipProps) {
  const { t } = useI18n()
  const shape = readHeightShape(area.meta)
  const need = minFalloffFor(area.height_m, maxSlopeDeg, maxStepM, shape.shape)
  const steep = tooSteep(area.height_m, area.falloff_m, maxSlopeDeg, maxStepM,
    shape.shape)
  return (
    <div className="ga-map-chip">
      <div className="ga-map-chip-head">
        <strong>{fmtHeight(area.height_m)}</strong>
        <span className="ga-map-chip-tag">
          {area.height_m < 0 ? t('hollow') : t('rise')}
        </span>
        <button type="button" className="ga-modal-close"
          title={t('Clear selection')} onClick={onClose}>×</button>
      </div>
      <div className="ga-map-chip-row">
        <span>{t('{n} points').replace('{n}', String(area.polygon.length))}</span>
      </div>
      <div className="ga-map-chip-row">
        <MetreNum
          label={t('Height')}
          title={t('How high the ground stands inside this area. Negative digs a hollow.')}
          value={area.height_m} step={0.5}
          min={-HEIGHT_MAX_M} max={HEIGHT_MAX_M} onCommit={onHeight} />
        <MetreNum
          label={t('Ramp')}
          title={t('Over how many metres before the outline the ground climbs to that height. 0 = a wall at the edge.')}
          value={area.falloff_m} step={0.5}
          min={0} max={FALLOFF_MAX_M} onCommit={onFalloff} />
      </div>
      {/* THE SHAPE (terrain look stage 2). The server computes it — there is
          no client preview of the heights, so nothing here can promise a
          ground the bake does not make. The mountain's two numbers only
          exist for the mountain. */}
      <div className="ga-map-chip-row">
        <label className="ga-terrain-width"
          title={t('Plateau: a straight ramp up to a flat top. Hill: the ramp eases in and out into a soft dome. Mountain: a rugged massif with ridges and gullies that never rises above the height.')}>
          {t('Shape')}
          <select className="ga-input" value={shape.shape}
            onChange={(ev) => onShape({ shape: ev.target.value as HeightShape })}>
            {HEIGHT_SHAPES.map((s) => (
              <option key={s} value={s}>{shapeLabel(t, s)}</option>
            ))}
          </select>
        </label>
      </div>
      {shape.shape === 'mountain' ? (
        <div className="ga-map-chip-row">
          <SliderInput
            label={t('Roughness')}
            title={t('How deep the gullies cut into the mountain, 0 to 1: 0 is a smooth dome, 1 lets the gullies run down to the ramp. Empty = {n}.')
              .replace('{n}', String(MOUNTAIN_ROUGHNESS_DEFAULT))}
            value={shape.roughness}
            fallback={MOUNTAIN_ROUGHNESS_DEFAULT}
            slider={false}
            min={0} max={1} step={0.05}
            clearable placeholder={String(MOUNTAIN_ROUGHNESS_DEFAULT)}
            onChange={(v) => onShape({ roughness: v })}
            onClear={() => onShape({ roughness: undefined })}
          />
          <SliderInput
            label={t('Ridge spacing (m)')}
            title={t('How far apart the largest ridges lie, in metres — smaller values give more, narrower ridges. Finer ridges down to 4 m follow automatically. Empty = {n} m.')
              .replace('{n}', String(RIDGE_WAVE_DEFAULT_M))}
            value={shape.ridge_wave_m}
            fallback={RIDGE_WAVE_DEFAULT_M}
            slider={false}
            min={RIDGE_WAVE_MIN_M} max={RIDGE_WAVE_MAX_M} step={1}
            fineStep="any"
            clearable placeholder={String(RIDGE_WAVE_DEFAULT_M)}
            onChange={(v) => onShape({ ridge_wave_m: v })}
            onClear={() => onShape({ ridge_wave_m: undefined })}
          />
        </div>
      ) : null}
      {shape.shape === 'mountain' ? (
        <div className="ga-map-chip-row ga-map-chip-warn">
          {t('Mountain flanks are rugged: ridges and gullies are steeper than walkers climb in places. Keep paths and places on the gentler slopes or off the mountain.')}
        </div>
      ) : null}
      <div className={'ga-map-chip-row ' + (steep ? 'ga-map-chip-warn' : 'ga-map-chip-label')}>
        {steep
          ? t('Too steep for walkers: this height needs a ramp of at least {n} m to stay under the {deg}° slope and the {step} m step a walker takes. Nobody will climb this flank — only openings lead up here.')
            .replace('{n}', String(need))
            .replace('{deg}', String(Math.round(maxSlopeDeg)))
            .replace('{step}', String(maxStepM))
          : t('Walkable: the ramp stays under the {deg}° slope and the {step} m step a walker takes.')
            .replace('{deg}', String(Math.round(maxSlopeDeg)))
            .replace('{step}', String(maxStepM))}
      </div>
      {/* The side note about placements: a built location standing here
          stamps its own plateau, a natural one lets this relief run straight
          through. The rule is stated, never re-derived here. */}
      <div className="ga-map-chip-row ga-map-chip-label">
        {t('Ground is levelled automatically under built locations.')}
      </div>
      <div className="ga-map-chip-actions">
        {/* ONE click, no confirmation — a draft change like every other,
            undone by Discard in the toolbar. */}
        <button type="button" className="ga-btn ga-btn-sm"
          title={t('Remove this height area from the draft — the ground here goes flat again')}
          onClick={onDelete}>
          {t('Delete height area')}
        </button>
      </div>
      <div className="ga-map-chip-row ga-map-chip-label">
        {t('Drag a point to move it · double-click removes it · click an edge to add one')}
      </div>
    </div>
  )
}
