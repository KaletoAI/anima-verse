import { useCallback, useSyncExternalStore } from 'react'
import { apiGet } from './api'
import { useIsVariant } from './variant'

/** What a variant has of its own: changed here, added here, or as the base has it with something in it that is not. */
export type Mark = 'own' | 'only_here' | 'part'

interface Said {
  /** By kind and id, the ids as the server writes them: see markOf(). */
  marks: Record<string, Record<string, Mark>>
  /** How many objects of a kind are deleted here and still in the base. They have no row anywhere. */
  hidden: Record<string, number>
  revision: string
}
export interface VariantMarks extends Partial<Said> {
  /** The last question was not answered, so the marks are those of the one before, or none. */
  failed: boolean
}

const AFTER_SAVE_MS = 300
/** POST and PUT requests after which no object of the build is another one: they check, propose or play. Every other one counts as a save.
 *  scripts/smoke_variant_marks.py f) finds a request that sounds like one of these and is not listed. */
const NO_SAVE = [
  /^\/(auth|account|play|queue|notifications|improvements|tts|diary)(\/|$)/,
  /^\/admin\/(assist|observer|variant)\//,
  /^\/api\/content\/(preview|character-intro-suggest)$/,
  /^\/assets\/clips-inbox\/preview$/,
  /^\/quests\/import\/(preview|suggest)$/,
  /^\/rules\/influence-validate$/,
  /^\/inventory\/items\/suggest-back-text$/,
  /^\/world\/(compose-preview|compose-cache\/clear|imagegen-enhance-prompt)$/,
  /^\/world\/props\/[^/]+\/(validate|check-placement)$/,
  /^\/world\/rooms\/[^/]+\/description-sync$/,
  /^\/world\/locations\/[^/]+\/(building-assistant|hull)\/propose$/,
  /^\/characters\/[^/]+\/(resolve-tokens|outfit-batch\/estimate|hair\/describe-from-profile|base-body\/postprocess-preview\/[^/]+)$/,
  /^\/characters\/[^/]+\/figure\/template\/[^/]+\/(suggest|preview)$/,
  /^\/(characters|instagram)\/.+\/(detect-characters|suggest-animate-prompt)$/,
]

let current: VariantMarks = { failed: false }
let questions = 0
let later: ReturnType<typeof setTimeout> | undefined
const views = new Set<() => void>()

function show(next: VariantMarks) {
  current = next
  views.forEach((view) => view())
}

/** Asks anew, if a view with marks is open. For what ends without a save on this page, such as a job. */
export function askMarks(): void {
  if (!views.size) return
  const mine = ++questions
  apiGet<Said>('/admin/variant/marks').then((said) => {
    if (mine === questions && (current.failed || said.revision !== current.revision)) show({ ...said, failed: false })
  }, () => { if (mine === questions && !current.failed) show({ ...current, failed: true }) })
}

function onWritten(event: Event) {
  const path = (event as CustomEvent<string>).detail.split('?')[0]
  if (NO_SAVE.some((one) => one.test(path))) return
  clearTimeout(later)
  later = setTimeout(askMarks, AFTER_SAVE_MS)
}

/** The first view that opens asks; the others share its answer. */
function open(view: () => void): () => void {
  views.add(view)
  if (views.size === 1) {
    window.addEventListener('api:written', onWritten)
    askMarks()
  }
  return () => {
    views.delete(view)
    if (views.size) return
    window.removeEventListener('api:written', onWritten)
    clearTimeout(later)
  }
}
const closed = () => () => {}

/** The marks of this variant; null in an ordinary world, which is never asked for any. Asked when a view opens and after a save on the page, never in between. */
export function useVariantMarks(): VariantMarks | null {
  const isVariant = useIsVariant() === true
  return useSyncExternalStore(isVariant ? open : closed, useCallback(() => isVariant ? current : null, [isVariant]))
}

/** The id of an object as the marks have it: a room is ("place", "room"), a prop variant ("prop", "uid"). */
const idOf = (parts: string[]) => parts.map((part) => part.replace(/~/g, '~0').replace(/\//g, '~1')).join('/')

export const markOf = (all: VariantMarks | null, kind: string, ...parts: string[]): Mark | undefined => all?.marks?.[kind]?.[idOf(parts)]

const WORDS: Record<Mark, string> = { own: 'own version', only_here: 'only here', part: 'partly own' }

/** The word for a mark. */
export const markWord = (mark: Mark, t: (en: string) => string) => t(WORDS[mark])

/** The word for a prop: of one with variants of its own it says how many. */
export function propWord(all: VariantMarks | null, prop: string, t: (en: string) => string): string | undefined {
  if (markOf(all, 'prop', prop) !== 'part') return undefined
  const start = idOf([prop]) + '/'
  const own = Object.keys(all?.marks?.prop_variant ?? {}).filter((id) => id.startsWith(start)).length
  return own === 0 ? undefined : own === 1 ? t('one variant is own') : t('{count} variants are own').replace('{count}', String(own))
}

const LIST_KEY = 'ga:variant:list'

/** Goes to the tab Variant and there to this list of the overrides. */
export function openVariantList(list: string): void {
  try { sessionStorage.setItem(LIST_KEY, list) } catch { /* storage disabled: the tab opens with its overview */ }
  window.location.hash = '#/variant'
}

/** The list openVariantList() asked for, once. */
export function takeWantedList(): string | null {
  try {
    const wanted = sessionStorage.getItem(LIST_KEY)
    if (wanted) sessionStorage.removeItem(LIST_KEY)
    return wanted
  } catch { return null }
}
