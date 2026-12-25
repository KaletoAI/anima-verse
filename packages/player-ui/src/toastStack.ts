export type ToastKind = 'info' | 'error' | 'success'

export interface ToastEntry {
  id: number
  msg: string
  kind: ToastKind
  /** How often it was said while it stood there. */
  count: number
}

/** How many are shown at once; older ones wait until there is room. */
export const TOASTS_VISIBLE = 4
/** How long a note stays. How long an error does is the host's choice (`ToastProvider`). */
export const NOTE_MS = 3000

/** The list with one more message, the newest last. The same words again are one entry that counts. */
export function addToast(list: readonly ToastEntry[], msg: string, kind: ToastKind, id: number): ToastEntry[] {
  const same = list.find((entry) => entry.msg === msg && entry.kind === kind)
  return [...list.filter((entry) => entry !== same), { id, msg, kind, count: (same?.count ?? 0) + 1 }]
}

export function visibleToasts(list: readonly ToastEntry[]): { shown: ToastEntry[]; waiting: number } {
  return { shown: list.slice(-TOASTS_VISIBLE), waiting: Math.max(0, list.length - TOASTS_VISIBLE) }
}
