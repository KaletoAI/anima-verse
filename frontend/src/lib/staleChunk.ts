/**
 * A new build deletes the hashed files of the old one. A page opened before it gets a 404 as soon as it needs a part
 * it has not loaded yet, and only a reload of the page helps (`React.lazy` keeps the failed import). Vite reports it
 * as `vite:preloadError`; the page then reloads itself — once, and never over unsaved work: with a draft open the
 * ErrorBoundary around the missing part says what to do.
 */
import { hasUnsavedWork } from './unsavedGuard'

const RELOADED_KEY = 'ga.staleChunk.reloadedAt'
/** A part still missing this soon after such a reload is really gone: no reload loop. */
const AGAIN_MS = 60_000

export function reloadOnStaleChunk(): void {
  window.addEventListener('vite:preloadError', () => {
    if (hasUnsavedWork()) return
    try {
      if (Date.now() - Number(sessionStorage.getItem(RELOADED_KEY) || 0) < AGAIN_MS) return
      sessionStorage.setItem(RELOADED_KEY, String(Date.now()))
    } catch { return /* without a memory of the last reload it could loop */ }
    window.location.reload()
  })
}

/** Whether an error is a part of the page that could not be fetched (each browser words it its own way). */
export function isMissingChunk(err: Error): boolean {
  return /dynamically imported module|importing a module script failed|unable to preload css/i.test(err.message)
}
