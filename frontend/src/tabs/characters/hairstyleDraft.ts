/**
 * hairstyleDraft — the one draft of a hairstyle (FieldHairstyles): its mode, its text and every setting beside the
 * preview (HairLiveControls), what the one Save sends (POST …/hair/settings, only the changed fields) and what the
 * preview shows of the unsaved values.
 */
import { sameValue } from '../../lib/recordDraft'
import { HAIR_STEP_LABELS, SAFEHAIR_STEP_LABELS } from './garmentStyle'
import { cutPostBody, normaliseCut } from './hairCut'
import type { HairCut } from './hairCut'
import { fittedPlacement, haarRunCost, jobsLabel } from './hairstylesModel'
import type { HaarPanel, PlacementValues } from './hairstylesModel'
import type { HairDeckPanel } from './useGarment'

/** The placement values; null = automatic. */
export type PlacementKey = 'forward_m' | 'tilt_deg' | 'width_scale' | 'up_m'
export const PLACEMENT_KEYS: PlacementKey[] = ['forward_m', 'tilt_deg', 'width_scale', 'up_m']

export interface HairstyleDraft extends Record<PlacementKey, number | null> {
  mode: string
  text: string
  /** `#rrggbb`, '' = automatic. */
  colour: string
  /** {} = automatic. */
  cut: HairCut
  swing: boolean
  stiffness: number
  /** The SAFE-Hair options; '' for another mode. */
  waves: string
  outline: string
}

/** What the preview shows instead of the stored values; null = the stored one. */
export interface HairDrafts {
  placement: PlacementValues | null
  colour: string | null
  stiffness: number | null
  cut: HairCut | null
}

/** The stored hairstyle (GET …/hair) as a draft. */
export function hairstyleDraftOf(info: { method: string; description?: string | null; hairdeck?: HairDeckPanel | null
  haar?: HaarPanel | null }, text = ''): HairstyleDraft {
  const hd = info.hairdeck
  return {
    mode: info.method,
    text: info.description || text,
    forward_m: hd?.placement.forward_m ?? null,
    tilt_deg: hd?.placement.tilt_deg ?? null,
    width_scale: hd?.placement.width_scale ?? null,
    up_m: hd?.placement.up_m ?? null,
    colour: (hd?.colour.target || '').toLowerCase(),
    cut: normaliseCut(info.haar?.cut?.saved),
    swing: hd?.chains?.swing ?? true,
    stiffness: hd?.chains?.stiffness ?? 1,
    waves: info.haar?.options?.safehair_waves ?? '',
    outline: info.haar?.options?.safehair_outline ?? '',
  }
}

/** The body of the Save: the changed fields and nothing else. */
export function hairstyleBody(changed: Partial<HairstyleDraft>): Record<string, unknown> {
  const { text, cut, ...rest } = changed
  const placement = Object.fromEntries(PLACEMENT_KEYS.filter((key) => key in rest).map((key) => [key, rest[key]]))
  const others = Object.fromEntries(Object.entries(rest).filter(([key]) => !(PLACEMENT_KEYS as string[]).includes(key)))
  return {
    ...others,
    ...(text === undefined ? {} : { description: text }),
    ...(cut === undefined ? {} : { cut: cutPostBody(cut) }),
    ...(Object.keys(placement).length ? { placement } : {}),
  }
}

/** The placement the sliders stand at: an automatic value as the fit used it or will use it. */
export function shownPlacement(draft: Pick<HairstyleDraft, PlacementKey>, p: HairDeckPanel['placement']): Required<PlacementValues> {
  const fitted = fittedPlacement(p)
  return {
    forward_m: draft.forward_m ?? (p.fitted?.forward_source === 'default' ? fitted.forward_m : p.default_forward_m),
    tilt_deg: draft.tilt_deg ?? fitted.tilt_deg,
    width_scale: draft.width_scale ?? fitted.width_scale,
    up_m: draft.up_m ?? 0,
  }
}

/** Whether the automatic value of the tilt or the width is known: the newest fit found it, unless it used a manual one. */
export function automaticKnown(key: PlacementKey, p: HairDeckPanel['placement']): boolean {
  return key === 'tilt_deg' ? p.fitted?.tilt_source !== 'manual'
    : key === 'width_scale' ? p.fitted?.width_source !== 'manual' : true
}

/** The hair colour the picker stands at. */
export function shownColour(colour: string, hd: HairDeckPanel): string {
  return colour || hd.colour.profile?.hex || hd.colour.auto || '#7f6248'
}

/** What the preview shows of the unsaved values. */
export function hairDrafts(draft: HairstyleDraft, stored: HairstyleDraft, hd: HairDeckPanel | null | undefined): HairDrafts {
  const edited = (key: keyof HairstyleDraft) => !sameValue(draft[key], stored[key])
  return {
    placement: hd && PLACEMENT_KEYS.some(edited) ? shownPlacement(draft, hd.placement) : null,
    colour: hd && edited('colour') ? shownColour(draft.colour, hd) : null,
    stiffness: edited('stiffness') ? draft.stiffness : null,
    cut: edited('cut') ? draft.cut : null,
  }
}

/** What to say after a Save: nothing ran, and what is due now. */
export function hairstyleSavedText(run: { steps: string[]; hub_jobs: number | null; cpu_fits?: number } | null | undefined,
  mode: string, worn: boolean, t: (s: string) => string): string {
  if (mode === 'body') {
    return worn ? t('Saved — nothing ran; the Figure tab’s Build makes it.') : t('Saved — nothing ran; it applies when worn.')
  }
  if (!run) return t('Saved — nothing ran.')
  if (!run.steps.length) return t('Saved — nothing ran, nothing is due.')
  const labels = mode === 'safehair' ? SAFEHAIR_STEP_LABELS : HAIR_STEP_LABELS
  return t('Saved — nothing ran. Now due: {steps} ({cost}).')
    .replace('{steps}', run.steps.map((step) => t(labels[step] || step)).join(' → '))
    .replace('{cost}', mode === 'haar' || mode === 'safehair' ? haarRunCost(run, t, mode) : jobsLabel(run.hub_jobs, t))
}
