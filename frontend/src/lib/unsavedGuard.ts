/**
 * "There is unsaved work" — one question, asked by the shell and the browser.
 *
 * A tab switch UNMOUNTS the tab (`App` renders exactly one), so a local draft
 * dies with it silently; a reload or a closed browser tab does the same. The
 * shell cannot know what an editor considers unsaved, and the editor cannot
 * know when it is about to be replaced — so every editor with a draft registers
 * a predicate here. Several may be registered at once: a panel inside a tab
 * stands beside the tab's own guard, and one that is clean never hides another
 * that is not.
 *
 * The predicates are called during an event handler, so they must be cheap. One
 * that throws counts as "nothing unsaved": a broken guard must not trap the
 * user in a tab, nor hide the draft of another editor.
 */

type Guard = () => boolean

/** Keyed per registration, so the same function registered twice counts twice. */
const guards = new Map<symbol, Guard>()

/** The browser's own question for a reload or a closed tab. */
function warnBeforeUnload(e: BeforeUnloadEvent): void {
  if (!hasUnsavedWork()) return
  e.preventDefault()
  // The browser shows its own generic wording; the value only needs to be
  // non-null for legacy engines.
  e.returnValue = ''
}

/** Register an editor's unsaved-work predicate; returns the function that takes
 *  it out again. Call that on unmount, or a dead editor keeps asking. */
export function registerUnsavedGuard(fn: Guard): () => void {
  const key = Symbol('unsavedGuard')
  if (!guards.size) window.addEventListener('beforeunload', warnBeforeUnload)
  guards.set(key, fn)
  return () => {
    if (guards.delete(key) && !guards.size) window.removeEventListener('beforeunload', warnBeforeUnload)
  }
}

/** Does any registered editor hold unsaved work? */
export function hasUnsavedWork(): boolean {
  for (const guard of guards.values()) {
    try {
      if (guard()) return true
    } catch { /* a broken guard has no say */ }
  }
  return false
}
