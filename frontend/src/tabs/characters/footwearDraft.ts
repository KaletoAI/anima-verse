/**
 * footwearDraft — the one draft of a shoe's fit settings on this character (WardrobeGarment): the width cap of the Fit
 * row (FootwearSteps), the allowance and the adjustment of the Adjust shoe box (FootwearAllowance). One Save stores the
 * changed ones together (POST …/footwear/settings).
 */
import { MANUAL_NONE } from './footwearAllowanceModel'
import type { AllowanceSetting, FootwearAllowanceView, ManualAdjust } from './footwearAllowanceModel'

/** The slider's bounds; the maximum is the default. */
export const CAP_MIN = 1.0
export const CAP_MAX = 1.1

export interface FootwearDraft {
  widthCap: number
  width: AllowanceSetting
  length: AllowanceSetting
  manual: ManualAdjust
}

export function footwearDraftOf(info: { width_cap: number; allowance?: FootwearAllowanceView | null } | null): FootwearDraft {
  return {
    widthCap: info?.width_cap ?? CAP_MAX,
    width: info?.allowance?.settings.width ?? 'auto',
    length: info?.allowance?.settings.length ?? 'auto',
    manual: info?.allowance?.manual ?? MANUAL_NONE,
  }
}

/** The body of the Save: the changed settings and nothing else. */
export function footwearBody({ widthCap, width, length, manual }: Partial<FootwearDraft>): Record<string, unknown> {
  return {
    ...(widthCap === undefined ? {} : { width_cap: Math.round(widthCap * 100) / 100 }),
    ...(width === undefined && length === undefined ? {}
      : { allowance: { ...(width === undefined ? {} : { width }), ...(length === undefined ? {} : { length }) } }),
    ...(manual === undefined ? {} : { manual }),
  }
}

/** Whether the Save goes on with the Re-fit (CPU) where the dialog offers it: the width cap alone runs nothing. */
export function refitsAfterSave(changed: Partial<FootwearDraft>): boolean {
  return changed.width !== undefined || changed.length !== undefined || changed.manual !== undefined
}
