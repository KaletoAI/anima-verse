import { ApiError } from './api'

/** A save refused because the record changed since it was loaded (409 `stale`), or was sent without its revision (428). */
export function isStale(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false
  const code = (error.detail as { code?: unknown } | null)?.code
  return code === 'stale' || code === 'revision_required'
}
