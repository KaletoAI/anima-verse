import { useEffect, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import { KINDS, keyOf, type Change, type Decidable, type Decision, type Look, type Row, type Take } from './types'

const ROWS = 50

const REASONS: Record<string, string> = {
  'both changed': 'Changed in both worlds.',
  'deleted in base': 'Deleted in the base. It stays because it holds something of this variant, or something that stays needs it.',
  'same id': 'Both worlds added something of their own under this id.',
  'file exists': 'Both worlds added a file of their own here.',
  'in use': 'The base no longer shows this prop variant, but it is chosen here.',
}
const HELD_ITEM = 'Deleted in the base. It stays because a character here has it.'

/**
 * One list of a comparison: filtered by kind and text, one page at a time. With `onDecide` each row offers what can be decided about it.
 */
export function VariantList({ look, change, decisions, onDecide }: {
  look: Look
  change: Change
  decisions?: ReadonlyMap<string, Decision>
  /** null takes the decision back. */
  onDecide?: (row: Row, take: Take | null) => void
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
      <thead><tr><th>{t('Object type')}</th><th>{t('Name')}</th><th>{t(change === 'held' ? 'Waits for' : 'What')}</th>{onDecide && <th>{t('Decision')}</th>}</tr></thead>
      <tbody>{page.rows.map((row) => {
        const decided = decisions?.get(keyOf(change, row))?.take
        return <tr key={keyOf(change, row)} data-object={`${row.kind}:${row.id}`}>
          <td>{t(KINDS[row.kind] ?? row.kind)}</td>
          <td className="ga-variant-name" title={row.id}>{row.inside.length > 0 && <span className="ga-sched-muted">{row.inside.join(' › ')} › </span>}{row.name || row.id || '—'}</td>
          <td className="ga-variant-what">{row.characters ? row.characters.join(', ')
            : row.values ? row.values.map((value) => <div key={value.field}>
              {value.reason && <div>{reasonOf(row, value.reason)}</div>}
              {value.field && <>
                <code>{value.field}</code>
                <dl>
                  {value.reason && <><dt>{t('Base before')}</dt><dd>{value.base ?? '—'}</dd></>}
                  <dt>{t('Base now')}</dt><dd>{value.new ?? '—'}</dd>
                  <dt>{t('Here')}</dt><dd>{value.variant ?? '—'}</dd>
                </dl>
              </>}
            </div>)
              : (row.fields ?? []).filter(Boolean).map((field) => <code key={field}>{field}</code>)}</td>
          {onDecide && <td><div className="ga-variant-choice" role="group" aria-label={t('Decision')}>
            {(row.choices ?? []).slice().reverse().map((take) => <button key={take} type="button" aria-pressed={decided === take}
              className={`ga-btn ga-btn-sm${decided === take ? ' ga-btn-primary' : ''}`} onClick={() => onDecide(row, decided === take ? null : take)}>
              {t(take === 'base' ? 'Take the base' : 'Keep the variant')}
            </button>)}
          </div></td>}
        </tr>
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

/** Buttons that switch between lists of one comparison, each with its number, and the chosen list. */
export function VariantLists({ look, lists, decisions, onDecide }: {
  look: Look
  lists: Array<{ change: Change; label: string; hint: string }>
  decisions?: ReadonlyMap<string, Decision>
  onDecide?: (change: Decidable, row: Row, take: Take | null) => void
}) {
  const { t } = useI18n()
  const count = (change: Change) => look.groups.reduce((sum, group) => sum + (group.change === change ? group.count : 0), 0)
  const [chosen, setChosen] = useState<Change | null>(null)
  const open = lists.find((list) => list.change === chosen) ?? lists.find((list) => count(list.change) > 0) ?? lists[0]
  return <>
    {lists.length > 1 && <nav className="ga-variant-filter">
      {lists.map((list) => <button key={list.change} type="button" aria-pressed={list === open} onClick={() => setChosen(list.change)}
        className={`ga-btn ga-btn-sm${list === open ? ' ga-btn-primary' : ''}`}>{t(list.label)} ({count(list.change)})</button>)}
    </nav>}
    <p className="ga-form-hint">{t(open.hint)}</p>
    <VariantList key={open.change} look={look} change={open.change} decisions={decisions}
      onDecide={onDecide && ((row, take) => onDecide(open.change as Decidable, row, take))} />
  </>
}
