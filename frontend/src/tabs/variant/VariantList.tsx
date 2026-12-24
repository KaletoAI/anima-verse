import { Fragment, useEffect, useState, type ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { KINDS, fieldOf, keyOf, nameOf, ownId, type Change, type Decidable, type Decision, type Look, type Row, type Take, type Value } from './types'

const ROWS = 50

const REASONS: Record<string, string> = {
  'both changed': 'Changed in both worlds.',
  'deleted in base': 'Deleted in the base. It stays because it holds something of this variant, or something that stays needs it.',
  'same id': 'Both worlds added something of their own under this id.',
  'file exists': 'Both worlds added a file of their own here.',
  'in use': 'The base no longer shows this prop variant, but it is chosen here.',
  parked: 'Deleted in the base. It stays because a parked object shows it.',
}
const HELD_ITEM = 'Deleted in the base. It stays because a character here has it.'

/** What is wrong with where an own object stands. The other object, if there is one, follows the sentence. */
const POSITIONS: Record<string, string> = {
  'outside room': 'It reaches out of its room, through a wall.',
  'off wall': 'It belongs on a wall, but does not hang properly on one any more.',
  'in doorway': 'It stands in front of a door.',
  'in elevator': 'It stands in the shaft of the elevator.',
  overlaps: 'It takes up the same space as this object of the base:',
  'in building': 'It stands inside a building of the base:',
  'outside place': 'It reaches over the boundary of its place.',
  'not checked': 'It cannot be told whether it stands well, because something here cannot be read. The log of the server says what.',
}
const AROUND = 'This object of the base stands inside it:'
const UNREADABLE = 'It cannot be told whether it stands well, because this cannot be read:'

function whatIsWrong(row: Row): string {
  if (row.what === 'in building' && row.other?.kind !== 'room') return AROUND
  if (row.what === 'not checked' && row.other) return UNREADABLE
  return POSITIONS[row.what ?? ''] ?? row.what ?? ''
}

function FieldName({ kind, field }: { kind: string; field: string }) {
  const { t } = useI18n()
  const { words, grouped } = fieldOf(kind, field, t)
  return grouped ? <strong>{words}</strong> : <code>{words}</code>
}

/** The tab where the texts of such an object are written. */
const WHERE: Record<string, string> = {
  place: 'Locations', room: 'Locations', placement: 'Locations', marker: 'Locations', room_light: 'Locations', facade_sign: 'Locations', npc_slot: 'Locations',
  rule: 'Rules', quest: 'Quests', item: 'Items', prop: 'Props', prop_variant: 'Props', character: 'Characters', pose: 'Poses', world_prop: 'Map', scenery: 'Map',
}

/** Whether the column beside the name has something for this row; a new, deleted or parked object is named and that is all. */
const saysMore = (row: Row) => !!row.texts?.length || !!row.what || !!row.characters?.length || !!row.values?.some((value) => value.reason || value.field) || !!row.fields?.some(Boolean)

/** Texts that name somebody who is not here, with the names marked. */
function Texts({ row }: { row: Row }) {
  const { t } = useI18n()
  return <>
    {row.texts!.map(({ field, pieces, more }) => <div key={field} data-field={field}>
      <FieldName kind={row.kind} field={field} />
      {pieces.map((text, i) => <div key={i} className="ga-variant-text">{text.map(([said, isName], j) => isName ? <mark key={j}>{said}</mark> : said)}</div>)}
      {more > 0 && <div className="ga-sched-muted">{t('and {count} more').replace('{count}', String(more))}</div>}
    </div>)}
    {WHERE[row.kind] && <div className="ga-sched-muted">{t('To change it: tab “{tab}”').replace('{tab}', () => t(WHERE[row.kind]))}</div>}
  </>
}

/** "Keep the variant" and "Take the base", as far as they are offered. */
function Choice({ label, takes, decided, onTake }: { label: string; takes: Take[]; decided?: Take; onTake: (take: Take | null) => void }) {
  const { t } = useI18n()
  return <div className="ga-variant-choice" role="group" aria-label={label}>
    {takes.map((take) => <button key={take} type="button" aria-pressed={decided === take}
      className={`ga-btn ga-btn-sm${decided === take ? ' ga-btn-primary' : ''}`} onClick={() => onTake(decided === take ? null : take)}>
      {t(take === 'base' ? 'Take the base' : 'Keep the variant')}
    </button>)}
  </div>
}

/**
 * One list of a comparison: filtered by kind and text, one page at a time. With `onDecide` each row offers what can be decided about it, and
 * each value of a row with several.
 */
export function VariantList({ look, change, decisions, onDecide, onDismiss, blocked }: {
  look: Look
  change: Change
  decisions?: ReadonlyMap<string, Decision>
  /** null takes the decision back. */
  onDecide?: (row: Row, take: Take | null, value?: Value) => void
  /** The hint of this row goes at once. */
  onDismiss?: (row: Row) => void
  blocked?: boolean
}) {
  const { t, lang } = useI18n()
  const [kind, setKind] = useState('')
  const [text, setText] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ offset: number; total: number; rows: Row[] } | null>(null)
  const [error, setError] = useState('')

  const groups = look.groups.filter((group) => group.change === change)
  // a kind that a newer comparison no longer has
  const shownKind = groups.some((group) => group.kind === kind) ? kind : ''

  useEffect(() => {
    const abort = new AbortController()
    const query = new URLSearchParams({ token: look.token, change, kind: shownKind, text, offset: String(offset), lang })
    const later = setTimeout(() => {
      apiGet<{ total: number; rows: Row[] }>(`/admin/variant/rows?${query}`, { signal: abort.signal })
        .then((said) => { setPage({ ...said, offset }); setError('') })
        .catch((e: Error) => { if (!abort.signal.aborted) setError(e.message) })
    }, text ? 250 : 0)
    return () => { clearTimeout(later); abort.abort() }
  }, [look.token, change, shownKind, text, offset, lang])

  if (!groups.length) return <p className="ga-hint">{t('Nothing here.')}</p>
  const all = groups.reduce((sum, group) => sum + group.count, 0)
  const more = page?.rows.some(saysMore)
  const reasonOf = (row: Row, reason: string) => t(reason === 'in use' && row.kind === 'item' ? HELD_ITEM : REASONS[reason] ?? reason)

  return <div className="ga-variant-list">
    <div className="ga-variant-filter">
      <select className="ga-input" aria-label={t('Object type')} value={shownKind} onChange={(e) => { setKind(e.target.value); setOffset(0) }}>
        <option value="">{t('All object types')} ({all})</option>
        {groups.map((group) => <option key={group.kind} value={group.kind}>{t(KINDS[group.kind] ?? group.kind)} ({group.count})</option>)}
      </select>
      <input className="ga-input" type="search" placeholder={t('Search name or id')} aria-label={t('Search name or id')} value={text}
        onChange={(e) => { setText(e.target.value); setOffset(0) }} />
    </div>
    {error && <p role="alert" className="ga-status-danger">{error}</p>}
    {page && <table className="ga-sched-table">
      <thead><tr><th>{t('Object type')}</th><th>{t('Name')}</th>{more && <th>{t(change === 'held' ? 'Waits for' : 'What')}</th>}{onDecide && <th>{t('Decision')}</th>}</tr></thead>
      <tbody>{page.rows.map((row, at) => {
        const isHint = change === 'position'
        const group = row.names?.join(', ')
        const decided = decisions?.get(keyOf(isHint ? 'only_here' : change, row))?.take
        const takes = (row.choices ?? []).slice().reverse()
        const several = (row.values?.length ?? 0) > 1
        return <Fragment key={keyOf(change, row) + (isHint ? JSON.stringify([row.what, row.other?.kind, row.other?.id]) : '')}>
        {group && group !== page.rows[at - 1]?.names?.join(', ') && <tr className="ga-variant-group"><th colSpan={4} scope="colgroup">{group}</th></tr>}
        <tr data-object={`${row.kind}:${row.id}`}>
          <td>{t(KINDS[row.kind] ?? row.kind)}</td>
          <td className="ga-variant-name" title={row.id}>{row.inside.length > 0 && <span className="ga-sched-muted">{row.inside.join(' › ')} › </span>}{nameOf(row, t)}
            {(change === 'parked' || row.apart) && <span className="ga-sched-muted"> {row.apart ?? ownId(row.id)}</span>}</td>
          {more && <td className="ga-variant-what">{row.texts ? <Texts row={row} />
            : isHint ? <>{t(whatIsWrong(row))}{row.other && <>{' '}{t(KINDS[row.other.kind] ?? row.other.kind)}{' '}
            <strong title={row.other.id}>{[...row.other.inside, nameOf(row.other, t)].join(' › ')}</strong>
            {row.other.apart && <span className="ga-sched-muted"> {row.other.apart}</span>}</>}</>
            : row.characters ? (row.any ? t('One of these: {names}').replace('{names}', () => row.characters!.join(', ')) : row.characters.join(', '))
            : row.values ? row.values.map((value) => <div key={value.field} className="ga-variant-value" data-field={value.field}><div>
              {value.reason && <div>{reasonOf(row, value.reason)}</div>}
              {value.field && <>
                <FieldName kind={row.kind} field={value.field} />
                <dl>
                  {value.reason && <><dt>{t('Base before')}</dt><dd>{value.base ?? '—'}</dd></>}
                  <dt>{t('Base now')}</dt><dd>{value.new ?? '—'}</dd>
                  <dt>{t('Here')}</dt><dd>{value.variant ?? '—'}</dd>
                </dl>
              </>}
            </div>
            {onDecide && several && value.field && value.mark && <Choice label={`${t('Decision')}: ${fieldOf(row.kind, value.field, t).words}`} takes={takes}
              decided={decisions?.get(keyOf(change, { ...row, field: value.field }))?.take} onTake={(take) => onDecide(row, take, value)} />}
            </div>)
              : (row.fields ?? []).filter(Boolean).map((field) => <FieldName key={field} kind={row.kind} field={field} />)}</td>}
          {onDecide && <td>{change === 'mention'
            ? <button type="button" className="ga-btn ga-btn-sm" disabled={blocked} onClick={() => onDismiss?.(row)}>{t('Leave it')}</button>
            : isHint ? <div className="ga-variant-choice" role="group" aria-label={t('Decision')}>
            {row.mark && <button type="button" className="ga-btn ga-btn-sm" disabled={blocked} onClick={() => onDismiss?.(row)}>{t('Keep the variant')}</button>}
            {row.only_here_mark && <Choice label={t('Decision')} takes={['base']} decided={decided} onTake={(take) => onDecide(row, take)} />}
          </div> : <>
            {several && <div className="ga-sched-muted">{t('All of it:')}</div>}
            <Choice label={t('Decision')} takes={takes} decided={decided} onTake={(take) => onDecide(row, take)} />
          </>}</td>}
        </tr></Fragment>
      })}</tbody>
    </table>}
    {page && page.total === 0 && <p className="ga-hint">{t('Nothing matches.')}</p>}
    {page && page.total > ROWS && <div className="ga-variant-filter">
      <button type="button" className="ga-btn ga-btn-sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - ROWS))}>{t('Previous page')}</button>
      <span className="ga-sched-muted">{page.offset + 1}–{Math.min(page.offset + ROWS, page.total)} / {page.total}</span>
      <button type="button" className="ga-btn ga-btn-sm" disabled={offset + ROWS >= page.total} onClick={() => setOffset(offset + ROWS)}>{t('Next page')}</button>
    </div>}
  </div>
}

const EXTRA = 'extra'

/** Buttons that switch between lists of one comparison, each with its number, and the chosen list. */
export function VariantLists({ look, lists, first, extra, decisions, onDecide, onDismiss, blocked }: {
  look: Look
  lists: Array<{ change: Change; label: string; hint: string }>
  /** The list to open with; without it the first that holds something. */
  first?: string | null
  /** One more list, which does not come from the comparison. */
  extra?: { label: string; hint: string; count: number | null; body: ReactNode }
  decisions?: ReadonlyMap<string, Decision>
  onDecide?: (change: Decidable, row: Row, take: Take | null, value?: Value) => void
  onDismiss?: (row: Row) => void
  blocked?: boolean
}) {
  const { t } = useI18n()
  const count = (change: Change) => look.groups.reduce((sum, group) => sum + (group.change === change ? group.count : 0), 0)
  const [chosen, setChosen] = useState<string | null>(first ?? null)
  const other = chosen === EXTRA && extra
  const open = lists.find((list) => list.change === chosen) ?? lists.find((list) => count(list.change) > 0) ?? lists[0]
  return <>
    {lists.length > 1 && <nav className="ga-variant-filter">
      {lists.map((list) => <button key={list.change} type="button" aria-pressed={!other && list === open} onClick={() => setChosen(list.change)}
        className={`ga-btn ga-btn-sm${!other && list === open ? ' ga-btn-primary' : ''}`}>{t(list.label)} ({count(list.change)})</button>)}
      {extra && <button type="button" aria-pressed={!!other} onClick={() => setChosen(EXTRA)}
        className={`ga-btn ga-btn-sm${other ? ' ga-btn-primary' : ''}`}>{t(extra.label)}{extra.count === null ? '' : ` (${extra.count})`}</button>}
    </nav>}
    <p className="ga-form-hint">{t(other ? other.hint : open.hint)}</p>
    {other ? other.body : <VariantList key={open.change} look={look} change={open.change} decisions={decisions} onDismiss={onDismiss} blocked={blocked}
      onDecide={onDecide && ((row, take, value) => open.change === 'position'
        ? onDecide('only_here', { ...row, mark: row.only_here_mark }, take)     // to give the own object up is the decision of that list
        : onDecide(open.change as Decidable, row, take, value))} />}
  </>
}
