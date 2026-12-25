/**
 * The draft of a record whose stored state reloads under it: the pure part of `useRecordDraft` (lib/useDraft).
 * `static/admin/admin-core.js` holds the same rules for the server pages; `scripts/smoke_record_draft.mjs` runs one
 * table of cases against both.
 *
 * Every field answers for itself. A field is unsaved while its value differs from the stored one; null ("use the
 * default") is a value like any other. When the record is read again:
 *
 *   another record          -> its own draft, the old one is gone (the caller asked before)
 *   the same, clean field   -> takes the new stored value
 *   the same, edited field  -> keeps the edit, now compared with the new stored value
 *
 * `taking` is the one exception: the admin said "Reload", so the next state replaces the edits too.
 */
export interface RecordDraft<T extends object, S> {
  id: string
  /** New for every record opened: tells a save that ended late that the editor went on to another one. */
  opened: object
  /** The newest state from the server, and what it was read from. */
  stored: T
  source: S
  /** What the draft is compared with: `stored`, or what a save has sent since. */
  base: T
  draft: T
  /** Edited fields whose stored value changed under the edit; `loaded` is the source from before that. */
  clash: (keyof T)[]
  loaded: S
  taking: boolean
}

/** Equal as a value: the order of the keys does not count, a missing key equals undefined, null equals only null. */
export function sameValue(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true
  if (typeof a !== 'object' || typeof b !== 'object' || !a || !b || Array.isArray(a) !== Array.isArray(b)) return false
  if (Array.isArray(a) && a.length !== (b as unknown[]).length) return false
  return fieldsOf(a, b).every((key) => sameValue(a[key], b[key]))
}

function fieldsOf<T extends object>(...records: T[]): (keyof T)[] {
  return [...new Set(records.flatMap((record) => Object.keys(record)))] as (keyof T)[]
}

export function openRecord<T extends object, S>(id: string, stored: T, source: S): RecordDraft<T, S> {
  return { id, opened: {}, stored, source, base: stored, draft: stored, clash: [], loaded: source, taking: false }
}

/** The unsaved fields with their values. */
export function changedFields<T extends object>(state: Pick<RecordDraft<T, unknown>, 'base' | 'draft'>): Partial<T> {
  const { base, draft } = state
  const changed: Partial<T> = {}
  for (const key of fieldsOf(base, draft)) if (!sameValue(base[key], draft[key])) changed[key] = draft[key]
  return changed
}

export function recordDirty<T extends object>(state: Pick<RecordDraft<T, unknown>, 'base' | 'draft'>): boolean {
  return Object.keys(changedFields(state)).length > 0
}

/** The source whose version a save may name: the newest one, unless an edit stands over a value that changed since. */
export function recordLoaded<T extends object, S>(state: RecordDraft<T, S>): S {
  const changed = changedFields(state)
  return state.clash.some((key) => key in changed) ? state.loaded : state.source
}

/** The state for the record the editor shows now; the very same object when nothing was read again. */
export function syncRecord<T extends object, S>(
  state: RecordDraft<T, S>, id: string, stored: T, source: S,
): RecordDraft<T, S> {
  if (state.id !== id) return openRecord(id, stored, source)
  if (state.stored === stored && state.source === source) return state
  if (state.taking) return openRecord(id, stored, source)
  const edits = changedFields(state)
  const clash = (Object.keys(edits) as (keyof T)[])
    .filter((key) => state.clash.includes(key) || !sameValue(stored[key], state.base[key]))
  return { ...state, stored, source, base: stored, draft: { ...stored, ...edits }, clash, loaded: recordLoaded(state) }
}

export function setFields<T extends object, S>(state: RecordDraft<T, S>, patch: Partial<T>): RecordDraft<T, S> {
  return { ...state, draft: { ...state.draft, ...patch } }
}

/** Marks that the next state replaces the draft even when edited (`on`), or takes the mark back; the same object when it stands so. */
export function takingRecord<T extends object, S>(state: RecordDraft<T, S>, on: boolean): RecordDraft<T, S> {
  return state.taking === on ? state : { ...state, taking: on }
}

/**
 * The save that began in the state `sent` has ended: its fields are stored, except the `failed` ones. What was typed
 * since is still unsaved. Nothing happens when the editor has opened another record meanwhile.
 */
export function savedRecord<T extends object, S>(
  state: RecordDraft<T, S>, sent: RecordDraft<T, S>, failed: (keyof T)[] = [],
): RecordDraft<T, S> {
  if (state.opened !== sent.opened) return state
  const stored = changedFields(sent)
  for (const key of failed) delete stored[key]
  return { ...state, base: { ...state.base, ...stored }, clash: state.clash.filter((key) => !(key in stored)) }
}

/** Back to what is stored. */
export function discardRecord<T extends object, S>(state: RecordDraft<T, S>): RecordDraft<T, S> {
  return { ...state, draft: state.base, clash: [], loaded: state.source }
}
