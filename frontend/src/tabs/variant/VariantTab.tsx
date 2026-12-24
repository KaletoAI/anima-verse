import { useCallback, useEffect, useRef, useState } from 'react'
import { ConfirmDialog, Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import { formatDateTime, useClockSettings } from '../../lib/clockFormat'
import { setUnsavedGuard } from '../../lib/unsavedGuard'
import { takeWantedList } from '../../lib/variantMarks'
import { CharacterList, type CharacterStep } from './CharacterList'
import { ParkedList } from './ParkedList'
import { Overrides } from './OwnMedia'
import { VariantLists } from './VariantList'
import { countOf, fieldOf, keyOf, nameOf, type BaseCharacter, type Decidable, type Decision, type Look, type Named, type Parked, type Preview, type Row, type Spot, type Take, type Value,
  type VariantState } from './types'

const URL = '/admin/variant'
const POLL_MS = 10_000

type Sub = 'overview' | 'changes' | 'conflicts' | 'parked' | 'overrides' | 'waiting' | 'characters'
type Act = 'sync' | 'undo' | 'automatic' | 'dismiss' | 'parked' | 'character'
/** Put into words when it is shown, so it is always in the language of the page; only what the server answered stays as it came. */
type Words = (t: (text: string) => string) => string
interface Answer { failed: boolean; text: Words; names?: Array<Named & { field?: string }>; files?: string[] }

const CHANGES = [
  { change: 'new' as const, label: 'New', hint: 'The base has added these. A sync brings them.' },
  { change: 'changed' as const, label: 'Changed', hint: 'The base has changed these and this variant has not. A sync takes the changes over.' },
  { change: 'deleted' as const, label: 'Deleted', hint: 'A sync removes these, with everything of the base in them. Props and lights of your own that stand there are parked. People who stand there are moved, and things players laid there go to the nearest place.' },
  { change: 'parked' as const, label: 'Parked', hint: 'Your own objects in rooms or places the base has deleted. A sync takes them out and keeps them under “Parked”, until you set them down in another room or delete them.' },
  { change: 'stale_media' as const, label: 'Model out of date', hint: 'After the sync these still show a model that was made for another description. No sync makes a model or a picture; you start it under “Overrides”, “Own media”.' },
]
const CONFLICTS = [
  { change: 'conflict' as const, label: 'Conflicts', hint: 'Base and variant say different things here. Until you decide, this variant stays as it is. “Keep the variant” makes it an own version.' },
  { change: 'position' as const, label: 'Position', hint: 'Your own objects that stand wrongly now, because the base has built or changed something there. “Keep the variant” leaves an object where it is and removes the hint at once; it comes back when the base changes something there again. “Take the base” deletes the object with the next sync. You can also move it, in the floor plan of its place or on the map.' },
  { change: 'mention' as const, label: 'Mentions', hint: 'Texts here that name a character of the base who is not active in this variant. Nothing is rewritten: change the text, release the character, or leave it. “Leave it” removes the row at once; it comes back when the text changes. A name that is also an ordinary word can be meant as that word.' },
]
const OVERRIDES = [
  { change: 'own' as const, label: 'Own version', hint: 'Changed in this variant and not in the base. They stay. “Take the base” gives up the own version. If you give up only the model of an object, your own values it is made from, such as its text or its size, go with it.' },
  { change: 'only_here' as const, label: 'Only here', hint: 'Added in this variant. They stay. “Take the base” deletes them, because the base does not have them.' },
  { change: 'hidden' as const, label: 'Hidden here', hint: 'Deleted in this variant, but still in the base. They stay hidden. “Take the base” brings them back.' },
]
const WAITING = [
  { change: 'held' as const, label: 'Waiting', hint: 'These belong to characters of the base or name them, so they are not in this variant. Release the characters they wait for under “Characters”, and the next sync brings them. Of a prop only the pictures of these characters wait.' },
]

/**
 * Game-Admin → Variant, only in a world that follows another one: where it stands, what a sync would do, what is to be decided.
 * Decisions are collected here and take effect with the next sync, so one undo takes them all back.
 */
export function VariantTab() {
  const { t, lang } = useI18n()
  const inLang = `?lang=${encodeURIComponent(lang)}`
  const clock = useClockSettings()
  const [state, setState] = useState<VariantState | null>(null)
  const [loadError, setLoadError] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [previewError, setPreviewError] = useState('')
  /** The last comparison did not work, so the lists are still those of the one before. */
  const [stale, setStale] = useState(false)
  const [last, setLast] = useState<Look | null>(null)
  const [decisions, setDecisions] = useState<ReadonlyMap<string, Decision>>(new Map())
  const [outdated, setOutdated] = useState<Preview['outdated']>([])
  /** The decisions the shown preview was made with. */
  const [previewed, setPreviewed] = useState<ReadonlyMap<string, Decision>>(decisions)
  const [sub, setSub] = useState<Sub>('overview')
  /** Another view leads here and names the list it means. */
  const [wanted, setWanted] = useState<string | null>(null)
  useEffect(() => {
    const list = takeWantedList()
    if (!list) return
    setWanted(list)
    setSub('overrides')
  }, [])
  const [busy, setBusy] = useState<'' | 'preview' | Act>('')
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [asking, setAsking] = useState<'' | 'sync' | 'undo'>('')
  /** How often something was done here: the parked objects are loaded again after each. */
  const [done, setDone] = useState(0)
  const decided = useRef(decisions)
  useEffect(() => { decided.current = decisions }, [decisions])

  useEffect(() => {
    setUnsavedGuard(() => decided.current.size > 0)
    return () => setUnsavedGuard(null)
  }, [])

  const load = useCallback(async () => {
    try {
      setState(await apiGet<VariantState>(URL + inLang))
      setLoadError('')
    } catch (e) {
      setLoadError((e as Error).message)
    }
  }, [inLang])

  const looks = useRef(0)
  const look = useCallback(async (chosen: ReadonlyMap<string, Decision>) => {
    const mine = ++looks.current
    try {
      const said = await apiPost<Preview>(`${URL}/preview${inLang}`, { decisions: [...chosen.values()] })
      if (mine !== looks.current) return        // a later one answers
      const without = (all: ReadonlyMap<string, Decision>) => {
        const old = said.outdated.map((one) => keyOf(one.change, one)).filter((key) => all.has(key) && all.get(key) === chosen.get(key))
        return old.length ? new Map([...all].filter(([key]) => !old.includes(key))) : all
      }
      const left = without(chosen)
      decided.current = decided.current === chosen ? left : without(decided.current)
      setDecisions(decided.current)
      setPreview(said)
      setPreviewed(left)
      if (said.outdated.length) setOutdated(said.outdated)
      setPreviewError('')
      setStale(false)
    } catch (e) {
      if (mine !== looks.current) return
      setPreviewError((e as Error).message)
      setStale(true)
    }
  }, [inLang])

  useEffect(() => {
    void load()
    const again = setInterval(() => { if (!document.hidden) void load() }, POLL_MS)
    return () => clearInterval(again)
  }, [load])

  // Another export, or a sync that was not started here: the shown comparison is no longer the right one.
  const stands = state && !state.running ? `${state.number}/${state.base_number}/${state.last_sync?.finished_at}/${state.reachable}/${state.engine_matches}` : ''
  useEffect(() => {
    if (!stands) return
    setLast(null)
    void look(decided.current)
  }, [stands, look])

  const act = async (kind: Act, work: () => Promise<Answer | null>) => {
    setBusy(kind)
    setAnswer(null)
    setOutdated([])
    try {
      setAnswer(await work())
    } catch (e) {
      setAnswer({ failed: true, text: () => (e as Error).message })
      if (kind === 'sync' || kind === 'dismiss') await look(decided.current)     // a refused decision is taken out and named there
    }
    setLast(null)
    setDone((n) => n + 1)
    await load()
    setBusy('')
  }

  const runSync = async (): Promise<Answer> => {
    const said = await apiPost<{ number: number; written: boolean; counts: Record<string, number>; open: Preview['open']; kept_files?: string[]; unfinished?: string
      arrived?: string[]; blocked?: VariantState['blocked']; not_here?: string[]; missing?: Array<{ name: string; what: string; id: string }> }>(
      `${URL}/sync${inLang}`, { decisions: [...decisions.values()] })
    const open = new Set(said.open.map((one) => keyOf(one.change, one)))         // these are still to be carried out, as is what was decided meanwhile
    decided.current = new Map([...decided.current].filter(([key, one]) => open.has(key) || decisions.get(key) !== one))
    setDecisions(decided.current)
    await look(decided.current)
    if (said.unfinished) return { failed: true, text: (t) => t('The sync counts, but not all of its files are in place yet: {error}').replace('{error}', () => said.unfinished!), files: said.kept_files }
    const words: Words = (t) => {
      let text = said.written ? t('Export {number} is taken over: {new} new, {changed} changed, {deleted} deleted.')
        .replace('{number}', String(said.number)).replace('{new}', String(said.counts.new)).replace('{changed}', String(said.counts.changed))
        .replace('{deleted}', String(said.counts.deleted)) : said.blocked?.some((one) => !said.not_here?.includes(one.name)) ? '' : t('There was nothing to take over.')
      if (said.written && said.counts.parked) text += ' ' + t('Own objects without a room now: {count}. They wait under “Parked”.').replace('{count}', String(said.counts.parked))
      if (said.arrived?.length) text += ' ' + t('Characters that have come: {names}.').replace('{names}', () => said.arrived!.join(', '))
        + ' ' + t('A player sees them once they are allowed for that player under Users.')
      const refused = (template: string, here: boolean) => {
        const rows = (said.blocked ?? []).filter((one) => !said.not_here?.includes(one.name) === here)
        if (rows.length) text += ' ' + t(template).replace('{names}', () => rows.map((one) => `${one.name} (${t(one.reason)})`).join(', '))
      }
      refused('Retired here: {names}.', true)
      refused('Released, but could not come: {names}.', false)
      const lacks = (template: string, nowhere: boolean) => {
        const names = new Set((said.missing ?? []).filter((one) => (one.what === 'place' && !one.id) === nowhere).map((one) => one.name))
        if (names.size) text += ' ' + t(template).replace('{names}', () => [...names].join(', '))
      }
      lacks('Not everything of {names} could come, see “Characters”.', false)
      lacks('No home or schedule says where these belong, so they stand nowhere: {names}.', true)
      text = text.trim()
      return said.open.length ? `${text} ${t('Not carried out, because something else here needs them:')}` : text
    }
    return { failed: said.open.length > 0, text: words, names: said.open, files: said.kept_files }
  }
  const sync = () => act('sync', runSync)

  /** What an admin decides about a character counts at once; the lists change with it. */
  const step = (what: CharacterStep, one: BaseCharacter, alsoSync: boolean, age?: number) => act('character', async () => {
    const path = `/characters/${encodeURIComponent(one.name)}`
    if (what === 'delete') await apiDelete(path)
    else await apiPost(`${URL}${path}/${what}${inLang}`, what === 'own' ? { age } : {})
    const said = (text: string): Answer => ({ failed: false, text: (t) => t(text).replace('{name}', () => one.name) })
    if (alsoSync) {
      try {
        return await runSync()
      } catch (e) {
        await look(decided.current)
        const stands = said('{name} is released, but the sync did not run. It comes with the next one.')
        return { failed: true, text: (t) => `${stands.text(t)} ${(e as Error).message}` }
      }
    }
    await look(decided.current)
    if (what === 'seen') return null
    return said({
      release: one.came ? '{name} is back.' : '{name} is released and comes with the next sync.', withdraw: one.came ? '{name} is retired.' : '{name} is not released any more.',
      exclude: '{name} is excluded.', include: '{name} is not excluded any more.', own: '{name} belongs to this world now.', delete: '{name} is deleted.',
    }[what])
  })

  const undo = () => act('undo', async () => {
    const said = await apiPost<{ restored: number; kept: Named[]; kept_files?: string[] }>(`${URL}/undo${inLang}`, {})
    await look(decided.current)
    return { failed: false, text: (t) => t('The last sync is undone. Automatic is off.') + (said.kept.length ? ' ' + t('Changed since, so these stay:') : ''), names: said.kept, files: said.kept_files }
  })

  const setAutomatic = (on: boolean) => act('automatic', async () => {
    await apiPost(`${URL}/automatic${inLang}`, { on })
    return null
  })

  /** Lists from before a comparison that failed are loaded again: it may have been these decisions. */
  const choose = (next: ReadonlyMap<string, Decision>) => {
    decided.current = next
    setDecisions(next)
    setPreviewError('')
    if (stale) void look(next)
  }

  /** About all of a row, or about one value of it: whichever comes later replaces the other. */
  const decide = (change: Decidable, row: Row, take: Take | null, value?: Value) => {
    const about = { change, kind: row.kind, id: row.id, field: value?.field ?? '' }, mark = value ? value.mark : row.mark
    const replaced = (one: { change: string; kind: string; id: string; field: string }) => one.change === change && one.kind === row.kind && one.id === row.id
      && (!about.field || !one.field || one.field === about.field)
    const next = new Map([...decisions].filter(([, one]) => !replaced(one)))
    if (take && mark) next.set(keyOf(change, about), { ...about, take, mark })
    choose(next)
    setOutdated((all) => all.filter((one) => !replaced(one)))       // decided anew
  }

  const dismiss = (row: Row) => act('dismiss', async () => {
    const { kind, id, what, other, mark } = row
    await apiPost(`${URL}/hints/dismiss${inLang}`, { kind, id, what, other: other ? { kind: other.kind, id: other.id } : null, mark })
    if (!row.texts) decided.current = new Map([...decided.current].filter(([key]) => key !== keyOf('only_here', row)))      // it stays
    setDecisions(decided.current)
    await look(decided.current)
    return { failed: false, text: (t) => t(row.texts ? 'The texts of {name} stay as they are.' : '{name} stays where it is.').replace('{name}', () => nameOf(row, t)) }
  })

  const setDown = (one: Parked, spot: Spot, where: string) => act('parked', async () => {
    const said = await apiPost<{ other_variant?: boolean }>(`${URL}/parked/${one.id}/place${inLang}`, { place: spot.place, room: spot.room })
    await look(decided.current)
    return { failed: false, text: (t) => t('{name} stands in {room} now. You can move it in the floor plan of the place.').replace('{name}', () => one.name).replace('{room}', () => where)
      + (said.other_variant ? ' ' + t('It looks different: the variant of the prop it showed is not available any more, so it shows the default model.') : '') }
  })

  const deleteParked = (one: Parked) => act('parked', async () => {
    await apiDelete(`${URL}/parked/${one.id}${inLang}`)
    await look(decided.current)
    return { failed: false, text: (t) => t('{name} is deleted.').replace('{name}', () => one.name) }
  })

  const showPreview = async () => {
    setBusy('preview')
    setOutdated([])
    await look(decisions)
    setSub('changes')
    setBusy('')
  }

  const showLast = async () => {
    try {
      setLast(await apiGet<Look>(`${URL}/last${inLang}`))
    } catch (e) {
      setAnswer({ failed: true, text: () => (e as Error).message })
    }
  }

  if (!state) return <div className="ga-page-scroll">{loadError
    ? <><span role="alert" className="ga-status-danger">{t('Failed to load')}: {loadError}</span> <button type="button" className="ga-btn ga-btn-sm" onClick={() => void load()}>{t('Reload')}</button></>
    : t('Loading…')}</div>

  const given = new Set([...decisions.values()].filter((one) => one.take === 'base').map((one) => JSON.stringify([one.kind, one.id]))).size
  const subs: Array<{ id: Sub; label: string; count?: number }> = [
    { id: 'overview', label: 'Overview' },
    { id: 'changes', label: 'Changes', count: countOf(preview, 'new', 'changed', 'deleted', 'parked') },
    { id: 'conflicts', label: 'Conflicts', count: countOf(preview, 'conflict', 'position', 'mention') },
    ...(state.parked || sub === 'parked' ? [{ id: 'parked' as const, label: 'Parked', count: state.parked }] : []),
    { id: 'overrides', label: 'Overrides', count: countOf(preview, 'own', 'only_here', 'hidden') },
    { id: 'waiting', label: 'Waiting', count: countOf(preview, 'held') },
    { id: 'characters', label: 'Characters', count: state.to_decide },
  ]
  const blocked = busy !== '' || state.running || state.run_open
  const lastSync = state.last_sync
  const wasDone = lastSync !== null && ['committed', 'done'].includes(lastSync.status)

  return <div className="ga-page-scroll ga-variant">
    <ConfirmDialog open={asking === 'undo'} danger title={t('Undo last sync')} confirmLabel={t('Undo last sync')}
      message={t('Everything the last sync brought or removed goes back, your decisions with it. Automatic is switched off, otherwise the next export would bring it all again.\n\nWhat somebody has changed since stays. Of places the sync deleted, homes, schedules, known places and the positions of people are not brought back.\n\nWhat it parked stands in its old room again. What you have set down or deleted since stays as it is.')}
      onConfirm={() => { setAsking(''); void undo() }} onClose={() => setAsking('')} />
    <ConfirmDialog open={asking === 'sync'} danger title={t('Sync now')} confirmLabel={t('Sync now')}
      message={t('For {count} objects you chose “Take the base”. What this variant has of its own there is replaced or deleted. “Undo last sync” brings it back until the next sync.')
        .replace('{count}', String(given))}
      onConfirm={() => { setAsking(''); void sync() }} onClose={() => setAsking('')} />

    <div className="ga-atm-grid">
      <Field label={t('Variant')}><span>{state.name}</span></Field>
      <Field label={t('Follows')}><code className="ga-variant-path">{state.base}</code></Field>
      <Field label={t('Taken over')}><span>{state.number ? t('Export {number}').replace('{number}', String(state.number)) : '—'}</span></Field>
      <Field label={t('Newest export of the base')}><span className={state.waiting ? 'ga-field-warn' : undefined}>
        {state.base_number ? t('Export {number}').replace('{number}', String(state.base_number)) : '—'}</span></Field>
    </div>
    {loadError && <p role="alert" className="ga-status-danger">{t('Failed to load')}: {loadError}</p>}
    {state.error && <p role="alert" className="ga-status-danger">{state.error}</p>}
    {state.unfinished && <p role="alert" className="ga-status-danger">
      {state.lost_hint || t('Not all files of the last sync are in place yet. The server tries again by itself.')}
      {state.lost_files.length > 0 && <Files files={state.lost_files} />}
    </p>}
    {state.homeless.length > 0 && <p className="ga-field-warn">{t('The place of these characters was deleted, and they have no place now: {names}.').replace('{names}', () => state.homeless.join(', '))}</p>}
    {state.run_open && <p className="ga-field-warn">{t('A World Dev run is open. Accept or discard it first.')}</p>}

    <div className="ga-variant-filter">
      <button type="button" className="ga-btn" disabled={busy !== '' || state.running} onClick={() => void showPreview()}>{busy === 'preview' ? t('Comparing…') : t('Preview')}</button>
      <button type="button" className="ga-btn ga-btn-primary" disabled={blocked || !!state.error} onClick={() => { if (given) setAsking('sync'); else void sync() }}>
        {busy === 'sync' || state.running ? t('Sync is running…') : t('Sync now')}</button>
      <button type="button" className="ga-btn" disabled={blocked || !state.can_undo} onClick={() => setAsking('undo')}>{busy === 'undo' ? t('Undoing…') : t('Undo last sync')}</button>
      <label className="ga-check-row" title={t('Takes a new export of the base over by itself. Conflicts and own versions stay as they are.')}>
        <input type="checkbox" checked={state.automatic} disabled={busy !== ''} onChange={(e) => void setAutomatic(e.target.checked)} />
        {t('Automatic')}
      </label>
      {decisions.size > 0 && <span className="ga-field-warn">
        {t('Decisions for the next sync: {count}').replace('{count}', String(decisions.size))}{' '}
        <button type="button" className="ga-btn ga-btn-sm" onClick={() => { choose(new Map()); setOutdated([]) }}>{t('Drop decisions')}</button>
      </span>}
    </div>
    {state.undo_hint && <p className="ga-form-hint">{state.undo_hint}</p>}
    {answer && <div role={answer.failed ? 'alert' : 'status'} className={answer.failed ? 'ga-status-danger' : 'ga-status-ok'}>
      {answer.text(t)}
      {!!answer.names?.length && <Names names={answer.names} />}
      {!!answer.files?.length && <div>{t('These files were changed meanwhile and stay as they are:')}<Files files={answer.files} /></div>}
    </div>}

    {outdated.length > 0 && <div role="alert" className="ga-field-warn">
      {t('These have changed since you decided about them. Your decisions about them are dropped; decide anew:')}<Names names={outdated} />
    </div>}

    <nav className="ga-subtabs" aria-label={t('Variant')}>
      {subs.map((one) => <button key={one.id} type="button" aria-pressed={sub === one.id} onClick={() => { setSub(one.id); setWanted(null) }}
        className={`ga-btn ga-btn-sm${sub === one.id ? ' ga-btn-primary' : ''}`}>{t(one.label)}{one.count ? ` (${one.count})` : ''}</button>)}
    </nav>
    {previewError && previewError !== answer?.text(t) && <p role="alert" className="ga-status-danger">{previewError}</p>}
    {stale && preview && sub !== 'characters' && sub !== 'parked' && <p className="ga-field-warn">{t('The lists are those of an earlier comparison and not up to date. If decisions contradict each other, take one of them back; the lists are then loaded again.')}</p>}
    {!stale && previewed !== decisions && (sub === 'changes' || sub === 'overview') && decisions.size + previewed.size > 0
      && <p className="ga-field-warn">{t('Your decisions have changed. “Preview” shows what the sync does with them.')}</p>}
    {sub !== 'overview' && sub !== 'characters' && sub !== 'parked' && !preview && !previewError && <p>{t('Comparing…')}</p>}

    {sub === 'overview' && <>
      {!state.waiting && !state.error && <p>{t('This variant stands at the newest export of the base.')}</p>}
      {state.waiting && <p>{t('The base has a newer export. A sync takes it over.')}</p>}
      <p>{t('Surface textures, shared items and animation clips belong to the program, not to a world: a change to them shows in both worlds at once.')}</p>
      {preview && preview.groups.length > 0 && <dl className="ga-variant-counts">
        {[...CHANGES, ...CONFLICTS, ...OVERRIDES, ...WAITING].filter((list) => countOf(preview, list.change) > 0)
          .map((list) => <div key={list.change}><dt>{t(list.label)}</dt><dd>{countOf(preview, list.change)}</dd></div>)}
      </dl>}
      {lastSync && <section className="ga-fieldset">
        <div className="ga-fieldset-title">{t(lastSync.action === 'undo' ? 'Last step: undo' : lastSync.action === 'create' ? 'Last step: created' : 'Last step: sync')}</div>
        <p>{lastSync.finished_at && formatDateTime(lastSync.finished_at, clock)}{' '}
          {wasDone && t('{new} new, {changed} changed, {deleted} deleted').replace('{new}', String(state.counts.new ?? 0))
            .replace('{changed}', String(state.counts.changed ?? 0)).replace('{deleted}', String(state.counts.deleted ?? 0))}
          {wasDone && lastSync.action === 'sync' && !!state.counts.parked && `. ${t('Own objects parked: {count}.').replace('{count}', String(state.counts.parked))}`}</p>
        {lastSync.error && <p className="ga-status-danger">{lastSync.error}</p>}
        {wasDone && lastSync.action !== 'create' && !last && <button type="button" className="ga-btn ga-btn-sm" onClick={() => void showLast()}>{t('Show what changed')}</button>}
        {wasDone && last && <VariantLists look={last} lists={DONE} />}
      </section>}
    </>}
    {sub === 'changes' && preview && <>
      {preview.open.length > 0 && <div className="ga-field-warn">{t('These decisions cannot be carried out, because something else here needs the object:')}<Names names={preview.open} /></div>}
      <VariantLists look={preview} lists={CHANGES} />
    </>}
    {sub === 'conflicts' && preview && <VariantLists look={preview} lists={CONFLICTS} decisions={decisions} onDecide={decide} onDismiss={(row) => void dismiss(row)} blocked={blocked} />}
    {sub === 'parked' && <ParkedList state={`${stands}/${state.parked}/${done}`} blocked={blocked} onSetDown={(one, spot, where) => void setDown(one, spot, where)}
      onDelete={(one) => void deleteParked(one)} />}
    {sub === 'overrides' && preview && <Overrides lists={OVERRIDES} state={`${stands}/${done}`} look={preview} first={wanted} decisions={decisions} onDecide={decide} blocked={blocked} />}
    {sub === 'waiting' && preview && <VariantLists look={preview} lists={WAITING} />}
    {sub === 'characters' && <>
      <p className="ga-form-hint">{t('No character of the base comes by itself: release each one you want here. It then follows the base, and its chats and memories belong to this world. A character the base deletes or does not accept any more is retired here, and nothing of it is deleted.')}</p>
      <CharacterList state={`${stands}/${state.to_decide}/${state.arrived.length}/${state.blocked.length}/${done}`} given={given} blocked={busy !== ''} onStep={(...asked) => void step(...asked)} />
      <h3>{t('Characters of this world without an accepted age')}</h3>
      <p className="ga-form-hint">{t('In a variant a character is active only when its age is a plain number of 18 or more. This holds for animals and temporary NPCs too and cannot be switched off. The characters below take no part until you enter such an age under Characters; then they come back by themselves.')}</p>
      {state.retired.length === 0 ? <p className="ga-hint">{t('Every character of this world has an accepted age.')}</p>
        : <table className="ga-sched-table"><thead><tr><th>{t('Name')}</th><th>{t('Reason')}</th></tr></thead>
          <tbody>{state.retired.map((one) => <tr key={one.name}><td>{one.name}</td><td>{t(one.reason)}</td></tr>)}</tbody></table>}
    </>}
  </div>
}

const DONE = [
  { change: 'new' as const, label: 'New', hint: 'These have come.' },
  { change: 'changed' as const, label: 'Changed', hint: 'These were changed.' },
  { change: 'deleted' as const, label: 'Deleted', hint: 'These are gone.' },
  { change: 'stale_media' as const, label: 'Out of date', hint: 'Pictures or models of these were made for another description than the one they have since this sync. Start new ones under “Overrides”, “Own media”.' },
]

function Names({ names }: { names: Array<Named & { field?: string }> }) {
  const { t } = useI18n()
  return <Files files={names.map((one) => [...one.inside, nameOf(one, t)].join(' › ') + (one.field ? `: ${fieldOf(one.kind, one.field, t).words}` : ''))} />
}

/** A list that may be long: the first ones, and how many more there are. */
function Files({ files }: { files: string[] }) {
  return <ul style={{ margin: 0, paddingLeft: 18 }}>
    {files.slice(0, 20).map((file, i) => <li key={i}>{file}</li>)}
    {files.length > 20 && <li>+{files.length - 20}</li>}
  </ul>
}
