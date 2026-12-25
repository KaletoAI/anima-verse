/**
 * The draft of ONE surface kind: name, description, material, PBR mode and the size of every version, stored by one
 * Save (rules: lib/recordDraft). The kind's own fields travel in one body; a size belongs to a version's file and is a
 * request of its own, so each size is a field of its own and a refused one stays unsaved alone.
 */
import { CLASS_DEFAULTS, CLASS_DIALS } from './surfaceTypes'
import type { SurfaceMaterialSpec, SurfacePbrMode, TexGroup } from './surfaceTypes'

type SizeKey = `size:${string}`

export interface SurfaceDraft {
  name: string
  description: string
  /** null = matte, which is stored as no entry at all. */
  material: SurfaceMaterialSpec | null
  pbr: SurfacePbrMode
  /** The edge length of one version in metres, as typed. */
  [size: SizeKey]: string
}

export const sizeKey = (filename: string): SizeKey => `size:${filename}`

export function surfaceDraftOf(group: TexGroup): SurfaceDraft {
  const draft: SurfaceDraft = {
    name: group.name || '',
    description: group.description || '',
    material: group.material || null,
    pbr: group.pbr_mode || 'relief',
  }
  for (const v of group.versions) draft[sizeKey(v.filename)] = String(v.size_m)
  return draft
}

/** Metres, or null for what the server would refuse. */
export function sizeOf(raw: string | undefined): number | null {
  const n = Number(raw)
  return n > 0 && n <= 100 ? n : null
}

/** Water, ice and glow never use PBR maps (server: `PBR_OFF_CLASSES`). */
export const pbrForcedOff = (material: SurfaceMaterialSpec | null): boolean =>
  ['water', 'ice', 'glow'].includes(material?.class || 'matte')

/**
 * The material after the class was switched: what both classes have stays (a tint stays a tint), the rest starts at the
 * class's own values, and nothing the class does not have is carried along. The stored class brings its stored values
 * back, so switching there and back is no change.
 */
export function materialOfClass(next: string, now: SurfaceMaterialSpec | null, stored: SurfaceMaterialSpec | null,
): SurfaceMaterialSpec | null {
  if (next === (stored?.class || 'matte')) return stored
  if (next === 'matte') return null
  const kept = (now || {}) as unknown as Record<string, unknown>
  const material: Record<string, unknown> = { class: next }
  for (const key of ['tint', ...(CLASS_DIALS[next] || []).map(([dial]) => dial)]) {
    material[key] = kept[key] ?? CLASS_DEFAULTS[next]?.[key]
  }
  return material as unknown as SurfaceMaterialSpec
}

/** Stores the changed fields and names those that were refused, with the first reason. */
export async function saveSurfaceDraft(kind: string, changed: Partial<SurfaceDraft>,
  post: (url: string, body: unknown) => Promise<unknown>, sizeHint: string,
): Promise<{ failed: (keyof SurfaceDraft)[]; error: Error | null }> {
  const base = `/world/surface-textures/${encodeURIComponent(kind)}`
  const failed: (keyof SurfaceDraft)[] = []
  let error: Error | null = null
  const send = async (keys: (keyof SurfaceDraft)[], url: string, body: unknown) => {
    try {
      await post(url, body)
    } catch (e) {
      failed.push(...keys)
      error ??= e as Error
    }
  }
  const { name, description, material, pbr, ...sizes } = changed
  const meta = Object.fromEntries(Object.entries({
    name, description, pbr,
    // To the server null means "not sent"; matte is what takes a declaration away.
    material: material === null ? { class: 'matte' } : material,
  }).filter(([, value]) => value !== undefined))
  if (Object.keys(meta).length) await send(Object.keys(meta) as (keyof SurfaceDraft)[], base + '/meta', meta)
  for (const [key, raw] of Object.entries(sizes) as [SizeKey, string][]) {
    const size = sizeOf(raw)
    if (size === null) {
      failed.push(key)
      error ??= new Error(sizeHint)
    } else await send([key], base + '/size', { size_m: size, file: key.slice('size:'.length) })
  }
  return { failed, error }
}
