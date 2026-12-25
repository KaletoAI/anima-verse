import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'
import { openRecord, recordDirty, savedRecord, syncRecord, takingRecord } from './recordDraft'
import type { RecordDraft } from './recordDraft'
import { createUnsavedScope, registerUnsavedGuard } from './unsavedGuard'
import type { UnsavedScope } from './unsavedGuard'

/**
 * A detail form's draft together with the state it was opened in, so the tab
 * can tell "edited but not saved" (`dirty`) without a hand-written comparison.
 *
 *   const { draft, setDraft, load, dirty } = useDraft<MyDraft>()
 *   load(asDraft(row))           // open / after save: the new baseline
 *   setDraft(d => ({...d, x}))   // an edit: dirty from now on
 *
 * The comparison is structural (JSON), so editing a value and editing it back
 * is clean again.
 */
export function useDraft<T>() {
  const [draft, setDraft] = useState<T | null>(null)
  const [base, setBase] = useState('null')
  const load = useCallback((next: T | null) => {
    setDraft(next)
    setBase(JSON.stringify(next))
  }, [])
  const dirty = useMemo(() => draft !== null && JSON.stringify(draft) !== base, [draft, base])
  return { draft, setDraft, load, dirty }
}

/**
 * The draft of a record that comes in as a prop and is reloaded under the editor (rules: lib/recordDraft).
 *
 *   const { draft, setDraft, dirty, loaded, saved, takeNext } = useRecordDraft(place.id, place, asDraft)
 *
 * `loaded` is the source the draft was made from — not always the newest one; take the version a save names from it.
 * Call `saved(sent)` after a save, before the reload, and run a reload the admin asked for as `takeNext(reload)`: the state
 * it brings replaces the edits, a reload that fails (it answers false or throws) leaves them as protected as before.
 * `discard()` goes back to the newest state. `source` must keep its identity between two reloads (a prop, a memo).
 */
export function useRecordDraft<S, D>(id: string, source: S, toDraft: (source: S) => D) {
  const [stored, setStored] = useState<RecordDraft<S, D>>(() => openRecord(id, source, toDraft))
  // Adjusted while rendering, so a switched record never shows the draft of the one before.
  const state = syncRecord(stored, id, source, toDraft)
  if (state !== stored) setStored(state)
  const setDraft = useCallback((next: D | ((previous: D) => D)) => {
    setStored((s) => ({ ...s, draft: typeof next === 'function' ? (next as (previous: D) => D)(s.draft) : next }))
  }, [])
  const saved = useCallback((sent: D) => { setStored((s) => savedRecord(s, sent)) }, [])
  const discard = useCallback(() => { setStored((s) => openRecord(s.id, s.seen, toDraft)) }, [toDraft])
  const takeNext = useCallback(async (reload: () => Promise<boolean>) => {
    setStored((s) => takingRecord(s, true))
    if (!(await reload().catch(() => false))) setStored((s) => takingRecord(s, false))
  }, [])
  const dirty = useMemo(() => recordDirty(state), [state])
  return { draft: state.draft, setDraft, dirty, loaded: state.loaded, saved, discard, takeNext }
}

/** The scope an editor reports to; set by `UnsavedScopeProvider` (lib/UnsavedScopeProvider). */
export const ScopeContext = createContext<UnsavedScope | null>(null)

/** Reports an editor's unsaved state to the shell (tab switch, reload of the page) and to the scopes around it. */
export function useUnsavedGuard(dirty: boolean) {
  const scope = useContext(ScopeContext)
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty
  useEffect(() => (scope ? scope.register : registerUnsavedGuard)(() => dirtyRef.current), [scope])
  return dirtyRef
}

/** `guard(fn)` runs `fn` at once while `unsaved()` is false, otherwise after the user confirmed. */
function useQuestion(unsaved: () => boolean) {
  const { t } = useI18n()
  const [pending, setPending] = useState<(() => void) | null>(null)
  const guard = useCallback((fn: () => void) => {
    if (unsaved()) setPending(() => fn)
    else fn()
  }, [unsaved])
  const dialog = (
    <ConfirmDialog open={pending !== null} title={t('Discard unsaved changes?')}
      message={t('The open entry has changes that were never saved. Continuing discards them.')}
      confirmLabel={t('Discard')} danger
      onConfirm={() => { const fn = pending; setPending(null); fn?.() }}
      onClose={() => setPending(null)} />
  )
  return { guard, dialog, asking: pending !== null }
}

/**
 * The question "discard the unsaved changes?" before something replaces the
 * open draft — another row, a new entry, or another tab.
 *
 *   const { guard, dialog } = useDiscardGuard(dirty)
 *   <button onClick={() => guard(() => editRow(r))}>…</button>
 *   {dialog}
 *
 * `guard(fn)` runs `fn` at once while nothing is unsaved, otherwise after the
 * user confirmed. The tab switch and a reload of the page ask through
 * `lib/unsavedGuard`, for every editor that uses this hook at the same time.
 */
export function useDiscardGuard(dirty: boolean) {
  const dirtyRef = useUnsavedGuard(dirty)
  return useQuestion(useCallback(() => dirtyRef.current, [dirtyRef]))
}

/**
 * The same question for a container that swaps what it shows (sub-tabs, pages): it is asked while any editor INSIDE
 * holds unsaved work. The editors report themselves; the container only wraps them.
 *
 *   const { scope, guard, dialog } = useUnsavedScope()
 *   <button onClick={() => guard(() => setPage(p))}>…</button>
 *   <UnsavedScopeProvider scope={scope}>{page}</UnsavedScopeProvider>{dialog}
 */
export function useUnsavedScope() {
  const parent = useContext(ScopeContext)
  const [scope] = useState(() => createUnsavedScope(parent))
  return { scope, ...useQuestion(scope.hasUnsaved) }
}
