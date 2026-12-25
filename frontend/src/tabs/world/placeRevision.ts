/**
 * The version of a place an editor works on.
 *
 * Every save of a place (`PUT /world/locations/{id}`: place, room, boundary) names the revision it was loaded with and
 * is refused with 409 `stale` when the place changed since — another tab, World Dev, a sync. The draft then stays, and
 * the editor offers to reload (`StalePlaceNotice`).
 *
 * Some writes of the open editor act at once (a description, an accepted furnishing, the boundary). Their answers name
 * the revision before and after; the editor goes on with the new one only when the old one was its own, otherwise
 * somebody else wrote in between and its next save is refused.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { ApiError } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import type { Location, Room } from './worldTypes'

/** What the server says about the place after a write. */
export interface PlaceRevisions {
  revision_before?: string
  revision?: string
}

export interface PlaceRevision {
  /** The `base_revision` of the next save. */
  base: () => string
  written: (answer: PlaceRevisions | null | undefined) => void
  /** Reports a failed save: a refused one with the notice alone (the draft stays), any other one with a toast. */
  failed: (error: unknown) => void
  stale: boolean
}

/** Refused because the place changed since it was loaded (or was loaded before the server knew revisions). */
function isStalePlace(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false
  const code = (error.detail as { code?: unknown } | null)?.code
  return code === 'stale' || code === 'revision_required'
}

export function usePlaceRevision(location: Location): PlaceRevision {
  const { t } = useI18n()
  const { toast } = useToast()
  const base = useRef(location.revision || '')
  const [stale, setStale] = useState(false)
  useEffect(() => {
    base.current = location.revision || ''
    setStale(false)
  }, [location])
  const written = useCallback((answer: PlaceRevisions | null | undefined) => {
    if (answer?.revision && answer.revision_before === base.current) base.current = answer.revision
  }, [])
  const failed = useCallback((error: unknown) => {
    if (isStalePlace(error)) setStale(true)
    else toast(t('Error') + ': ' + (error as Error).message, 'error')
  }, [t, toast])
  return useMemo(() => ({ base: () => base.current, written, failed, stale }), [written, failed, stale])
}

/** The rooms as a save sends them: what lies in a room and its "prompts changed" mark are the server's. */
export function roomsToSave(rooms: Room[] | undefined): Room[] {
  return (rooms || []).map((room) => {
    const out: Room & { items?: unknown } = { ...room }
    delete out.items
    delete out.prompt_changed
    return out
  })
}
