import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../i18n/I18nProvider'
import {
  changedFields, discardRecord, openRecord, recordDirty, recordLoaded, savedRecord, setFields, syncRecord, takingRecord,
} from './recordDraft'
import type { RecordDraft } from './recordDraft'
import { useToast } from './Toast'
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

/** What a save reports: the fields that were refused, and what to say (default "Saved"; '' = the save has said it). */
export interface SaveResult<T> {
  failed?: (keyof T)[]
  message?: string
}

/**
 * The draft of ONE stored record, with its one Save. Every field stays a draft until then (rules: lib/recordDraft).
 *
 *   const stored = useMemo(() => tintOf(kind), [kind])      // new only when the record was read again
 *   const { draft, set, dirty, saving, save, discard, guard, dialog } = useRecordDraft({
 *     id: kind.id, stored,
 *     save: async (changed) => { await apiPost(url, changed); return { message: t('Saved · fit is due') } },
 *   })
 *   <DetailToolbar inline dirty={dirty} saving={saving} onDiscard={discard}
 *     onSave={() => { void save().then(reload) }} />
 *   <input value={draft.name} onChange={(e) => set({ name: e.target.value })} />
 *   <button onClick={() => guard(close)}>…</button>{dialog}
 *
 * - `save` gets the changed fields and the whole draft. It throws when nothing was stored; when a part was refused it
 *   names those fields in `failed`, and exactly they stay unsaved. The hook shows the message or the error.
 * - Read the record again AFTER `save()` has answered, not inside it, so that a value the server corrected is taken over.
 * - A switch of the tab, a reload of the page and the scopes around the editor ask by themselves; `guard(fn)` is for the
 *   editor's own ways out (another row, close).
 *
 * For a record saved under a revision: `source` is what `stored` was made from (default: `stored` itself), `loaded` the
 * source a save may name — it stays the old one while an edit stands over a value somebody else changed, so that save is
 * refused. `takeNext(reload)` runs a reload the admin asked for: the state it brings replaces the edits; one that fails
 * (it answers false or throws) leaves them as protected as before.
 */
export function useRecordDraft<T extends object, S = T>({ id, stored, save: write, source = stored as unknown as S }: {
  id: string
  stored: T
  save: (changed: Partial<T>, draft: T) => Promise<SaveResult<T>>
  source?: S
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [kept, setKept] = useState<RecordDraft<T, S>>(() => openRecord(id, stored, source))
  // Adjusted while rendering, so a switched record never shows the draft of the one before.
  const state = syncRecord(kept, id, stored, source)
  if (state !== kept) setKept(state)
  const dirty = useMemo(() => recordDirty(state), [state])
  const loaded = useMemo(() => recordLoaded(state), [state])
  const { guard, dialog } = useDiscardGuard(dirty)

  const set = useCallback((patch: Partial<T> | ((draft: T) => Partial<T>)) => {
    setKept((s) => setFields(s, typeof patch === 'function' ? patch(s.draft) : patch))
  }, [])
  const discard = useCallback(() => { setKept(discardRecord) }, [])
  const takeNext = useCallback(async (reload: () => Promise<boolean>) => {
    setKept((s) => takingRecord(s, true))
    if (!(await reload().catch(() => false))) setKept((s) => takingRecord(s, false))
  }, [])

  const [saving, setSaving] = useState(false)
  const running = useRef(false)
  /** true = everything is stored. */
  const save = async (): Promise<boolean> => {
    if (running.current) return false
    if (!dirty) return true
    running.current = true
    setSaving(true)
    try {
      const { failed = [], message } = await write(changedFields(state), state.draft)
      setKept((s) => savedRecord(s, state, failed))
      const text = message ?? (failed.length ? t('Not everything was saved — the rest is still marked as unsaved') : t('Saved'))
      if (text) toast(text, failed.length ? 'error' : undefined)
      return !failed.length
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      return false
    } finally {
      running.current = false
      setSaving(false)
    }
  }
  return { draft: state.draft, set, dirty, saving, save, discard, guard, dialog, loaded, takeNext }
}

/**
 * For a record whose fields come and go with what it lists (one per picture, one per version): an edit of something
 * that is no longer there is dropped, or it would stay "unsaved" with nothing on screen to save. `stored` holds every
 * field that exists.
 */
export function useDropGoneFields<T extends object>(draft: T, stored: T, set: (patch: Partial<T>) => void,
  /** Tells the user; without it the fields go silently. */
  onGone?: () => void,
  /** `stored` is not complete at the moment: nothing is judged to be gone. */
  waits = false) {
  const tell = useRef(onGone)
  tell.current = onGone
  useEffect(() => {
    if (waits) return
    const gone = (Object.keys(draft) as (keyof T)[]).filter((key) => !(key in stored) && draft[key] !== undefined)
    if (!gone.length) return
    set(Object.fromEntries(gone.map((key) => [key, undefined])) as Partial<T>)
    tell.current?.()
  }, [draft, stored, set, waits])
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
 *
 * `dirty` is the container's own unsaved work, for the same one question.
 */
export function useUnsavedScope(dirty = false) {
  const parent = useContext(ScopeContext)
  const [scope] = useState(() => createUnsavedScope(parent))
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty
  useEffect(() => scope.register(() => dirtyRef.current), [scope])
  return { scope, ...useQuestion(scope.hasUnsaved) }
}
