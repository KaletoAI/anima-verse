/**
 * The arithmetic of Setup → Atmosphere → Backdrop: which direction belongs to which section, and what the page
 * stores. The rules are app/core/backdrop.py's (validate_settings) — scripts/smoke_backdrop_admin_math.mjs holds
 * the two together. Pure: no React, no requests.
 */
import { isObj, type Obj } from './atmosphereMath'
import { deleteAt, getAt, setAt, type Json } from './schemaValues'

/** The key `backdrop` of GET /admin/world-settings/atmosphere. */
export type BackdropCatalog = {
  /** The directions; entry i stands at i · 360/n degrees of the figure compass (0 = south, 90 = east). */
  segments: string[]
  /** Each style with its dials. */
  styles: Record<string, string[]>
  defaults: Obj
  limits: Record<string, [number, number]>
  tower_gap_m: number
  palette_max: number
}
export type Backdrop = { on: boolean; sections: Json[] }

export const ENABLED_PATH = 'game.backdrop_enabled'
export const SECTIONS_PATH = 'game.backdrop_sections'

const asObj = (section: Json | undefined): Obj => (isObj(section) ? section : {})

/** The switch as backdrop.is_enabled reads it. */
export function readBackdrop(values: Json): Backdrop {
  const on = getAt(values, ENABLED_PATH), sections = getAt(values, SECTIONS_PATH)
  return { on: typeof on === 'number' ? on !== 0 : on === true, sections: Array.isArray(sections) ? sections : [] }
}

/** A section with every value filled in. */
export const resolveSection = (cat: BackdropCatalog, section: Json): Obj => ({ ...cat.defaults, ...asObj(section) })

// ── directions ──────────────────────────────────────────────────────────

/** The directions clockwise. The first one follows a gap, so neighbours stand together: NW, N, NE. */
export function clockwise(cat: BackdropCatalog, words: readonly string[]): string[] {
  const n = cat.segments.length
  const north = cat.segments.indexOf('N')
  const ring = cat.segments.map((_, i) => cat.segments[(north - i + n) % n])
  const first = ring.findIndex((word, i) => words.includes(word) && !words.includes(ring[(i + n - 1) % n]))
  const from = Math.max(first, 0)
  return [...ring.slice(from), ...ring.slice(0, from)].filter(word => words.includes(word))
}

/** The directions of a section; none stored means all around. */
export function directionsOf(cat: BackdropCatalog, section: Json): string[] {
  const arcs = asObj(section).arcs
  return clockwise(cat, Array.isArray(arcs) && arcs.length ? arcs.map(String) : cat.segments)
}

/** The index of the section a direction belongs to, or -1. */
export const ownerOf = (cat: BackdropCatalog, sections: readonly Json[], word: string): number =>
  sections.findIndex(section => directionsOf(cat, section).includes(word))

export const freeDirections = (cat: BackdropCatalog, sections: readonly Json[]): string[] =>
  clockwise(cat, cat.segments.filter(word => ownerOf(cat, sections, word) < 0))

/**
 * A click on a direction while section `at` is selected: it gets the direction, or gives it up when it holds it.
 * `blocked` is the section that would lose its last one: an empty list means "all around" to the server.
 */
export function clickDirection(cat: BackdropCatalog, sections: readonly Json[], at: number, word: string
): { sections: Json[] } | { blocked: number } {
  const held = sections.map(section => directionsOf(cat, section))
  const giving = ownerOf(cat, sections, word) !== at
  const next = held.map((words, i) => clockwise(cat, i === at && giving ? [...words, word] : words.filter(other => other !== word)))
  const blocked = next.findIndex((words, i) => held[i].length > 0 && !words.length)
  if (blocked >= 0) return { blocked }
  return { sections: sections.map((section, i) => (next[i].length === held[i].length && !(i === at && giving)
    ? section : { ...asObj(section), arcs: next[i] })) }
}

/** The place of a direction on a compass with north up, y growing downwards. */
export function compassPoint(cat: BackdropCatalog, word: string, radius: number, turn = 0): [number, number] {
  const rad = (cat.segments.indexOf(word) * 360 / cat.segments.length + turn) * Math.PI / 180
  return [radius * Math.sin(rad), radius * Math.cos(rad)]
}

// ── the list ────────────────────────────────────────────────────────────

/** Another section in the first free direction, or null when there is none. */
export function addSection(cat: BackdropCatalog, sections: readonly Json[]): Json[] | null {
  const free = freeDirections(cat, sections)
  return free.length ? [...sections, { style: cat.defaults.style, arcs: [free[0]] }] : null
}

/** The server refuses "on" without a section: the first one stands all around. */
export function switchBackdrop(cat: BackdropCatalog, { sections }: Backdrop, on: boolean): Backdrop {
  if (!on || sections.length) return { on, sections }
  return { on, sections: [{ style: cat.defaults.style, arcs: clockwise(cat, cat.segments) }] }
}

export function removeSection({ on, sections }: Backdrop, at: number): Backdrop {
  const rest = sections.filter((_, i) => i !== at)
  return { on: on && rest.length > 0, sections: rest }
}

/** The lowest tower stands too close below the highest one: the server refuses it. */
export function towersTooClose(cat: BackdropCatalog, section: Json): boolean {
  const all = resolveSection(cat, section)
  return Boolean(cat.styles[String(all.style)]?.includes('tower_min_m'))
    && Number(all.tower_min_m) > Number(all.height_m) - cat.tower_gap_m
}

// ── the page's values ───────────────────────────────────────────────────

/** Two states that draw and keep the same: order of the directions, case of the colours and a value that says
 *  the default do not count. */
function same(cat: BackdropCatalog, a: Backdrop, b: Backdrop): boolean {
  const plain = (state: Backdrop) => JSON.stringify([state.on, state.sections.map(section => {
    const all = resolveSection(cat, section)
    return { ...all, arcs: directionsOf(cat, section),
      palette: Array.isArray(all.palette) ? all.palette.map(c => String(c).toLowerCase()) : all.palette }
  })])
  return plain(a) === plain(b)
}

/** The two keys as they were loaded, the other fields of their group untouched and in their place. */
function takeBack(values: Json, loaded: Json): Json {
  const [group] = ENABLED_PATH.split('.')
  const keys = [ENABLED_PATH, SECTIONS_PATH].map(path => path.split('.')[1])
  const now = asObj(getAt(values, group)), before = asObj(getAt(loaded, group))
  const next: Obj = {}
  for (const key of new Set([...Object.keys(before), ...Object.keys(now)])) {
    const from = keys.includes(key) ? before : now
    if (key in from) next[key] = from[key]
  }
  return !Object.keys(next).length && getAt(loaded, group) === undefined ? deleteAt(values, group) : setAt(values, group, next)
}

/**
 * The page's values with `next` in them. A state equal to the loaded one puts the loaded values back, so nothing is
 * left to save. `clear`: stored sections are gone — said as a reset, the save does not ask about a dropped setting.
 */
export function storeBackdrop(cat: BackdropCatalog, values: Json, loaded: Json, next: Backdrop): { values: Json; clear: boolean } {
  const before = readBackdrop(loaded)
  if (same(cat, before, next)) return { values: takeBack(values, loaded), clear: false }
  return {
    values: setAt(setAt(values, ENABLED_PATH, next.on), SECTIONS_PATH, next.sections),
    clear: !next.sections.length && before.sections.length > 0,
  }
}

/** What a refused save says about the backdrop: the section's index (-1 = none named) and the reason; null when it
 *  is about something else. The form is config_admin's "far backdrop: " before backdrop.section_name. */
export function refusedBackdrop(message: string): { at: number; reason: string } | null {
  const start = 'far backdrop: '
  if (!message.startsWith(start)) return null
  const text = message.slice(start.length)
  const named = /^section (\d+)(?: \([^)]*\))?: /.exec(text)
  return named ? { at: Number(named[1]) - 1, reason: text.slice(named[0].length) } : { at: -1, reason: text }
}
