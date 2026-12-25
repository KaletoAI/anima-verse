/**
 * garmentDraft — the one draft of an own-mesh clothing piece in its dialog (WardrobeGarment): the fit settings on this
 * character (FitSettings, MeshShapeControl, the panels beside the Mesh view) and the piece's own image choices in the
 * step grid (GarmentStepGrid), which belong to the item and count for every wearer.
 *
 * One Save sends each side at most once: first the item (PATCH /inventory/items/{item}/outfit-piece), then the fit
 * settings in one body (POST …/garments/{item}/fit-settings). Only the latter requests a Build, when "Build
 * automatically" is on — so a Save asks for at most one, and that one already sees the item's changes.
 */
import { savedDueText } from './fitSettingsModel'
import type { FitSettingsInfo, FitSettingsValues } from './fitSettingsModel'
import { transformOf } from './fitWiden'
import { pieceViewDueText } from './garmentStyle'
import type {
  CutoutOpeningChoice, CutoutOpeningInfo, GarmentView, GhostTextChoice, GhostTextInfo, PieceViewChoice, PieceViewDue,
  PieceViewInfo,
} from './useGarment'

type ViewKey = `view_${GarmentView}`
type OpeningKey = `opening_${GarmentView}`

/** Flat, so a view is a field of its own: an edit of the back never carries the front along. */
export type GarmentDraft = Partial<FitSettingsValues> & { ghost_text?: GhostTextChoice }
  & { [K in ViewKey]?: PieceViewChoice } & { [K in OpeningKey]?: CutoutOpeningChoice }

/** What the draft is read from (`GarmentState`). */
export interface GarmentChoices {
  fit_settings?: FitSettingsInfo | null
  piece_views?: Partial<Record<GarmentView, PieceViewInfo>> | null
  cutout_openings?: Partial<Record<GarmentView, CutoutOpeningInfo>> | null
  ghost_text?: GhostTextInfo | null
}

/** What the controls of the dialog share. */
export interface GarmentEdit {
  draft: GarmentDraft
  set: (patch: GarmentDraft) => void
  saving: boolean
}

export const viewKey = (view: GarmentView): ViewKey => `view_${view}`
export const openingKey = (view: GarmentView): OpeningKey => `opening_${view}`

export function garmentDraftOf(garment: GarmentChoices | null): GarmentDraft {
  const out: Record<string, unknown> = {}
  const settings = garment?.fit_settings?.settings
  if (settings) Object.assign(out, settings, transformOf(settings), { depth: settings.depth ?? 0, trunk: settings.trunk ?? 'auto' })
  for (const [view, info] of Object.entries(garment?.piece_views || {})) out[viewKey(view as GarmentView)] = info?.choice
  for (const [view, info] of Object.entries(garment?.cutout_openings || {})) out[openingKey(view as GarmentView)] = info?.choice
  if (garment?.ghost_text) out.ghost_text = garment.ghost_text.choice
  return out as GarmentDraft
}

/** The changed fields as the two bodies of the Save; null = nothing changed on that side. */
export function garmentBodies(changed: GarmentDraft): {
  piece: Record<string, unknown> | null
  fit: Partial<FitSettingsValues> | null
} {
  const piece: Record<string, unknown> = {}
  const fit: Record<string, unknown> = {}
  const views: Record<string, unknown> = {}
  const openings: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(changed)) {
    if (key.startsWith('view_')) views[key.slice('view_'.length)] = value
    else if (key.startsWith('opening_')) openings[key.slice('opening_'.length)] = value
    else if (key === 'ghost_text') piece.ghost_text = value
    else fit[key] = value
  }
  if (Object.keys(views).length) piece.piece_views = views
  if (Object.keys(openings).length) piece.cutout_openings = openings
  return { piece: Object.keys(piece).length ? piece : null, fit: Object.keys(fit).length ? fit : null }
}

/** What the changed image choices make due — each image once, and one mesh and one fit after all of them. */
export function choicesDue(changed: GarmentDraft, garment: GarmentChoices | null): PieceViewDue[] {
  const out = new Map<string, PieceViewDue>()
  const add = (due: PieceViewDue[] | undefined, view: string) => {
    for (const d of due || []) {
      const key = d.step === 'mesh' || d.step === 'fit' ? d.step : `${d.step}:${d.view || view}`
      const known = out.get(key)
      if (!known || known.jobs < d.jobs) out.set(key, d)
    }
  }
  for (const [key, value] of Object.entries(changed)) {
    if (key.startsWith('view_')) {
      const view = key.slice('view_'.length) as GarmentView
      add(garment?.piece_views?.[view]?.options?.[value as PieceViewChoice]?.due, view)
    } else if (key.startsWith('opening_')) {
      const view = key.slice('opening_'.length) as GarmentView
      add(garment?.cutout_openings?.[view]?.options?.[value as CutoutOpeningChoice]?.due, view)
    }
  }
  const order = ['ghost', 'cutout', 'mesh', 'fit']
  return [...out.values()].sort((a, b) => order.indexOf(a.step) - order.indexOf(b.step))
}

export interface FitSaved { fit_settings: FitSettingsInfo; build_requested: boolean }

/** The one Save. `failed` are the fields that were not stored, `message` what to say; it throws when nothing was. */
export async function saveGarmentDraft(changed: GarmentDraft, garment: GarmentChoices | null, send: {
  piece: (body: Record<string, unknown>) => Promise<unknown>
  fit: (body: Partial<FitSettingsValues>) => Promise<FitSaved>
}, t: (key: string) => string): Promise<{ failed: (keyof GarmentDraft)[]; message: string }> {
  const { piece, fit } = garmentBodies(changed)
  if (piece) await send.piece(piece)
  let saved: FitSaved | null = null
  if (fit) {
    try {
      saved = await send.fit(fit)
    } catch (e) {
      if (!piece) throw e
      return { failed: Object.keys(fit) as (keyof GarmentDraft)[],
        message: `${t('The image choices are saved, the fit settings are not')}: ${(e as Error).message}` }
    }
  }
  const due = choicesDue(changed, garment)
  const said = [t('Saved')]
  if (due.length) said.push(`${t('Now due')}: ${pieceViewDueText(due, t)}`)
  if (saved) {
    // A185: side views turned on are new images (hub jobs) before the shell — the Fit row's button names their count
    const text = fit?.shell_sides === true ? t('Side views and the shell due — Rebuild shell makes the views first')
      : savedDueText(saved.fit_settings, t)
    if (!due.length || text !== t('nothing becomes due')) said.push(text)
  } else if (!due.length) said.push(t('nothing becomes due'))
  if (saved?.build_requested) said.push(t('One Build is requested for it'))
  return { failed: [], message: said.join(' · ') }
}
