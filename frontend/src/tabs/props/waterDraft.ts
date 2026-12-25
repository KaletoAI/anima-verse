/** Unsaved edits of a model's water areas: one draft field per value, so that only what was changed is sent. */
import type { ModelWater, WaterAreaFields, WaterRegion } from './propTypes'

type Look = WaterRegion['look']
export type WaterFields = { [field: `water:${string}`]: boolean | number | Look | undefined }
export type WaterValues = Partial<Omit<WaterAreaFields, 'id'>>
const NAMES = ['enabled', 'look', 'level'] as const
const fieldOf = (id: string, name: (typeof NAMES)[number]) => `water:${id}:${name}` as const

/** The draft fields of one area. */
export function waterEdit(id: string, values: WaterValues): WaterFields {
  const out: WaterFields = {}
  for (const name of NAMES) if (name in values) out[fieldOf(id, name)] = values[name]
  return out
}

/** Every field the stored water has. */
export function waterFields(water: { regions: WaterAreaFields[] } | null): WaterFields {
  return Object.assign({}, ...(water?.regions || []).map((region) => waterEdit(region.id, region)))
}

/** The areas as the draft shows them; `scale`: model units to metres. */
export function draftRegions(water: ModelWater | null, draft: WaterFields, scale: number): WaterRegion[] {
  return (water?.regions || []).map((region) => {
    const now = { ...region }
    for (const name of NAMES) {
      const value = draft[fieldOf(region.id, name)]
      if (value !== undefined) Object.assign(now, { [name]: value })
    }
    return now.level === region.level ? now : { ...now, depth_m: Math.max(0, now.level - now.bed) * scale }
  })
}

/** The changed areas, as `PATCH …/water` and the `water` of a prop's bulk save take them. */
export function waterChanges(changed: WaterFields): ({ id: string } & WaterValues)[] {
  const areas = new Map<string, { id: string } & WaterValues>()
  for (const [field, value] of Object.entries(changed)) {
    const [kind, id, name] = field.split(':')
    if (kind !== 'water' || value === undefined) continue
    areas.set(id, { ...(areas.get(id) || { id }), [name]: value })
  }
  return [...areas.values()]
}
