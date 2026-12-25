/**
 * guardedPoll — timer helpers for the Game-Admin polls (plan 2026-11-24-figure-poll-caches Task 1). No React:
 * the hooks call them inside their effects, the smoke (scripts/smoke_guarded_poll.mjs) drives them with fake
 * timers.
 *
 * - `guardedInterval`: a tick that finds the previous `load` still pending is skipped, so a slow server never
 *   collects one more request per period. A rejected load releases the guard like a resolved one. While the browser
 *   tab is hidden nothing is asked; a tick that fell into that time is made up as soon as the tab is seen again.
 * - `debounced`: trailing edge — a burst of calls becomes one run `ms` after the last call.
 * - `throttled`: leading edge — a call within `ms` of the last run is dropped.
 * - `pollGoesOn`: whether a status poll asks again.
 */

export interface Timers {
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(id: unknown): void
  setInterval(fn: () => void, ms: number): unknown
  clearInterval(id: unknown): void
  /** Is the browser tab hidden? */
  hidden(): boolean
  /** Call `fn` whenever the tab is seen again. Returns the way to stop that. */
  onVisible(fn: () => void): () => void
}

const realTimers: Timers = {
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (id) => globalThis.clearTimeout(id as ReturnType<typeof globalThis.setTimeout>),
  setInterval: (fn, ms) => globalThis.setInterval(fn, ms),
  clearInterval: (id) => globalThis.clearInterval(id as ReturnType<typeof globalThis.setInterval>),
  hidden: () => document.hidden,
  onVisible: (fn) => {
    const seen = () => { if (!document.hidden) fn() }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  },
}

/**
 * Whether a status poll asks again after this answer. `null`/`undefined` is NO answer (the request failed): the run
 * on the server may still go, so the poll goes on and the caller keeps what it showed — the same rule as
 * `garmentPollAnswer`. Only an answer that says "nothing runs" ends it.
 */
export function pollGoesOn<T>(answer: T | null | undefined, running: (answer: T) => boolean): boolean {
  return answer === null || answer === undefined || running(answer)
}

/** Call `load` every `ms`, skipping a tick while the previous call has not settled or the tab is hidden. Returns the
 *  stop function. */
export function guardedInterval(load: () => Promise<unknown>, ms: number, timers: Timers = realTimers): () => void {
  let busy = false
  let stopped = false
  let missed = false
  const tick = () => {
    if (busy || stopped) return
    missed = timers.hidden()
    if (missed) return
    busy = true
    let pending: Promise<unknown>
    try {
      pending = Promise.resolve(load())
    } catch {
      busy = false
      return
    }
    pending.then(() => { busy = false }, () => { busy = false })
  }
  const id = timers.setInterval(tick, ms)
  const offVisible = timers.onVisible(() => { if (missed) tick() })
  return () => {
    stopped = true
    offVisible()
    timers.clearInterval(id)
  }
}

/** Trailing-edge debounce: runs `fn` once, `ms` after the last call; `cancel()` drops a pending run. */
export function debounced(fn: () => void, ms: number, timers: Timers = realTimers): (() => void) & { cancel(): void } {
  let id: unknown = null
  const run = (() => {
    if (id !== null) timers.clearTimeout(id)
    id = timers.setTimeout(() => {
      id = null
      fn()
    }, ms)
  }) as (() => void) & { cancel(): void }
  run.cancel = () => {
    if (id !== null) timers.clearTimeout(id)
    id = null
  }
  return run
}

/** Leading-edge throttle: runs `fn` at once unless it ran less than `ms` ago; such a call is dropped. */
export function throttled(fn: () => void, ms: number, now: () => number = () => Date.now()): () => void {
  let last: number | null = null
  return () => {
    const t = now()
    if (last !== null && t - last < ms) return
    last = t
    fn()
  }
}
