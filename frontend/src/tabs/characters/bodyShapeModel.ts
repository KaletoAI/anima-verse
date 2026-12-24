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
  /** The heading it stands under inside its group ("" = none). */
  section: string
  /** The values at equal steps along the slider's way ([] = the value itself is the way). */
  scale: number[]
}

/** Where the slider stands for a value: the value itself, or 0..1 along its `scale`. */
export function positionOf(slider: ShapeSlider, value: number): number {
  const { scale } = slider, last = scale.length - 1
  if (last < 1) return value
  const at = scale.findIndex((v) => value <= v)
  const i = at < 0 ? last : Math.max(at, 1)
  return Math.min(Math.max((i - 1 + (value - scale[i - 1]) / (scale[i] - scale[i - 1])) / last, 0), 1)
}

/** The value at a position (the inverse of `positionOf`). */
export function valueAt(slider: ShapeSlider, position: number): number {
  const { scale } = slider, last = scale.length - 1
  if (last < 1) return position
  const i = Math.min(Math.floor(position * last), last - 1)
  return Math.round((scale[i] + (position * last - i) * (scale[i + 1] - scale[i])) * 1000) / 1000
}

/** A conversion of the picture body into slider values (`body_from_picture.py`). */
export interface PictureRun {
  id: string
  /** A slider group, `skin`, `own_head` or `own_texture`. */
  part: string
  running: boolean
  error: string
  /** The values of that part alone. */
  result: { phenotypes?: Record<string, number>; details?: Record<string, number>; skin?: Partial<SkinValues>
    head?: PictureHead } | null
}

/** `values` with what a conversion found put in; everything else stays. */
export function withPicture(values: ShapeValues, found: NonNullable<PictureRun['result']>): ShapeValues {
  const details = { ...values.details, ...found.details }
  for (const key of Object.keys(details)) if (details[key] === 0) delete details[key]
  /** "Take the head again" keeps the face the head wears. */
  const head = found.head && !found.head.texture_only && values.head?.shape_only ? { ...found.head, shape_only: true } : found.head
  return { phenotypes: { ...values.phenotypes, ...found.phenotypes }, details, skin: { ...values.skin, ...found.skin, ...(head && !head.shape_only ? { face: undefined } : {}) }, head: head ?? values.head }
}

/** An own template of the installation (`body_presets.py`). */
export interface OwnPreset extends ShapeValues { id: string; name: string }

export interface SkinValues {
  tone: number
  warmth: number
  eyes: string
  brows: string
  /** A ready-made face (`skin.faces`) and body skin (`skin.bodies`), left out = the painted one. */
  face?: string
  body?: string
}
/** One ready-made face or body skin. */
export interface ReadySkin { id: string; age: string; origin: string; gender: string; label: string }
export interface SkinColour { id: string; label: string; colour: string }

/** The head of the picture body (`body_shape.head`): its file, the skin at its neck, the hair in its mesh ("" = bald). */
export interface PictureHead {
  id: string
  colour: string
  hair: string
  /** Only its texture is worn: the sliders shape the head, the eyes stay the painted ones. */
  texture_only?: boolean
  /** Only its shape is worn: the face is painted or a ready-made one, in the skin tone of the sliders; the eyes stay the picture's. */
  shape_only?: boolean
}

/** Whether the picture gives the SHAPE of the head too, so that the face sliders count for nothing. */
export function pictureShape(values: ShapeValues): boolean {
  return !!values.head && !values.head.texture_only
}

/** Whether the picture gives the TEXTURE of the head, and with it the skin colour of the body. */
export function pictureTexture(values: ShapeValues): boolean {
  return !!values.head && !values.head.shape_only
}

export interface ShapeValues {
  phenotypes: Record<string, number>
  details: Record<string, number>
  skin: SkinValues
  /** null / left out = the sliders' own head. */
  head?: PictureHead | null
}

/** The regions a picture's head decides (the skin colour comes from it too). */
export const HEAD_GROUPS: readonly string[] = ['head', 'eyes', 'nose', 'mouth']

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
  /** `tones[warmth step][tone step]`: the skin colour along both sliders (`skin.catalog`). */
  skin_catalog: { eyes: SkinColour[]; brows: SkinColour[]; tones: string[][]; faces: ReadySkin[]; bodies: ReadySkin[]; start: SkinValues }
  own_presets: OwnPreset[]
  presets: Array<{ id: string; label: string; phenotypes: Record<string, number> }>
}

const part = (slider: ShapeSlider): 'phenotypes' | 'details' => (slider.kind === 'phenotype' ? 'phenotypes' : 'details')

const step = (value: number, count: number) => Math.round(value * (count - 1))

/** The skin colour of the values, for the preview and the tone slider. */
export function skinColour(tones: string[][], skin: SkinValues): string {
  const row = tones[step(skin.warmth, tones.length)]
  return row[step(skin.tone, row.length)]
}

export function sameSkin(a: SkinValues, b: SkinValues): boolean {
  return Math.abs(a.tone - b.tone) < 5e-4 && Math.abs(a.warmth - b.warmth) < 5e-4 && a.eyes === b.eyes && a.brows === b.brows
    && (a.face ?? '') === (b.face ?? '') && (a.body ?? '') === (b.body ?? '')
}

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
  return (a.head?.id ?? '') === (b.head?.id ?? '') && !!a.head?.texture_only === !!b.head?.texture_only
    && !!a.head?.shape_only === !!b.head?.shape_only && sameSkin(a.skin, b.skin) && sliders.every((s) => Math.abs(valueOf(a, s) - valueOf(b, s)) < 5e-4)
}

/** The number beside a slider: the age in years (the inverse of `shape_body.age_value`), a detail with its sign,
 *  everything else in percent. */
export function shownValue(slider: ShapeSlider, value: number): string {
  if (slider.key === 'age') return String(Math.round(25 + (65 * (value - slider.min)) / (slider.max - slider.min)))
  const percent = Math.round(positionOf(slider, value) * 100)
  return slider.kind === 'detail' && percent > 0 ? `+${percent}` : String(percent)
}
