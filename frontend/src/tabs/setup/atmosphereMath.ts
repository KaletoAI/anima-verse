/**
 * The arithmetic of Setup → Atmosphere: what the world and each zone look like and where every value comes
 * from. The twin of app/core/atmosphere.py (resolve, resolve_zone) — scripts/smoke_atmosphere_admin_math.mjs
 * holds the two together. Pure: no React, no requests.
 */
import type { BackdropCatalog } from './backdropMath'
import { getAt, type Json } from './schemaValues'

export type Obj = { [key: string]: Json }
/** GET /admin/world-settings/atmosphere. */
export type Catalog = {
  backdrop: BackdropCatalog
  defaults: Obj
  presets: Record<string, Obj>
  limits: Record<string, [number, number]>
  tonemappers: string[]
  zones: {
    max: number; label_len: number; points: [number, number]
    blend_m: [number, number]; blend_default: number; priority: [number, number]
  }
}
/** Where an effective value comes from; only a zone says `world`. */
export type Origin = 'own' | 'preset' | 'world'

export const GROUPS = ['visual_hour', 'daylight_max', 'sky', 'ambient', 'fog', 'bloom', 'tonemap', 'light_budget', 'weather'] as const

export const isObj = (v: Json | undefined): v is Obj => v !== null && typeof v === 'object' && !Array.isArray(v)

/** A dict laid over a dict merges, anything else replaces (a null glow switches that part off). */
function overlay(base: Json | undefined, top: Json): Json {
  if (isObj(base) && isObj(top)) {
    const out: Obj = { ...base }
    for (const [k, v] of Object.entries(top)) out[k] = overlay(base[k], v)
    return out
  }
  return structuredClone(top)
}

/** Colours in lower case, as the server hands them out. */
function lower(v: Json): Json {
  if (typeof v === 'string') return /^#[0-9a-fA-F]{6}$/.test(v) ? v.toLowerCase() : v
  if (Array.isArray(v)) return v.map(lower)
  return isObj(v) ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, lower(x)])) : v
}

const knownPreset = (cat: Catalog, own: Obj): string | null =>
  typeof own.preset === 'string' && Object.keys(cat.presets).includes(own.preset) ? own.preset : null

/** A resolved atmosphere with the preset and the values of `own` on top. */
function layOver(cat: Catalog, base: Obj, own: Obj): Obj {
  const preset = knownPreset(cat, own)
  const out = preset === null ? { ...base } : overlay({ ...base, preset }, cat.presets[preset]) as Obj
  for (const g of GROUPS) if (g in own) out[g] = overlay(out[g], own[g])
  return lower(out) as Obj
}

/** The world: defaults, then its preset, then its own values. */
export function resolveWorld(cat: Catalog, own: Obj): Obj {
  return layOver(cat, { ...cat.defaults, preset: 'default' }, own)
}

/** A zone: the resolved world, then the zone's preset, then its own values. The preset `default` inherits
 *  nothing: it starts at today's look. */
export function resolveZone(cat: Catalog, world: Obj, zone: Obj): Obj {
  return zone.preset === 'default' ? resolveWorld(cat, zone) : layOver(cat, resolveWorld(cat, world), zone)
}

/** Whether a layer settles the value at a path: it names the path, or replaces a part above it. */
function names(layer: Obj, path: string): boolean {
  let node: Json = layer
  for (const key of path.split('.')) {
    if (!isObj(node)) return true
    if (!(key in node)) return false
    node = node[key]
  }
  return true
}

const isOwn = (own: Obj, path: string): boolean => getAt(own, path) !== undefined

export function worldOrigins(own: Obj): (path: string) => Origin {
  return path => (isOwn(own, path) ? 'own' : 'preset')
}

export function zoneOrigins(cat: Catalog, zone: Obj): (path: string) => Origin {
  const preset = knownPreset(cat, zone)
  return path => {
    if (isOwn(zone, path)) return 'own'
    return preset === 'default' || (preset !== null && names(cat.presets[preset], path)) ? 'preset' : 'world'
  }
}

/** A copy with one own value set at a dotted path, or with undefined dropped; an object emptied by that goes too. */
export function putValue(own: Obj, path: string, value: Json | undefined): Obj {
  const [key, ...rest] = path.split('.')
  const next = structuredClone(own)
  const inner = isObj(next[key]) ? next[key] as Obj : {}
  const put = rest.length ? putValue(inner, rest.join('.'), value) : value
  if (put === undefined || (rest.length && isObj(put) && !Object.keys(put).length)) delete next[key]
  else next[key] = put
  return next
}

/** Drops one own value. Where that leaves half of an object the layer below does not have (a glow's colour
 *  without a strength), the other half goes too. `resolve` is what the values look like on their layer. */
export function dropValue(own: Obj, path: string, resolve: (own: Obj) => Obj): Obj {
  const keys = path.split('.')
  for (let n = 2; n < keys.length; n++) {
    const parent = keys.slice(0, n).join('.')
    const without = putValue(own, parent, undefined)
    if (!isObj(getAt(resolve(without), parent))) return without
  }
  return putValue(own, path, undefined)
}

// getRandomValues, not randomUUID: the admin page is often opened over plain http.
const randomHex = (): string =>
  [...crypto.getRandomValues(new Uint8Array(4))].map(b => b.toString(16).padStart(2, '0')).join('')

/** A new zone id in the form set_atmosphere_zone gives, free among `zones`. */
export function zoneId(zones: readonly Obj[], hex: () => string = randomHex): string {
  for (;;) {
    const id = 'zone-' + hex()
    if (!zones.some(zone => zone.id === id)) return id
  }
}

/** What a refusal calls a zone (atmosphere._zone_name): its label, else its id, else its place in the list. */
function serverName(cat: Catalog, zone: Obj, index: number): string {
  for (const key of ['label', 'id']) {
    const value = zone[key]
    if (typeof value === 'string' && value.trim()) return value.slice(0, cat.zones.label_len)
  }
  return `#${index + 1}`
}

/** The zones a refused save speaks of (several when they share a name) and the reason without the name. */
export function refusedZones(cat: Catalog, message: string, zones: readonly Obj[]): { at: number[]; reason: string } {
  for (let i = 0; i < zones.length; i++) {
    const start = `atmosphere: zone "${serverName(cat, zones[i], i)}": `
    if (!message.startsWith(start)) continue
    const at = zones.flatMap((zone, k) => (serverName(cat, zone, k) === serverName(cat, zones[i], i) ? [k] : []))
    return { at, reason: message.slice(start.length) }
  }
  return { at: [], reason: '' }
}
