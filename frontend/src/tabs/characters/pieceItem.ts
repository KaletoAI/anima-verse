/**
 * pieceItem — saving the item settings of an outfit piece (mode, material, "Can be worn open", the image choices). The
 * item is shared by every wearer, so a save sends only what was changed; the server puts it into the stored piece
 * (PATCH /inventory/items/{item}/outfit-piece) and runs nothing.
 */
import { apiGet, apiPatch } from '../../lib/api'
import type { MeshMode } from './figureModel'
import type { ItemWearers, PieceMaterial, PieceMaterialInfo } from './useGarment'

/** The draft of one Wardrobe row. */
export interface PieceItemDraft {
  mesh_mode: MeshMode
  /** Absent for a piece without an own mesh. */
  material?: PieceMaterial
  closable: boolean
}

const itemUrl = (itemId: string) => `/inventory/items/${encodeURIComponent(itemId)}`

export const patchPiece = (itemId: string, changes: object) => apiPatch<{ ok: boolean }>(`${itemUrl(itemId)}/outfit-piece`, changes)

/** What a saved material makes due: the wearers' figures are assembled again on the CPU when they are next shown. */
export async function materialDueText(itemId: string, material: PieceMaterialInfo, next: PieceMaterial,
  t: (key: string) => string): Promise<string> {
  const effective = (c: PieceMaterial) => (c === 'auto' ? material.guess : c)
  if (effective(next) === effective(material.choice)) return t('Same look as before — nothing to re-assemble')
  const wearers = await apiGet<ItemWearers>(`${itemUrl(itemId)}/wearers`).catch(() => null)
  const names = (wearers?.wearers || []).map((w) => w.name)
  return names.length
    ? t('Now due: re-assembly on the CPU for {names} — 0 hub jobs, runs when the figure is next shown')
      .replace('{names}', names.join(', '))
    : t('Nobody wears it now — applies when it is worn')
}
