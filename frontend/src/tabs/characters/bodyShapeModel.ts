/** The body from sliders (`app/core/body_shape.py`, `plain_body.body_shape`): payload types and the pure parts of
 *  `BodyShapePanel` / `BodyShapePreview`. */

export interface ShapeSlider {
  key: string
  label: string
  group: string
  /** `phenotype`: 0..1, part of every body; `detail`: -1..1, 0 = untouched. */
  kind: 'phenotype' | 'detail'
  min: number
  max: number
  default: number
  /** The words at the slider's ends. */
  low: string
  high: string
}

export interface ShapeValues { phenotypes: Record<string, number>; details: Record<string, number> }

export interface BodyShapeInfo extends ShapeValues {
  source: 'picture' | 'sliders'
  /** Slider values were saved before (else the values are the start values). */
  saved: boolean
  start: ShapeValues
  height_cm: number
  /** False: the profile has no height, `height_cm` is the default. */
  height_known: boolean
  /** Why this character may not have a slider body ("" = it may). */
  refused: string
  groups: Array<{ id: string; label: string }>
  sliders: ShapeSlider[]
  presets: Array<{ id: string; label: string; phenotypes: Record<string, number> }>
}

const part = (slider: ShapeSlider) => (slider.kind === 'phenotype' ? 'phenotypes' : 'details') as keyof ShapeValues

export function valueOf(values: ShapeValues, slider: ShapeSlider): number {
  return values[part(slider)][slider.key] ?? slider.default
}

/** `values` with one slider moved; a detail back at 0 is left out, as the server stores it. */
export function withValue(values: ShapeValues, slider: ShapeSlider, value: number): ShapeValues {
  const key = part(slider)
  const next = { ...values[key], [slider.key]: value }
  if (slider.kind === 'detail' && value === 0) delete next[slider.key]
  return { ...values, [key]: next }
}

export function sameValues(a: ShapeValues, b: ShapeValues, sliders: readonly ShapeSlider[]): boolean {
  return sliders.every((s) => Math.abs(valueOf(a, s) - valueOf(b, s)) < 5e-4)
}

/** The number beside a slider: the age in years (the inverse of `shape_body.age_value`), a detail with its sign,
 *  everything else in percent. */
export function shownValue(slider: ShapeSlider, value: number): string {
  if (slider.key === 'age') return String(Math.round(25 + (65 * (value - slider.min)) / (slider.max - slider.min)))
  const percent = Math.round(value * 100)
  return slider.kind === 'detail' && percent > 0 ? `+${percent}` : String(percent)
}
