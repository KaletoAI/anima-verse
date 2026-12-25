/**
 * What of the prop library is running, and which picture address belongs to which state of a file. Pure: the smoke
 * (scripts/smoke_prop_pictures.mjs) drives it without React.
 */
import type { PropView } from './propTypes'

/** `GET /world/prop-status`; `GET /world/props` carries the same three beside its records. */
export interface PropStatus {
  pending: string[]
  /** Prop id → the store indices of its running variants. */
  generating_variants: Record<string, number[]>
  /** Prop id → changes with every write to that running prop (its picture landed, its mesh is still made). */
  stamps: Record<string, string>
}

export const NOTHING_RUNS: PropStatus = { pending: [], generating_variants: {}, stamps: {} }

/** Two answers with the same key need no new library list. */
export function statusKey(status: PropStatus): string {
  return JSON.stringify([status.pending, status.pending.map((id) => [status.generating_variants[id], status.stamps[id]])])
}

/** The props of which a variant ran in `before` and does not any more. */
export function finishedProps(before: PropStatus, now: PropStatus): string[] {
  return before.pending.filter((id) => (before.generating_variants[id] || [])
    .some((index) => !(now.generating_variants[id] || []).includes(index)))
}

/** The address of a prop's source picture. `version` is the server's (`source_version` / `images[view].version`): it
 *  changes with this one file and with nothing else, so the browser asks again for exactly the picture that is new. */
export function propPictureUrl(id: string, version: string | undefined, pick: { variant?: number; view?: PropView } = {}): string {
  const query = [
    pick.variant === undefined ? '' : `variant=${pick.variant}`,
    pick.view && pick.view !== 'front' ? `view=${pick.view}` : '',
    version ? `v=${version}` : '',
  ].filter(Boolean).join('&')
  return `/assets/props/${encodeURIComponent(id)}/source${query ? `?${query}` : ''}`
}

/** What a build in the browser made: the triangles of the full and, when there is one, the low mesh. */
export function trisText(full: number, low: number, t: (en: string) => string): string {
  return (low > 0 ? t('full {full} triangles, low {low} triangles') : t('full {full} triangles'))
    .replace('{full}', full.toLocaleString()).replace('{low}', low.toLocaleString())
}
