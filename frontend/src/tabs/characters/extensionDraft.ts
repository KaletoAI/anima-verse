/**
 * extensionDraft — the drafts of the extension panels (ExtensionBonesBox, ExtensionTipPanel, the 3D tab's Bounce / Weight
 * sliders) and what their one Save sends: POST …/model3d/extension-settings {signature, groups}. Only changed values are
 * sent; a value that equals the default goes as null, which removes the stored override.
 */
import type { ExtensionRigDeclaration } from '@anima/scene-render'
import { draftOverrides, makeDraft, validNumber, type Physics } from '../../lib/motionDraft'
import type { ExtensionTipOverride } from './useBaseBody'

/** The changed settings of one group, as the route takes them. */
export interface ExtensionGroupChanges {
  enabled?: boolean
  flip?: boolean
  tip?: ExtensionTipOverride | null
  motion?: Record<string, number | number[] | null>
}
export type ExtensionChanges = Record<string, ExtensionGroupChanges>

/** The box's record, flat, so that each group's part stays an edit of its own: `enabled:<id>` and `flip:<id>` are
 *  switches, `motion:<id>` the group's fields as typed. */
export type ExtensionBoxDraft = Record<string, boolean | Record<string, string>>

export const MOTION_FIELD_LABELS: Record<string, string> = {
  length: 'Length factor (1 = as modelled)',
  girth: 'Diameter factor (1 = as modelled)',
  straighten_deg: 'Straightening rest angle (degrees, 0 = off)', freetext_clothing_gain: 'Free-text clothing gain',
  spill_max_deg: 'Maximum spill angle (degrees)', head_sag: 'Vertical static pull when not upright',
  freq_hz: 'Frequency (Hz)', zeta: 'Damping ratio', gravity: 'Gravity', gain: 'Gain',
  max_deg: 'Maximum dynamic angle (degrees)', sag_max_deg: 'Maximum static angle (degrees); for chains, bounds the whole chain static droop',
  translate: 'Translation fraction', flatten: 'Flatten', stretch: 'Stretch', spread: 'Spread', flatten_floor: 'Flatten floor', spill: 'Spill', rest_max_deg: 'Maximum rest angle (degrees)',
  axis_gain_lateral: 'Lateral gain', axis_gain_vertical: 'Vertical gain', axis_gain_longitudinal: 'Longitudinal gain',
  squash_min: 'Squash minimum', squash_max: 'Squash maximum',
}
export const SLIDERS = ['bounce', 'weight'] as const

/** The declared control a field belongs to. */
export const controlName = (key: string) => (key.startsWith('axis_gain_') ? 'axis_gain' : key.startsWith('squash_') ? 'squash' : key)

export function motionFields(controls: string[] | null | undefined): string[] {
  return Object.keys(MOTION_FIELD_LABELS).filter((key) => controls == null || controls.includes(controlName(key)))
}
export function sliderFields(controls: string[] | null | undefined): string[] {
  return SLIDERS.filter((key) => controls == null || controls.includes(key))
}

export function motionFieldValid(key: string, text: string): boolean {
  return validNumber(text, ['length', 'girth'].includes(key) ? .5 : key === 'squash_max' ? 1 : 0,
    (key.startsWith('axis_gain_') || ['freetext_clothing_gain', 'gain', 'flatten', 'stretch', 'spread', 'flatten_floor', 'spill', 'translate', 'head_sag', 'squash_min'].includes(key)) ? 1 : key === 'girth' ? 2 : key === 'length' ? 3 : key.endsWith('deg') ? 180 : undefined,
    key === 'freq_hz' || key === 'squash_min')
}

/** The fields of one group as typed texts; without `sliders` Bounce and Weight are left out (another editor holds them). */
export function motionValues(defaults: Physics, overrides: Physics | undefined, sliders: boolean): Record<string, string> {
  const { values } = makeDraft({ ...defaults, ...overrides })
  return sliders ? values : Object.fromEntries(Object.entries(values).filter(([key]) => !(SLIDERS as readonly string[]).includes(key)))
}

/** What changed between the stored fields and the typed ones, as overrides: null = back to the default. */
export function motionPatch(values: Record<string, string>, stored: Record<string, string>, defaults: Physics,
  overrides: Physics | undefined, controls: string[] | null | undefined): Record<string, number | number[] | null> {
  const before = overrides ?? {}
  const after = draftOverrides({ baseline: stored, values }, defaults, before)
  return Object.fromEntries([...new Set([...Object.keys(before), ...Object.keys(after)])]
    .filter((key) => (controls == null || controls.includes(key)) && JSON.stringify(before[key]) !== JSON.stringify(after[key]))
    .map((key) => [key, after[key] ?? null]))
}

export interface ExtensionBoxSource {
  groups: ExtensionRigDeclaration[]
  switches: Record<string, { enabled?: boolean; flip?: boolean }> | undefined
  motionDefaults: Record<string, unknown> | undefined
  motionOverrides: Record<string, Physics> | undefined
  sliders: boolean
}

export function extensionBoxDraft({ groups, switches, motionDefaults, motionOverrides, sliders }: ExtensionBoxSource): ExtensionBoxDraft {
  return Object.fromEntries(groups.flatMap(({ id }): Array<[string, boolean | Record<string, string>]> => [
    ['enabled:' + id, switches?.[id]?.enabled !== false],
    ['flip:' + id, switches?.[id]?.flip === true],
    ...(motionDefaults?.[id]
      ? [['motion:' + id, motionValues(motionDefaults[id] as Physics, motionOverrides?.[id], sliders)] as [string, Record<string, string>]] : []),
  ]))
}

/** The box's Save: the changed fields of its draft as the route takes them. */
export function extensionBoxChanges(changed: Partial<ExtensionBoxDraft>, stored: ExtensionBoxDraft, source: ExtensionBoxSource): ExtensionChanges {
  const out: ExtensionChanges = {}
  for (const { id, controls } of source.groups) {
    const group: ExtensionGroupChanges = {}
    const enabled = changed['enabled:' + id], flip = changed['flip:' + id], motion = changed['motion:' + id]
    if (typeof enabled === 'boolean') group.enabled = enabled
    if (typeof flip === 'boolean') group.flip = flip
    if (motion && typeof motion === 'object') {
      const patch = motionPatch(motion, stored['motion:' + id] as Record<string, string>,
        source.motionDefaults![id] as Physics, source.motionOverrides?.[id], controls)
      if (Object.keys(patch).length) group.motion = patch
    }
    if (Object.keys(group).length) out[id] = group
  }
  return out
}

/** Whether a save changes what the next extension rebuild builds (motion values act at once). */
export const needsRebuild = (changes: ExtensionChanges) =>
  Object.values(changes).some((group) => 'enabled' in group || 'flip' in group || 'tip' in group)
