/**
 * The draft of a record whose source reloads under it: the pure part of `useRecordDraft` (lib/useDraft).
 *
 * An editor gets its record as a prop out of a list. Every list reload — somebody created a place, imported a pack,
 * switched the language — hands it a new object of the same record. Three things may then happen:
 *
 *   another record                       -> its own draft, the old one is gone (the caller asked before)
 *   the same record, draft clean         -> the new state is taken over
 *   the same record, draft edited        -> the draft stays, and with it the state it was made from (`loaded`), so a
 *                                           save still names the version the edits belong to
 *
 * `taking` is the one exception: the admin said "Reload", so the next state replaces the draft even when edited.
 */
export interface RecordDraft<S, D> {
  id: string
  /** The source this state has already answered to. */
  seen: S
  /** The source the draft was made from. */
  loaded: S
  /** The JSON of the unedited draft. */
  base: string
  draft: D
  taking: boolean
}

export function openRecord<S, D>(id: string, source: S, toDraft: (source: S) => D): RecordDraft<S, D> {
  const draft = toDraft(source)
  return { id, seen: source, loaded: source, base: JSON.stringify(draft), draft, taking: false }
}

export function recordDirty<S, D>(state: RecordDraft<S, D>): boolean {
  return JSON.stringify(state.draft) !== state.base
}

/** The state for the record the editor shows now; the very same object when nothing changed. */
export function syncRecord<S, D>(
  state: RecordDraft<S, D>, id: string, source: S, toDraft: (source: S) => D,
): RecordDraft<S, D> {
  if (state.id !== id) return openRecord(id, source, toDraft)
  if (state.seen === source) return state
  if (state.taking || !recordDirty(state)) return openRecord(id, source, toDraft)
  return { ...state, seen: source }
}

/** Marks that the next state replaces the draft even when edited (`on`), or takes the mark back; the same object when it stands so. */
export function takingRecord<S, D>(state: RecordDraft<S, D>, on: boolean): RecordDraft<S, D> {
  return state.taking === on ? state : { ...state, taking: on }
}

/** `sent` was stored: only what was typed since counts as unsaved. */
export function savedRecord<S, D>(state: RecordDraft<S, D>, sent: D): RecordDraft<S, D> {
  return { ...state, base: JSON.stringify(sent) }
}
